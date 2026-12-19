"""SA-10: single injectable IST clock (ist_clock.now_ist) replaces the 29
naive datetime.now() sites. Behaviour on an IST host is unchanged; the
clock is pinnable via override_now() for deterministic tests."""
import os
import re
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import ist_clock
from ist_clock import IST, clear_override, now_ist, override_now

TARGET_FILES = [
    "interval_feedback_loop.py", "kite_mcp_server.py", "llm_market_analyst.py",
    "mobile_desktop_runner.py", "options_greeks.py", "portfolio_manager.py",
    "report_html_renderer.py", "report_html_renderer_v2.py", "trading_automation_engine.py",
]
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class TestISTClock(unittest.TestCase):
    def tearDown(self):
        clear_override()

    def test_now_is_aware_ist(self):
        n = now_ist()
        self.assertIsNotNone(n.tzinfo)
        self.assertEqual(n.utcoffset(), timedelta(hours=5, minutes=30))

    def test_override_naive_returned_as_is(self):
        # Naive pins stay naive (legacy naive-comparison compatibility);
        # production wall-clock (no override) is always aware IST.
        override_now(datetime(2026, 12, 7, 15, 30))
        self.assertEqual(now_ist().strftime("%Y-%m-%d %H:%M"), "2026-12-07 15:30")
        self.assertIsNone(now_ist().tzinfo)

    def test_override_aware_preserved(self):
        utc = datetime(2026, 12, 7, 10, 0, tzinfo=timezone.utc)
        override_now(utc)
        self.assertEqual(now_ist(), utc)

    def test_clear_restores_wall_clock(self):
        override_now(datetime(2026, 12, 7, 15, 30))
        clear_override()
        self.assertNotEqual(now_ist().strftime("%Y-%m-%d"), "2026-12-07")


class TestNoNaiveNowRemaining(unittest.TestCase):
    def test_zero_naive_sites_in_target_files(self):
        for fn in TARGET_FILES:
            src = open(os.path.join(ROOT, fn), encoding="utf-8").read()
            self.assertNotIn("datetime.now()", src, fn)
            self.assertIn("from ist_clock import now_ist", src, fn)


class TestClockDrivenBehaviour(unittest.TestCase):
    def tearDown(self):
        clear_override()

    def test_engine_macro_close_uses_pinned_clock(self):
        """test_104 path: CAS close-status badge follows the pinned clock."""
        from trading_automation_engine import CanonicalReportAssembler
        ist = timezone(timedelta(hours=5, minutes=30))
        override_now(datetime(2026, 12, 7, 15, 30, tzinfo=ist))
        try:
            rep_330, _ = CanonicalReportAssembler.assemble_report(
                timestamp_str="03:30 PM", interval_num=25,
                nifty_spot=25700.0, banknifty_spot=64000.0,
                options_legs=[], heavyweights=[], swing_assets=[],
                macro_indicators={"india_vix": "13.5", "vix_source": "LIVE_MCP"},
                data_source_label="LIVE_KITE_MCP",
            )
        finally:
            clear_override()
        self.assertIn("PROVISIONAL", rep_330)

    def test_engine_settlement_clock_pinned(self):
        """test_105 path: settlement mechanics session date follows the clock."""
        import tempfile
        from portfolio_manager import PortfolioManager
        from trading_automation_engine import CanonicalReportAssembler
        ist = timezone(timedelta(hours=5, minutes=30))
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            pm = PortfolioManager(db_path=os.path.join(td, "sa10.db"))
            st = pm.get_expiry_settlement_status("2026-12-08", "NIFTY")
            exp_legs = [{
                "name": "NIFTY 25800 CE", "underlying": "NIFTY", "option_type": "CE",
                "strike_price": 25800.0, "expiry_date": "2026-12-08", "status": "ACTIVE",
                "lot_size": 65, "lot_qty": 1, "entry_prem": 120.0, "curr_prem": 90.0,
                "prev_prem": 95.0, "margin": 120000.0, "action": "HOLD",
            }]
            override_now(datetime(2026, 12, 8, 15, 20, tzinfo=ist))
            try:
                rep, _ = CanonicalReportAssembler.assemble_report(
                    timestamp_str="03:20 PM", interval_num=25,
                    nifty_spot=25560.0, banknifty_spot=64000.0,
                    options_legs=exp_legs, heavyweights=[], swing_assets=[],
                    macro_indicators={"india_vix": "13.5", "vix_source": "LIVE_MCP"},
                    data_source_label="LIVE_KITE_MCP",
                    settlement_context={"underlyings": [st], "vwap_estimates": {}},
                )
            finally:
                clear_override()
        self.assertIn("SETTLEMENT MECHANICS (EXPIRY DAY)", rep)

    def test_kite_status_summary_uses_clock(self):
        """test_125 path: pre-open pinned clock must not claim Live Streamed Feed."""
        import time
        import kite_mcp_server as kms
        ist = timezone(timedelta(hours=5, minutes=30))
        fresh_bridge = {"source": "KITE_REMOTE_MCP", "nifty_50": 25000.0, "bank_nifty": 63000.0}
        override_now(datetime(2026, 12, 11, 7, 15, tzinfo=ist))
        try:
            with patch.object(kms, "read_mcp_bridge_data", return_value=fresh_bridge), \
                 patch("os.path.getmtime", return_value=time.time()), \
                 patch("mobile_desktop_runner.evaluate_market_calendar", return_value=(True, "Regular Trading Session")):
                summary = kms.connector.get_status_summary()
        finally:
            clear_override()
        self.assertNotIn("Live Streamed Feed", summary)


if __name__ == "__main__":
    unittest.main(verbosity=2)
