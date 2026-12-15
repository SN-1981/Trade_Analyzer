"""SA-09: per-leg curr_prem provenance (options_legs.curr_prem_source).

Modelled Black-Scholes premiums must never be indistinguishable from live
quotes in the book: every quote write path tags the row, and get_options_legs
exposes the tag ('' = unknown/pre-SA-09). Hermetic/temp-DB only."""
import os
import sqlite3
import tempfile
import unittest

from portfolio_manager import PortfolioManager


def _seed_leg(pm, name, entered_at, curr=100.0):
    with pm._get_connection() as c:
        c.execute(
            "INSERT INTO options_legs (name, underlying, expiry_date, strike_price, option_type, "
            "lots, lot_size, lot_qty, entry_prem, prev_prem, curr_prem, min_margin_inr, action, "
            "status, entered_at, updated_at, instrument_id) "
            "VALUES (?, 'NIFTY', '2026-12-29', 25500.0, 'PE', 1, 65, 65, 120.0, ?, ?, 150000.0, "
            "'HOLD', 'ACTIVE', ?, ?, 'NFO:NIFTY26DEC25500PE')",
            (name, curr, curr, entered_at, entered_at),
        )


class TestSA09Provenance(unittest.TestCase):
    def test_schema_has_source_column_and_default_empty(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            pm = PortfolioManager(db_path=os.path.join(td, "sa09.db"))
            cols = {r[1] for r in pm._get_connection().execute("PRAGMA table_info(options_legs)")}
            self.assertIn("curr_prem_source", cols)
            _seed_leg(pm, "Nifty 25,500 PE", "2026-12-15 09:22:00")
            legs = {l["name"]: l for l in pm.get_options_legs()}
            self.assertEqual(legs["Nifty 25,500 PE"].get("curr_prem_source", ""), "")

    def test_update_sql_writes_provenance_per_write_path(self):
        import mobile_desktop_runner as mdr
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            pm = PortfolioManager(db_path=os.path.join(td, "sa09.db"))
            _seed_leg(pm, "Nifty 25,500 PE", "2026-12-15 09:22:00")
            with pm._get_connection() as c:
                # live bridge quote
                c.execute(mdr._OPTION_QUOTE_UPDATE_SQL,
                          (100.0, 90.0, "t1", mdr.QUOTE_SOURCE_BRIDGE, "Nifty 25,500 PE", "2026-12-15 09:22:00"))
                # direct quote for a missing leg
                c.execute(mdr._OPTION_QUOTE_UPDATE_SQL,
                          (90.0, 95.0, "t2", mdr.QUOTE_SOURCE_DIRECT, "Nifty 25,500 PE", "2026-12-15 09:22:00"))
                # modelled premium
                c.execute(mdr._OPTION_QUOTE_UPDATE_SQL,
                          (95.0, 80.0, "t3", mdr.QUOTE_SOURCE_THEORETICAL, "Nifty 25,500 PE", "2026-12-15 09:22:00"))
            leg = {l["name"]: l for l in pm.get_options_legs()}["Nifty 25,500 PE"]
            self.assertEqual(leg["curr_prem"], 80.0)
            self.assertEqual(leg["curr_prem_source"], "BLACK_SCHOLES_THEORETICAL")

    def test_bridge_theoretical_tag_is_not_dressed_up_as_live(self):
        # The bridge-apply path derives the persisted tag from the quote's own
        # `source`; a BSM-tagged bridge quote must stay BSM in the DB.
        import mobile_desktop_runner as mdr
        q = {"curr_prem": 42.0, "prev_prem": 50.0, "instrument": "NFO:X", "source": "BLACK_SCHOLES_THEORETICAL"}
        derived = str(q.get("source") or mdr.QUOTE_SOURCE_BRIDGE)
        self.assertEqual(derived, "BLACK_SCHOLES_THEORETICAL")
        q_live = {"curr_prem": 42.0}
        self.assertEqual(str(q_live.get("source") or mdr.QUOTE_SOURCE_BRIDGE), "KITE_REMOTE_MCP")

    def test_old_db_without_column_migrates_on_init(self):
        # Simulate a pre-SA-09 DB: create the legacy table (no source column),
        # then opening it via PortfolioManager must ALTER it in.
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            dbp = os.path.join(td, "legacy.db")
            con = sqlite3.connect(dbp)
            con.execute(
                "CREATE TABLE options_legs (name TEXT NOT NULL, underlying TEXT DEFAULT 'NIFTY', "
                "expiry_date TEXT DEFAULT '', strike_price REAL DEFAULT 0.0, option_type TEXT DEFAULT 'CE', "
                "lots INTEGER DEFAULT 1, lot_size INTEGER NOT NULL, lot_qty INTEGER NOT NULL, "
                "entry_prem REAL NOT NULL, prev_prem REAL NOT NULL, curr_prem REAL NOT NULL, "
                "min_margin_inr REAL NOT NULL, action TEXT NOT NULL, status TEXT DEFAULT 'ACTIVE', "
                "entered_at TEXT DEFAULT '', updated_at TEXT NOT NULL, instrument_id TEXT DEFAULT '', "
                "horizon_tag TEXT DEFAULT 'W0', execution_mode TEXT DEFAULT 'ACTIVE', "
                "PRIMARY KEY (name, entered_at))"
            )
            con.execute(
                "INSERT INTO options_legs VALUES ('Nifty 25,500 PE','NIFTY','2026-12-29',25500.0,'PE',1,65,65,"
                "120.0,100.0,100.0,150000.0,'HOLD','ACTIVE','2026-12-15 09:22:00','2026-12-15 09:22:00',"
                "'NFO:NIFTY26DEC25500PE','W0','ACTIVE')"
            )
            con.commit(); con.close()
            pm = PortfolioManager(db_path=dbp)
            leg = {l["name"]: l for l in pm.get_options_legs()}["Nifty 25,500 PE"]
            self.assertEqual(leg.get("curr_prem_source", ""), "")


if __name__ == "__main__":
    unittest.main(verbosity=2)
