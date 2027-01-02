"""P8: journal, grade and feed back the LLM desk commentary. Hermetic, no network."""
import ast
import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest

import llm_market_analyst as lma
import llm_payload
import llm_self_scoring as ss
import mobile_desktop_runner as mdr
import report_brief
from mdr_phases import phase_render_and_dispatch as phase

ROOT = Path(__file__).resolve().parent.parent
T0 = datetime(2026, 12, 31, 10, 0)
BULL = "1) Technical Directional Consensus: RSI firm above VWAP. BULLISH (MED)\n2) Greeks: theta steady."
BEAR = "1) Technical Directional Consensus: momentum fading. BEARISH (HIGH)\n2) Greeks: theta steady."
MODEL = "openrouter:m1"


def rec(d, minutes=0, content=BULL, spot=24000.0, model=MODEL, **kw):
    return ss.record_call(str(d), T0 + timedelta(minutes=minutes), "t", 1, model, content, spot, **kw)


def grade(d, minutes, spot, **kw):
    return ss.grade_pending(str(d), T0 + timedelta(minutes=minutes), spot, **kw)


def calls(d, day="2026-12-31"):
    return ss._load(ss.state_path(str(d), day))["calls"]


def seed(d, outcomes, day="2026-12-31"):
    rows = [{"direction": "BULLISH", "confidence": "MED", "graded": 1, "outcome": o} for o in outcomes]
    Path(ss.state_path(str(d), day)).write_text(
        json.dumps({"calls": rows, "hits": outcomes.count("HIT"), "graded": len(outcomes)}), encoding="utf-8")


@pytest.mark.parametrize("content, expected", [
    (BULL, ("BULLISH", "MED")),
    (BEAR, ("BEARISH", "HIGH")),
    ("* **Technical Directional Consensus:** mildly bearish below VWAP, low confidence.\n* Options: bullish", ("BEARISH", "LOW")),
    ("1) RSI neutral, bias bullish near the day low\n2) bearish skew", ("BULLISH", None)),
    ("1) Directional Consensus: calibrating, momentum still bearish.", ("BEARISH", None)),
    ("1) Directional Consensus: NEUTRAL (LOW), calibrating after a bullish miss.", ("NEUTRAL", "LOW")),
    ("1) Directional Consensus: not bullish, high gamma near expiry.", ("NEUTRAL", None)),
    ("1) Directional Consensus: bullish and bearish signals conflict.", ("NEUTRAL", None)),
    # the system prompt lists Options Stance first, so the named bullet wins over position
    ("* Options Stance: bearish skew\n* Technical Directional Consensus: BULLISH (MEDIUM)", ("BULLISH", "MED")),
    ("1) **Technical Directional Consensus**\n- price above VWAP\n- BEARISH (MED)\n2) bullish", ("BEARISH", "MED")),
    ("Bollinger bands are wide.", ("NEUTRAL", None)),
    ("", ("NEUTRAL", None)),
])
def test_extraction(content, expected):
    assert ss.extract_call(content) == expected


@pytest.mark.parametrize("content, spot, outcome", [
    (BULL, 24050.0, "HIT"), (BULL, 23950.0, "MISS"), (BEAR, 23950.0, "HIT"), (BEAR, 24050.0, "MISS")])
def test_record_then_grade(tmp_path, content, spot, outcome):
    assert rec(tmp_path, content=content)
    assert grade(tmp_path, 15, spot) == outcome
    assert grade(tmp_path, 20, spot) is None  # never graded twice
    assert calls(tmp_path)[0]["outcome"] == outcome


@pytest.mark.parametrize("minutes, spot, kw", [
    (31, 24100.0, {}), (4, 24100.0, {}), (15, 24000.0, {}), (15, 24100.0, {"data_is_stale": True}),
    (15, 24100.0, {"write": False}), (15, 0.0, {}), (360, 24100.0, {})])
def test_not_graded(tmp_path, minutes, spot, kw):
    rec(tmp_path)
    assert grade(tmp_path, minutes, spot, **kw) is None
    assert calls(tmp_path)[0]["graded"] == 0


def test_neutral_is_recorded_never_graded(tmp_path):
    rec(tmp_path, content="1) Sideways.")
    assert grade(tmp_path, 15, 24500.0) is None and calls(tmp_path)[0]["direction"] == "NEUTRAL"


@pytest.mark.parametrize("kw", [{"data_is_stale": True}, {"write": False}, {"model": ss.FALLBACK_MODEL},
                                {"content": None}, {"spot": 0.0}, {"minutes": 360}])
def test_not_recorded(tmp_path, kw):
    assert not rec(tmp_path, **kw)
    assert not list(tmp_path.iterdir())


def test_track_record_window_and_lookback(tmp_path):
    assert ss.track_record(str(tmp_path), T0) is None
    seed(tmp_path, ["HIT"] * 9, "2026-12-28")  # third day back: outside the window
    seed(tmp_path, ["HIT", "HIT"], "2026-12-29")
    seed(tmp_path, ["MISS"] * 3, "2026-12-30")
    seed(tmp_path, ["HIT"], "2026-12-31")
    text = ss.track_record(str(tmp_path), T0, lookback=2)
    assert "Last 5: 2/5 hits. 3 days: 3/6." in text
    assert text.endswith("Oldest first: BULLISH/MED MISS, BULLISH/MED HIT")


def test_old_journals_expire(tmp_path):
    seed(tmp_path, ["MISS"] * 5, "2026-12-01")
    assert ss.track_record(str(tmp_path), T0) is None


@pytest.mark.parametrize("budget", [150, 120, 100])
def test_preamble_budget_keeps_rules(tmp_path, budget):
    seed(tmp_path, ["MISS"] * 12)
    line = "214 forecasts checked, bias correction off (12/30 clean errors), 40 stock calls scored at 3 days"
    text = ss.build_preamble(ss.track_record(str(tmp_path), T0, lookback=10), line, ["NIFTY_CE"], budget)
    assert llm_payload.est_tokens(text) <= budget
    assert ss.RULES in text and "Last 5: 0/5" in text


def test_preamble_empty_cases():
    assert ss.build_preamble(None) == ""
    assert ss.build_preamble("Last 5: 0/1 hits.", budget=20) == ""


def test_rules_fired():
    assert ss.fired_rules("Last 5: 1/5 hits.", "bias correction off (1/30)", ["NIFTY_CE"]) == ["R1", "R3", "R4"]
    assert ss.fired_rules("Last 5: 2/5 hits.", "bias correction on", []) == []
    assert ss.fired_rules("Last 5: 0/2 hits.", "", []) == []  # too few calls to judge


# ---------------------------------------------------------------- analyst
@pytest.fixture
def analyst(monkeypatch):
    prompts = []
    monkeypatch.setenv("LLM_PROVIDER", "openrouter")
    monkeypatch.setenv("OPENROUTER_API_KEY", "x")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setattr(lma.LLMMarketAnalyst, "_query_openrouter_model",
                        lambda self, model, prompt: prompts.append(prompt) or BULL)
    a = lma.LLMMarketAnalyst(enabled=True, logger=lambda *x, **k: None)
    a.prompts = prompts
    return a


def test_preamble_contract_and_cache_key(analyst):
    analyst.synthesize_interval("r", "10:00 AM")
    assert analyst.prompts[0].startswith("Review this verified")
    assert ss.ASK_DIRECTION in analyst.prompts[0] and "CALIBRATION" not in analyst.prompts[0]
    record = "Last 5: 1/5 hits. 3 days: 1/5.\nOldest first: BULLISH/MED MISS"
    analyst.synthesize_interval("r", "10:15 AM", track_record=record)
    assert analyst.prompts[1].startswith("=== YOUR TRACK RECORD ===")
    assert "R1:" in analyst.prompts[1] and ss.ASK_CALIBRATION in analyst.prompts[1]
    assert analyst.last_calibration_rules == ["R1"] and analyst.last_call_content == BULL
    analyst.synthesize_interval("r", "10:30 AM", track_record=record)  # unchanged record: cache hit
    assert len(analyst.prompts) == 2 and analyst.last_call_content is None
    analyst.synthesize_interval("r", "10:45 AM", track_record=record.replace("1/5", "0/5"))
    assert len(analyst.prompts) == 3


def test_cache_key_keeps_times_in_record(analyst):
    assert analyst._cache_key("p", "f", "at 10:00") != analyst._cache_key("p", "f", "at 10:15")
    assert analyst._cache_key("p", "f", "x") == analyst._cache_key("p", "f", "x")


def test_kill_switch(analyst, monkeypatch, tmp_path):
    monkeypatch.setenv("SUTRANA_LLM_SELF_SCORING", "0")
    analyst.synthesize_interval("r", "10:00 AM", track_record="Last 5: 0/5 hits.")
    expected = ("Review this verified 10:00 AM market audit report:\n\nr\n\nProvide 4 structured bullets: 1) Technical "
                "Directional Consensus (analyzing RSI, Bollinger Bands, Heikin-Ashi, and VWAP spread), 2) Options Greeks "
                "& Risk Stance (Delta neutrality, Theta decay rate in ₹/day, and Gamma acceleration risk), 3) Heavyweight "
                "Cushion, and 4) Capital & Tax Allocation. Under 180 words.")
    assert analyst.prompts == [expected]
    assert not rec(tmp_path / "s") and ss.track_record(str(tmp_path), T0) is None
    assert not (tmp_path / "s").exists()


# ---------------------------------------------------------------- phase wiring, brief, boundary
def test_phase_loop(analyst, monkeypatch, tmp_path):
    logs, clock = [], [T0]
    monkeypatch.setattr(mdr, "STATE_DIR", str(tmp_path))
    monkeypatch.setattr(mdr, "get_ist_now", lambda: clock[0])
    monkeypatch.setattr(mdr, "log_telemetry", lambda cat, msg, **k: logs.append(cat))
    monkeypatch.setattr(phase.sys, "argv", ["runner"])
    for i, spot in enumerate([24000.0, 23900.0, 23800.0]):
        clock[0] = T0 + timedelta(minutes=15 * i)
        record = phase._llm_track_record(spot, False)
        analyst.synthesize_interval("r", "t", track_record=record)
        today = phase._llm_journal(analyst, "t", i, spot, False)
    assert today == {"hits": 0, "graded": 2, "last": "MISS"}
    assert "0/2 hits" in analyst.prompts[2]
    assert logs.count("LLM_TRACK_RECORD") == 2 and logs.count("LLM_CALIBRATION") == 0


def test_brief_line():
    md = "### STRATEGIC DESK COMMENTARY (x)\nBody\n"
    html = report_brief.commentary(md, {"llm_track_record": {"hits": 3, "graded": 5, "last": "HIT"}})
    assert "Desk call record: 3/5 hits today (last: HIT)" in html
    assert "Desk call record" not in report_brief.commentary(md, {})


@pytest.mark.parametrize("name", ["forecast_engine.py", "portfolio_manager.py", "decision_outcomes.py",
                                  "interval_feedback_loop.py", "learning_state.py"])
def test_calibration_modules_never_import_self_scoring(name):
    tree = ast.parse((ROOT / name).read_text(encoding="utf-8"))
    imported = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    imported |= {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    assert "llm_self_scoring" not in imported


def test_grading_opens_no_database(monkeypatch, tmp_path):
    """The three close-based tables live in SQLite; a graded day must never connect to it."""
    import sqlite3
    monkeypatch.setattr(sqlite3, "connect", lambda *a, **k: pytest.fail("self-scoring touched the database"))
    rec(tmp_path)
    assert grade(tmp_path, 15, 24100.0) == "HIT"
    assert ss.track_record(str(tmp_path), T0) and ss.today_summary(str(tmp_path), T0)


def test_warning_comes_from_the_journal(analyst):
    bad = "Last 5: 1/5 hits. 3 days: 1/5."
    for stamp in ("10:00 AM", "10:15 AM"):  # fresh call, then a cache replay
        out = analyst.synthesize_interval("r", stamp, track_record=bad)
        assert "Calibrating: 1/5 recent hits" in out and "BULLISH (MED)" in out
        assert analyst.last_calibration_warning.startswith("Calibrating")
    out = analyst.synthesize_interval("r", "10:30 AM", track_record="Last 5: 2/5 hits. 3 days: 2/5.")
    assert "Calibrating" not in out and analyst.last_calibration_warning == ""


def test_r1_call_is_graded_at_low_and_recovers(tmp_path):
    seed(tmp_path, ["MISS"] * 4 + ["HIT"])
    for i, spot in enumerate([24000.0, 24050.0]):
        grade(tmp_path, 15 * i, spot)
        assert ss.calibration_warning(ss.track_record(str(tmp_path), T0)) == (
            "Calibrating: 1/5 recent hits, don't act on this direction." if i == 0 else "")
        rec(tmp_path, 15 * i, spot=spot, rules=["R1"])
    assert calls(tmp_path)[-1]["confidence"] == "LOW" and calls(tmp_path)[-1]["direction"] == "BULLISH"


def test_brief_shows_warning_outside_the_collapsed_card():
    html = report_brief.commentary("### STRATEGIC DESK COMMENTARY (x)\nBody\n",
                                   {"llm_calibration_warning": "Calibrating: 0/5 recent hits."})
    assert "Calibrating: 0/5" in html.split("</details>")[1]
