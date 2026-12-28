"""ENH-25: was the price a decision was made on fresh? Only fresh prices are scored. Hermetic (temp dirs only)."""
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import decision_outcomes as do  # noqa: E402
import learning_state  # noqa: E402
from ist_clock import now_ist  # noqa: E402


def _pm(tmp_path):
    from portfolio_manager import PortfolioManager
    return PortfolioManager(db_path=str(tmp_path / "t.db"))


def _stamp(minutes_ago):
    return (now_ist().replace(tzinfo=None) - timedelta(minutes=minutes_ago)).strftime("%Y-%m-%d %H:%M:%S")


def _dec(ticker, spot_updated_at, spot=100.0, directive="ENTRY"):
    return {"trading_date": "2026-12-14", "interval_id": 1, "ticker": ticker, "asset_type": "SWING",
            "composite_score": 50.0, "action_directive": directive, "tech_score": 0.0, "deriv_score": 0.0,
            "floor_score": 0.0, "cushion_pct": 0.0, "rationale": "r", "current_spot": spot,
            "spot_updated_at": spot_updated_at}


def _flags(pm):
    with pm._get_connection() as c:
        return {r[0]: (r[1], r[2]) for r in c.execute("SELECT ticker, spot_fresh, spot_age_min FROM stock_decision_matrix")}


# ------------------------------------------------------------ the freshness rule
def test_freshness_rule_boundaries_and_unknowns():
    from portfolio_manager import PortfolioManager as PM
    now = "2026-12-14 10:00:00"
    assert PM._spot_freshness("2026-12-14 09:55:00", now) == (5.0, 1)
    assert PM._spot_freshness("2026-12-14 09:40:00", now) == (20.0, 1)           # exactly at the limit is fresh
    assert PM._spot_freshness("2026-12-14 09:39:00", now) == (21.0, 0)
    assert PM._spot_freshness("2026-12-13 20:45:00", now)[1] == 0                # yesterday's price
    assert PM._spot_freshness("2026-12-14 10:01:00", now) == (-1.0, 1)           # small clock jitter is tolerated
    for unknown in (None, "", "not a date", "2026-12-14 10:09:00", 12345):       # unknown / implausible: never "fresh"
        assert PM._spot_freshness(unknown, now) == (None, None), unknown


def test_decisions_record_age_and_flag_without_inventing_one(tmp_path):
    pm = _pm(tmp_path)
    pm.record_stock_decisions([_dec("FRESH", _stamp(3)), _dec("STALE", _stamp(120)), _dec("UNKNOWN", None)])
    f = _flags(pm)
    assert f["FRESH"][0] == 1 and 2.5 < f["FRESH"][1] < 3.6
    assert f["STALE"][0] == 0 and 119 < f["STALE"][1] < 121
    assert f["UNKNOWN"] == (None, None)


def test_update_spot_stamps_spot_updated_at_and_engine_passes_it_to_the_decision(tmp_path):
    from stock_action_engine import StockActionEngine
    pm = _pm(tmp_path)
    now_s = now_ist().strftime("%Y-%m-%d %H:%M:%S")
    with pm._get_connection() as c:
        c.execute("INSERT INTO stocks (ticker, asset_type, callout_date, entry_price, current_spot, safe_floor, target_price, "
                  "created_at, updated_at) VALUES ('AAA','SWING','2026-12-01',100,100,90,130,?,?)", (now_s, now_s))
        c.commit()
        assert c.execute("SELECT spot_updated_at FROM stocks WHERE ticker='AAA'").fetchone()[0] is None   # never updated yet
    pm.update_spot("AAA", 104.0)
    with pm._get_connection() as c:
        stamp = c.execute("SELECT spot_updated_at FROM stocks WHERE ticker='AAA'").fetchone()[0]
    assert stamp and abs((datetime.strptime(stamp, "%Y-%m-%d %H:%M:%S") - now_ist().replace(tzinfo=None)).total_seconds()) < 120
    asset = next(a for a in pm.get_swing_assets() if a["ticker"] == "AAA")   # the test DB is seeded with default stocks
    decision = StockActionEngine.evaluate_asset(asset, thresholds={})
    assert decision["spot_updated_at"] == stamp                                  # carried through the engine
    pm.record_stock_decisions([dict(decision, trading_date="2026-12-14", interval_id=1)])
    assert _flags(pm)["AAA"][0] == 1                                             # end to end: fresh price -> flag 1


def test_a_stock_whose_price_was_never_updated_is_unknown_not_fresh(tmp_path):
    from stock_action_engine import StockActionEngine
    pm = _pm(tmp_path)
    now_s = now_ist().strftime("%Y-%m-%d %H:%M:%S")
    with pm._get_connection() as c:
        c.execute("INSERT INTO stocks (ticker, asset_type, callout_date, entry_price, current_spot, safe_floor, target_price, "
                  "created_at, updated_at) VALUES ('OLD','SWING','2026-12-01',100,100,90,130,?,?)", (now_s, now_s))
        c.commit()
    d = StockActionEngine.evaluate_asset(next(a for a in pm.get_swing_assets() if a["ticker"] == "OLD"), thresholds={})
    pm.record_stock_decisions([dict(d, trading_date="2026-12-14", interval_id=1)])
    assert _flags(pm)["OLD"] == (None, None)


def test_legacy_database_gets_the_new_columns(tmp_path):
    pm = _pm(tmp_path)
    with pm._get_connection() as c:
        c.execute("ALTER TABLE stocks DROP COLUMN spot_updated_at")
        c.execute("ALTER TABLE stock_decision_matrix DROP COLUMN spot_fresh")
        c.execute("ALTER TABLE stock_decision_matrix DROP COLUMN spot_age_min")
        c.commit()
    pm2 = _pm(tmp_path)
    with pm2._get_connection() as c:
        assert "spot_updated_at" in {r[1] for r in c.execute("PRAGMA table_info(stocks)")}
        assert {"spot_fresh", "spot_age_min"} <= {r[1] for r in c.execute("PRAGMA table_info(stock_decision_matrix)")}


# ------------------------------------------------------------ scoring uses only fresh prices
def _closes(pm):
    for d, px in {"2026-12-15": 103.0, "2026-12-17": 110.0, "2026-12-21": 95.0}.items():
        pm.record_stock_daily_closes(d, {"FRESH": px, "STALE": px, "UNKNOWN": px})


def test_scorer_skips_stale_and_unknown_prices_and_says_so(tmp_path):
    pm = _pm(tmp_path)
    pm.record_stock_decisions([_dec("FRESH", _stamp(2)), _dec("STALE", _stamp(300)), _dec("UNKNOWN", None)])
    _closes(pm)
    res = do.score_pending_outcomes(pm, as_of=date(2026, 12, 22))
    assert res["scored"] == 3 and res["stale_spot_skipped"] == 1 and res["unflagged_skipped"] == 1
    with pm._get_connection() as c:
        assert {r[0] for r in c.execute("SELECT DISTINCT ticker FROM stock_decision_outcomes")} == {"FRESH"}


def test_unflagged_decisions_can_be_included_explicitly_but_stale_never(tmp_path):
    pm = _pm(tmp_path)
    pm.record_stock_decisions([_dec("FRESH", _stamp(2)), _dec("STALE", _stamp(300)), _dec("UNKNOWN", None)])
    _closes(pm)
    res = do.score_pending_outcomes(pm, as_of=date(2026, 12, 22), include_unflagged=True)
    assert res["scored"] == 6 and res["stale_spot_skipped"] == 1 and res["unflagged_skipped"] == 0
    with pm._get_connection() as c:
        assert {r[0] for r in c.execute("SELECT DISTINCT ticker FROM stock_decision_outcomes")} == {"FRESH", "UNKNOWN"}


def test_learning_state_shows_fresh_and_stale_counts(tmp_path):
    pm = _pm(tmp_path)
    pm.record_stock_decisions([_dec("A", _stamp(1)), _dec("B", _stamp(1)), _dec("C", _stamp(500)), _dec("D", None)])
    st = learning_state.summarize(pm)
    assert st["decisions_fresh_price"] == 2 and st["decisions_stale_price"] == 1 and st["decisions_with_price"] == 4
    assert "fresh=2 stale=1" in learning_state.format_line(st)
