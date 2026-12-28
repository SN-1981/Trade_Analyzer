"""ENH-24 part 1: decision-time price and post-close price capture. Hermetic (temp dirs only)."""
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

IST = timezone(timedelta(hours=5, minutes=30))


def _pm(tmp_path):
    from portfolio_manager import PortfolioManager
    return PortfolioManager(db_path=str(tmp_path / "t.db"))


def _decision(ticker="RELIANCE", spot=2500.0, **kw):
    d = {"trading_date": "2026-12-14", "interval_id": 3, "ticker": ticker, "asset_type": "SWING",
         "composite_score": 42.0, "action_directive": "ENTRY", "tech_score": 1.0, "deriv_score": 1.0,
         "floor_score": 1.0, "cushion_pct": 3.0, "rationale": "r", "current_spot": spot}
    d.update(kw)
    return d


def test_decision_rows_carry_the_decision_time_price(tmp_path):
    pm = _pm(tmp_path)
    bad = [None, 0, -5, "abc", float("nan"), float("inf")]
    pm.record_stock_decisions([_decision("OK", 2500.5)] + [_decision(f"B{i}", v) for i, v in enumerate(bad)])
    with pm._get_connection() as c:
        got = {r[0]: r[1] for r in c.execute("SELECT ticker, spot FROM stock_decision_matrix")}
    assert got["OK"] == 2500.5
    assert all(got[f"B{i}"] is None for i in range(len(bad)))          # never an invented price


def test_legacy_database_gets_spot_column_and_new_tables(tmp_path):
    pm = _pm(tmp_path)
    pm.record_stock_decisions([_decision()])
    with pm._get_connection() as c:
        c.execute("ALTER TABLE stock_decision_matrix DROP COLUMN spot")
        c.execute("DROP TABLE stock_daily_close")
        c.execute("DROP TABLE stock_decision_outcomes")
        c.commit()
    pm2 = _pm(tmp_path)                                                  # re-open: migration restores everything
    with pm2._get_connection() as c:
        cols = {r[1] for r in c.execute("PRAGMA table_info(stock_decision_matrix)")}
        tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert "spot" in cols and {"stock_daily_close", "stock_decision_outcomes"} <= tables
        assert c.execute("SELECT spot FROM stock_decision_matrix").fetchone()[0] is None   # old row stays NULL


def test_daily_close_upsert_last_capture_wins_and_invalid_prices_are_skipped(tmp_path):
    pm = _pm(tmp_path)
    n = pm.record_stock_daily_closes("2026-12-14", {"RELIANCE": 2500.0, "tcs": 3900.0, "BAD": 0, "WORSE": None, "NAN": float("nan")},
                                     {"RELIANCE": "MCP"})
    assert n == 2
    assert pm.record_stock_daily_closes("2026-12-14", {"RELIANCE": 2510.0}, default_source="NSE_HTTP") == 1
    with pm._get_connection() as c:
        rows = {r[0]: (r[1], r[2]) for r in c.execute("SELECT ticker, close, source FROM stock_daily_close")}
    assert rows == {"RELIANCE": (2510.0, "NSE_HTTP"), "TCS": (3900.0, "LIVE_QUOTE_POST_CLOSE")}
    assert pm.record_stock_daily_closes("2026-12-14", {}) == 0


def _now(h, m=0):
    return datetime(2026, 12, 14, h, m, tzinfo=IST)


def test_capture_only_after_1600_on_a_trading_day_and_never_under_test_flag(monkeypatch):
    from mdr_phases import phase_mark_stocks as ph
    fake = SimpleNamespace(portfolio=MagicMock(), log_telemetry=MagicMock())
    fake.portfolio.record_stock_daily_closes.return_value = 2
    prices, src = {"RELIANCE": 2500.0, "TCS": 3900.0}, {"RELIANCE": "MCP", "TCS": "NSE_HTTP"}
    monkeypatch.setattr(sys, "argv", ["runner"])
    assert ph._capture_post_close_prices(fake, _now(15, 59), True, prices, src) == 0     # market not closed yet
    assert ph._capture_post_close_prices(fake, _now(16, 0), False, prices, src) == 0     # not a trading day
    assert ph._capture_post_close_prices(fake, _now(17, 0), True, {}, {}) == 0           # nothing fresh
    assert fake.portfolio.record_stock_daily_closes.call_count == 0
    assert ph._capture_post_close_prices(fake, _now(16, 30), True, prices, src) == 2
    fake.portfolio.record_stock_daily_closes.assert_called_once_with("2026-12-14", prices, src)
    monkeypatch.setattr(sys, "argv", ["runner", "--test"])
    assert ph._capture_post_close_prices(fake, _now(20, 45), True, prices, src) == 0
    assert fake.portfolio.record_stock_daily_closes.call_count == 1


def test_capture_never_raises(monkeypatch):
    from mdr_phases import phase_mark_stocks as ph
    fake = SimpleNamespace(portfolio=MagicMock(), log_telemetry=MagicMock())
    fake.portfolio.record_stock_daily_closes.side_effect = RuntimeError("db locked")
    monkeypatch.setattr(sys, "argv", ["runner"])
    assert ph._capture_post_close_prices(fake, _now(17), True, {"A": 1.0}, {}) == 0


def test_mark_phase_records_only_prices_fetched_this_interval(monkeypatch):
    """A ticker whose live price could not be fetched keeps its stale stored spot and must NOT be recorded as a close."""
    import mobile_desktop_runner as mdr
    from mdr_phases import phase_mark_stocks as ph
    fake_pm = MagicMock()
    monkeypatch.setattr(mdr, "portfolio", fake_pm)
    monkeypatch.setattr(mdr, "log_telemetry", MagicMock())
    monkeypatch.setattr(mdr, "fetch_stock_ltp", lambda t: None)          # NSE fallback also fails for STALE
    monkeypatch.setattr(mdr, "get_ist_now", lambda: _now(17, 0))
    monkeypatch.setattr(sys, "argv", ["runner"])
    ph._run_phase_mark_stocks([{"ticker": "RELIANCE"}], [{"ticker": "STALE"}], {"stocks_ltp": {"RELIANCE": 2501.0}}, True)
    args = fake_pm.record_stock_daily_closes.call_args[0]
    assert args[0] == "2026-12-14" and args[1] == {"RELIANCE": 2501.0} and args[2] == {"RELIANCE": "MCP"}
