"""P9: sector breadth. Hermetic: fixture CSVs, fake HTTP and fake Bhavcopy."""
import ast
import sys
import types
import urllib.error
from datetime import datetime
from pathlib import Path

import pytest

import kite_mcp_server
import llm_payload
import mobile_desktop_runner as mdr
import report_brief
import sector_breadth
import sector_map
from interval_feedback_loop import InterIntervalFeedbackLoop
from mdr_phases import phase_mark_stocks, phase_render_and_dispatch
from portfolio_manager import PortfolioManager
from stock_action_engine import StockActionEngine

ROOT = Path(__file__).resolve().parent.parent
HEAD = "Company Name,Industry,Symbol,Series,ISIN Code\n"
NOW = datetime(2027, 1, 4, 16, 30)  # a Monday
TODAY, PRIOR = "2027-01-04", "2027-01-01"


def _csv(*symbols):
    return HEAD + "".join(f'"{s}, Ltd.",Capital Goods,{s},EQ,INE000000000\n' for s in symbols)


FILES = {
    "ind_niftyautolist.csv": _csv("MARUTI", "M&amp;M", "bajaj-auto"),
    "ind_niftyitlist.csv": _csv("INFY", "TCS", "WIPRO"),
    "ind_niftybanklist.csv": _csv("HDFCBANK", "ICICIBANK", "SBIN", "AXISBANK"),
    "ind_nifty_privatebanklist.csv": _csv("HDFCBANK", "ICICIBANK", "AXISBANK"),
}


def _fake_http(url, timeout):
    name = url.rsplit("/", 1)[1]
    if name in FILES:
        return FILES[name]
    raise urllib.error.HTTPError(url, 404, "not found", {}, None)


@pytest.fixture
def pm(tmp_path, monkeypatch):
    monkeypatch.setenv("SUTRANA_SECTOR_BREADTH", "1")
    monkeypatch.setattr(sys, "argv", ["runner"])
    sector_breadth.set_interval_prices({})
    yield PortfolioManager(db_path=str(tmp_path / "p.db"))
    sector_breadth.set_interval_prices({})


@pytest.fixture
def mapped(pm, monkeypatch):
    monkeypatch.setattr(sector_map, "_http_get", _fake_http)
    assert sector_map.refresh_if_due(pm, now=NOW)
    return pm


def _quotes(moves, date=TODAY):
    def fake(symbols, timeout=8, budget_sec=30.0):
        return {s: {"close": 100.0 + moves.get(s, 0.0), "prev_close": 100.0, "date": date, "fields": "close,symbol"}
                for s in symbols}
    return fake


def _rows(pm, table):
    with pm._get_connection() as c:
        return [tuple(r) for r in c.execute(f"SELECT * FROM {table} ORDER BY 1, 2")]


def test_parsing_normalisation_and_html_rejected():
    symbols = [s for s, _ in sector_map.parse_constituents("\ufeff" + FILES["ind_niftyautolist.csv"])]
    assert symbols == ["MARUTI", "M&M", "BAJAJ-AUTO"]
    assert sector_map.parse_constituents("<html>blocked</html>") == []


def test_map_narrowest_wins_404_excluded_and_idempotent(mapped):
    first = sector_map.load_map(mapped)
    assert first["HDFCBANK"] == "Private Bank" and first["SBIN"] == "Bank" and "M&M" in first
    assert set(sector_map.get_meta(mapped, "map_slugs").split(",")) == {"auto", "it", "bank", "privatebank"}
    assert not sector_map.refresh_if_due(mapped, now=NOW)  # not due
    assert sector_map.refresh_if_due(mapped, now=datetime(2027, 1, 12, 9, 0))
    assert sector_map.load_map(mapped) == first


def test_transient_failure_keeps_existing_map(mapped, monkeypatch):
    before = sector_map.load_map(mapped)

    def flaky(url, timeout):
        if url.endswith("itlist.csv"):
            raise TimeoutError()
        return _fake_http(url, timeout)

    monkeypatch.setattr(sector_map, "_http_get", flaky)
    assert not sector_map.refresh_if_due(mapped, now=datetime(2027, 1, 12, 9, 0))
    assert sector_map.load_map(mapped) == before


@pytest.mark.parametrize("flag", ["--test", "--dry-run", "--force-now"])
def test_no_network_in_dry_modes(mapped, monkeypatch, flag):
    calls = []
    monkeypatch.setattr(sys, "argv", ["runner", flag])
    monkeypatch.setattr(sector_map, "_http_get", lambda *a: calls.append(a))
    monkeypatch.setattr(kite_mcp_server, "query_nse_bhavcopy_quotes", lambda *a, **k: calls.append(a))
    assert not sector_map.refresh_if_due(mapped, now=datetime(2027, 2, 1))
    assert sector_breadth.capture_closes(mapped, now=NOW) == 0
    assert calls == []


def test_capture_breadth_and_line(mapped, monkeypatch):
    moves = {"MARUTI": 2.0, "M&M": 1.0, "BAJAJ-AUTO": -0.5, "INFY": -1.0, "TCS": -2.0, "WIPRO": -3.0,
             "HDFCBANK": 1.0, "ICICIBANK": 1.0, "AXISBANK": 1.0, "SBIN": 5.0}
    monkeypatch.setattr(kite_mcp_server, "query_nse_bhavcopy_quotes", _quotes(moves))
    assert sector_breadth.capture_closes(mapped, now=NOW) == 10
    assert sector_breadth.capture_closes(mapped, now=NOW) == 0  # once per day
    out = sector_breadth.daily_breadth(mapped, TODAY)
    assert (out["advancing"], out["total"]) == (2, 3)  # Bank has one primary member: left out
    assert out["sectors"]["Auto"] == {"median_pct": 1.0, "advancing_pct": 66.7, "n": 3}
    assert "2/3 advancing (close 04-Jan)" in sector_breadth.format_line(out)
    assert "Laggards: IT -2.0%" in sector_breadth.format_line(out)


def test_older_quote_date_is_never_stored_as_today(mapped, monkeypatch):
    monkeypatch.setattr(kite_mcp_server, "query_nse_bhavcopy_quotes", _quotes({}, date=PRIOR))
    assert sector_breadth.capture_closes(mapped, now=NOW) == 10
    assert {r[0] for r in _rows(mapped, "sector_daily_close")} == {PRIOR}
    assert sector_map.get_meta(mapped, "capture_date") is None  # retried at the next post-close interval
    monkeypatch.setattr(kite_mcp_server, "query_nse_bhavcopy_quotes", _quotes({}, date=None))
    assert sector_breadth.capture_closes(mapped, now=NOW) == 0


def test_close_capture_leaves_calibration_tables_untouched(mapped, monkeypatch):
    mapped.record_stock_daily_closes(TODAY, {"INFY": 1500.0})
    before = _rows(mapped, "stock_daily_close")
    monkeypatch.setattr(kite_mcp_server, "query_nse_bhavcopy_quotes", _quotes({"INFY": 3.0}))
    sector_breadth.capture_closes(mapped, now=NOW)
    assert _rows(mapped, "stock_daily_close") == before
    for table in ("forecast_evaluation", "stock_decision_outcomes", "horizon_feedback_stats"):
        assert _rows(mapped, table) == []


def test_intraday_proxy_and_peer_returns(mapped):
    mapped.record_stock_daily_closes(PRIOR, {t: 100.0 for t in ("MARUTI", "M&M", "BAJAJ-AUTO", "INFY")})
    sector_breadth.set_interval_prices({"MARUTI": 101.0, "M&M": 102.0, "BAJAJ-AUTO": 103.0, "INFY": 99.0})
    out = sector_breadth.snapshot(mapped, now=datetime(2027, 1, 4, 11, 0))
    assert out["current"] and out["basis"] == "watchlist proxy" and list(out["sectors"]) == ["Auto"]
    assert "watchlist proxy" in out["line"]
    peers = sector_breadth.peer_returns(mapped, now=datetime(2027, 1, 4, 11, 0))
    assert peers["MARUTI"] == 2.5 and "INFY" not in peers


def test_old_close_is_shown_but_not_current(mapped, monkeypatch):
    monkeypatch.setattr(kite_mcp_server, "query_nse_bhavcopy_quotes", _quotes({"INFY": 1.0}, date=PRIOR))
    sector_breadth.capture_closes(mapped, now=NOW)
    out = sector_breadth.snapshot(mapped, now=datetime(2027, 1, 4, 11, 0))
    assert out["ok"] and out["current"] is False and out["date"] == PRIOR


@pytest.mark.parametrize("score,adv,expected", [(25, 1, True), (25, 2, False), (15, 0, False),
                                                (-25, 4, True), (-25, 3, False)])
def test_divergence_rule(score, adv, expected):
    assert sector_breadth.divergence(score, {"ok": True, "total": 5, "advancing": adv}) is expected


def test_divergence_needs_enough_sectors():
    assert not sector_breadth.divergence(90, {"ok": True, "total": 2, "advancing": 0})


def test_factor_missing_is_identical_and_present_shifts():
    asset = {"ticker": "INFY", "current_spot": 100.0, "entry_price": 100.0, "safe_floor": 90.0, "target_price": 120.0}
    base = StockActionEngine.evaluate_portfolio([asset], {}, market_coc=1.0)
    assert StockActionEngine.evaluate_portfolio([asset], {}, market_coc=1.0, sector_returns={}) == base
    up = StockActionEngine.evaluate_portfolio([asset], {}, market_coc=1.0, sector_returns={"INFY": 2.0})
    assert up[0]["composite_score"] == pytest.approx(base[0]["composite_score"] + 2.0)


def test_factor_is_opt_in(monkeypatch):
    monkeypatch.delenv("SUTRANA_SECTOR_FACTOR", raising=False)
    assert not sector_breadth.factor_enabled()


def test_consumers_render_and_stay_silent_without_data():
    line = "3/5 advancing (watchlist proxy) | Leaders: Oil & Gas +1.0%"
    feedback = {"has_prior": False, "sector_breadth": {"line": line}, "sector_breadth_divergence": True}
    md = InterIntervalFeedbackLoop.render_markdown_section(feedback)
    assert "**Sector Breadth:** 3/5" in md and "Narrow move" in md
    assert InterIntervalFeedbackLoop.render_markdown_section({"has_prior": False}) == \
        InterIntervalFeedbackLoop.render_markdown_section({"has_prior": False, "sector_breadth": {"ok": False}})
    html = report_brief.market_read({"tech": [], "opt": [], "mv": 0}, {"sector_breadth": {"line": line}}, [])
    assert "Oil &amp; Gas" in html
    assert llm_payload._sectors({"sector_breadth": {"line": line}}) == line
    assert llm_payload._sectors({}) is None


def test_kill_switch_adds_nothing(pm, monkeypatch):
    monkeypatch.setenv("SUTRANA_SECTOR_BREADTH", "0")
    monkeypatch.setattr(sector_map, "_http_get", lambda *a: pytest.fail("fetched"))
    feedback = {"composite_regime": {"composite_score": 30}}
    monkeypatch.setattr(mdr, "portfolio", pm)
    phase_render_and_dispatch._attach_sector_breadth(feedback)
    assert feedback == {"composite_regime": {"composite_score": 30}}
    assert not sector_map.refresh_if_due(pm, now=NOW) and sector_breadth.capture_closes(pm, now=NOW) == 0
    with pm._get_connection() as c:
        assert not list(c.execute("SELECT name FROM sqlite_master WHERE name LIKE 'sector%'"))


def test_broken_db_fails_soft():
    class Broken:
        def _get_connection(self):
            raise RuntimeError("disk")
    assert sector_breadth.daily_breadth(Broken(), TODAY) == {"ok": False}
    assert sector_breadth.snapshot(Broken(), now=NOW) == {"ok": False}
    assert sector_breadth.peer_returns(Broken(), now=NOW) == {}


@pytest.mark.parametrize("hour,expected", [(11, 0), (16, 1)])
def test_mark_phase_fetches_only_after_close(mapped, monkeypatch, hour, expected):
    calls = []
    monkeypatch.setattr(kite_mcp_server, "query_nse_bhavcopy_quotes", lambda s, **k: calls.append(s) or {})
    runner = types.SimpleNamespace(portfolio=mapped, log_telemetry=lambda *a, **k: None)
    phase_mark_stocks._sector_breadth_step(runner, datetime(2027, 1, 4, hour, 0), True, False, {"INFY": 1.0})
    assert len(calls) == expected


def test_bhavcopy_batches_fifty_and_reads_date(monkeypatch):
    sizes = []

    def fake(url, tool, args, **kwargs):
        sizes.append(len(args["symbols"]))
        return {"quotes": [{"symbol": s, "close": 10, "prevClose": 9, "date": "04-Jan-2027"} for s in args["symbols"]]}

    monkeypatch.setattr(kite_mcp_server, "_call_remote_mcp_tool", fake)
    monkeypatch.setattr(kite_mcp_server._nse_rate_limiter, "acquire", lambda *a, **k: True)
    out = kite_mcp_server.query_nse_bhavcopy_quotes([f"S{i}" for i in range(120)])
    assert sizes == [50, 50, 20] and len(out) == 120
    assert out["S0"] == {"close": 10.0, "prev_close": 9.0, "date": "2027-01-04", "fields": "close,date,prevClose,symbol"}


@pytest.mark.parametrize("cached,date_offset,expected", [(1230.0, 0, 1230.0), (None, -1, None), (None, 0, 1300.0)])
def test_bridge_fallback_never_overwrites_or_uses_an_old_close(monkeypatch, cached, date_offset, expected):
    from datetime import timedelta
    monkeypatch.delenv("SUTRANA_BHAVCOPY_STOCK_FALLBACK", raising=False)
    date = (mdr.get_ist_now() + timedelta(days=date_offset)).strftime("%Y-%m-%d")
    monkeypatch.setattr(kite_mcp_server, "query_nse_bhavcopy_quotes",
                        lambda s, **k: {t: {"close": 1300.0, "date": date} for t in s})
    ltp = {"RELIANCE": cached} if cached else {}
    mdr._bridge_fetch_secondary_indices_and_stocks(
        1.0, 2.0, {"o": 1}, {"o": 1}, 3.0, {"RELIANCE"}, ltp, False, {}, {}, {}, india_vix=12.0)
    assert ltp.get("RELIANCE") == expected


@pytest.mark.parametrize("name", ["forecast_engine.py", "portfolio_manager.py", "decision_outcomes.py",
                                  "learning_state.py", "interval_feedback_loop.py", "stock_action_engine.py"])
def test_boundary_no_sector_imports(name):
    tree = ast.parse((ROOT / name).read_text(encoding="utf-8"))
    imported = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    imported |= {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    assert not imported & {"sector_breadth", "sector_map"}
