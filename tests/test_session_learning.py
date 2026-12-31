"""P1 session learning: per-interval learning line, interim directive scoring, intraday hit-rate, log dedup."""
import ast
from datetime import datetime
from pathlib import Path

import pytest

import decision_outcomes
import intraday_hits
import learning_state
import mobile_desktop_runner as mdr
import report_brief
from interval_feedback_loop import feedback_loop
from mdr_phases.phase_render_and_dispatch import _session_learning_kpis
from portfolio_manager import PortfolioManager

ROOT = Path(__file__).resolve().parent.parent
TODAY = "2026-12-31"
NOW = datetime(2026, 12, 31, 11, 0)
TABLES = ("forecast_evaluation", "stock_decision_outcomes", "horizon_feedback_stats")


@pytest.fixture
def pm(tmp_path):
    return PortfolioManager(db_path=str(tmp_path / "p.db"))


def _add(pm, day, interval, ticker, directive, spot, fresh=1):
    with pm._get_connection() as c:
        c.execute(
            "INSERT INTO stock_decision_matrix (trading_date, interval_id, ticker, asset_type, composite_score, "
            "action_directive, tech_score, deriv_score, floor_score, cushion_pct, rationale, created_at, spot, "
            "spot_fresh) VALUES (?,?,?,'SWING',0,?,0,0,0,0,'',?,?,?)",
            (day, interval, ticker, directive, f"{day} 10:00:00", spot, fresh))
        c.commit()


def _dump(pm, table):
    with pm._get_connection() as c:
        return [tuple(r) for r in c.execute(f"SELECT * FROM {table} ORDER BY 1, 2")]


# ---------------------------------------------------------------- 1.1
def test_learning_line_in_kpis_and_brief(pm, monkeypatch, tmp_path):
    monkeypatch.setattr(mdr, "portfolio", pm)
    monkeypatch.setattr(mdr, "STATE_DIR", str(tmp_path))
    kpis = _session_learning_kpis("10:00 AM", 3, 24000.0, [], {}, TODAY, False)
    assert kpis["learning_state"]["ok"] is True
    assert "forecasts checked" in kpis["learning_state"]["line"]
    html = report_brief.market_read({"tech": [], "opt": [], "mv": 0}, kpis, [])
    assert "Engine learning: 0 forecasts checked" in html


def test_learning_db_failure_is_soft(monkeypatch, tmp_path):
    class Broken:
        def _get_connection(self):
            raise OSError("disk gone")

    monkeypatch.setattr(mdr, "portfolio", Broken())
    monkeypatch.setattr(mdr, "STATE_DIR", str(tmp_path))
    kpis = _session_learning_kpis("10:00 AM", 3, 24000.0, [{"ticker": "X"}], {}, TODAY, False)
    assert kpis["learning_state"]["ok"] is False
    assert learning_state.summarize(Broken())["ok"] is False


# ---------------------------------------------------------------- 1.2
def test_interim_math_streak_and_stale(pm):
    _add(pm, "2026-12-24", 1, "RELIANCE", "EXIT", 1500.0)          # an earlier run, since resolved
    _add(pm, "2026-12-25", 1, "RELIANCE", "HOLD", 1450.0)
    _add(pm, "2026-12-28", 1, "RELIANCE", "EXIT", 1300.0, fresh=0)  # stale price: never an anchor
    _add(pm, "2026-12-28", 2, "RELIANCE", "EXIT", 1250.0)
    _add(pm, "2026-12-30", 1, "RELIANCE", "DEFENSIVE_TRIM", 1220.0)
    _add(pm, TODAY, 1, "RELIANCE", "EXIT", 1210.0)
    _add(pm, "2026-12-30", 1, "TCS", "EXIT", 100.0)
    _add(pm, TODAY, 1, "TCS", "HOLD", 100.0)                        # resolved today
    _add(pm, TODAY, 1, "INFY", "EXIT", 100.0)                       # first given today
    snap = decision_outcomes.interim_snapshot(
        pm, {"RELIANCE": 1200.0, "TCS": 90.0, "INFY": 90.0}, as_of=NOW.date())
    assert snap["ok"]
    assert snap["tickers"] == {"RELIANCE": {"directive": "EXIT", "since": "2026-12-28", "ret_pct": -4.0}}
    assert snap["buckets"]["NEUTRAL"]["n"] == 2
    assert decision_outcomes.interim_snapshot(pm, {}, as_of=NOW.date())["tickers"] == {}


def test_brief_shows_interim_even_far_from_floor():
    kpis = {"swing_assets": [{"ticker": "RELIANCE", "current_spot": 1200.0, "safe_floor": 900.0}],
            "interim_directives": {"tickers": {"RELIANCE": {"directive": "EXIT", "since": "2026-12-28",
                                                            "ret_pct": -4.2}}}}
    H = [{"t": "RELIANCE", "led": "", "dirv": "HOLD", "score": 0}]
    html = report_brief.watch_stocks({"mat": {}, "floor": {}}, H, kpis)
    assert "since directive: -4.2% (interim)" in html


# ---------------------------------------------------------------- 1.3
def test_intraday_hits(tmp_path):
    d = str(tmp_path)

    def step(minute, regime, spot, **kw):
        return intraday_hits.update(d, datetime(2026, 12, 31, 10, minute), minute, "t", regime, 30.0, spot, **kw)

    step(0, "MILD_BULLISH_BIAS", 24000.0)
    assert step(15, "MILD_BEARISH_DRAG", 24050.0)["hits"] == 1
    out = step(30, "RANGEBOUND_BALANCED", 24080.0)
    assert (out["hits"], out["graded"], out["streak"]) == (1, 2, 0)
    assert step(31, "MILD_BULLISH_BIAS", 24100.0)["graded"] == 2    # too soon: ignored
    assert step(45, "MILD_BULLISH_BIAS", 24100.0)["graded"] == 2    # previous call was neutral
    assert step(59, "MILD_BULLISH_BIAS", 24200.0, data_is_stale=True)["changed"] is False
    late = intraday_hits.update(d, datetime(2026, 12, 31, 16, 30), 27, "t", "MILD_BULLISH_BIAS", 30.0, 24500.0)
    assert late["graded"] == 2


def test_brief_accuracy_line():
    html = report_brief.market_read({"tech": [], "opt": [], "mv": 0},
                                    {"intraday_accuracy": {"hits": 21, "graded": 30, "streak": 2}}, [])
    assert "21/30 intervals (70%)" in html


@pytest.mark.parametrize("name", ["forecast_engine.py", "portfolio_manager.py", "decision_outcomes.py",
                                  "interval_feedback_loop.py", "learning_state.py"])
def test_calibration_modules_never_import_intraday_hits(name):
    tree = ast.parse((ROOT / name).read_text(encoding="utf-8"))
    imported = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    imported |= {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    assert "intraday_hits" not in imported


# ---------------------------------------------------------------- 1.4
def test_self_healing_logs_only_transitions():
    widened = {"width_scale": 1.30, "escalated_legs": [], "reasons": [
        "Dynamic OTM width_scale widened 1.15x -> 1.30x (realized_fno_net=₹-5.00<0)."]}
    prior, lines = None, []
    for _ in range(4):
        lines += feedback_loop.self_healing_transitions(prior, widened, TODAY)
        prior = {"updated_at": f"{TODAY} 10:00:00", "inter_interval_feedback": {"self_healing": widened}}
    assert len(lines) == 1 and "1.15x -> 1.30x" in lines[0]
    back = {"width_scale": 1.15, "escalated_legs": ["NIFTY_CE"], "reasons": []}
    out = feedback_loop.self_healing_transitions(prior, back, TODAY)
    assert "1.30x -> 1.15x" in out[0] and "NIFTY_CE" in out[1]
    assert len(feedback_loop.self_healing_transitions(prior, widened, "2027-01-01")) == 1  # new day


# ---------------------------------------------------------------- invariance
def test_close_based_tables_untouched_by_a_session(pm, monkeypatch, tmp_path):
    monkeypatch.setattr(mdr, "portfolio", pm)
    monkeypatch.setattr(mdr, "STATE_DIR", str(tmp_path))
    _add(pm, "2026-12-21", 1, "RELIANCE", "EXIT", 1300.0)
    pm.record_stock_daily_closes("2026-12-22", {"RELIANCE": 1280.0})
    assert decision_outcomes.score_pending_outcomes(pm, as_of=NOW.date())["scored"] == 1
    with pm._get_connection() as c:  # one row in each of the other two tables, so the check is not vacuous
        for table in ("forecast_evaluation", "horizon_feedback_stats"):
            cols = [r for r in c.execute(f"PRAGMA table_info({table})") if not r[5] or r[2].upper() != "INTEGER"]
            c.execute("PRAGMA foreign_keys=OFF")
            c.execute(f"INSERT INTO {table} ({','.join(r[1] for r in cols)}) VALUES ({','.join('?' * len(cols))})",
                      [1] * len(cols))
        c.commit()
    before = {t: _dump(pm, t) for t in TABLES}
    assert all(before.values())
    decision = {"ticker": "RELIANCE", "current_spot": 1200.0,
                "spot_updated_at": mdr.get_ist_now().strftime("%Y-%m-%d %H:%M:%S")}
    for i in range(26):
        _session_learning_kpis("t", i, 24000.0 + i, [decision],
                               {"composite_regime": {"regime": "MILD_BULLISH_BIAS"}}, TODAY, False)
    assert {t: _dump(pm, t) for t in TABLES} == before
