"""ENH-27: the end-of-day 'what has the engine learned' card. Hermetic (temp dirs only)."""
import shutil
import sys
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import decision_outcomes as do  # noqa: E402
import learning_report as lr  # noqa: E402
from forecast_engine import ForecastEngine as FE  # noqa: E402
from ist_clock import now_ist  # noqa: E402


def _pm(tmp_path):
    from portfolio_manager import PortfolioManager
    return PortfolioManager(db_path=str(tmp_path / "t.db"))


def _by_topic(data):
    return {r["topic"]: r for r in lr.rows(data)}


def _forecast_and_eval(pm, i):
    f = FE.generate_overnight_gap_forecast(
        nifty_spot=25000.0, nifty_fut=25030.0, basis=30.0, gift_nifty_price=25020.0,
        global_macro={"us_10y_change_bp": 1.0, "brent_pct": 0.5, "dxy_pct": 0.2}, iv_skew=1.5,
        forecast_id=f"FCST_L{i}", pcr_oi=1.1, vwap_spread_pct=0.1)
    f["generation_date"], f["target_date"] = f"2026-11-{(i % 28) + 1:02d}", f"2026-11-{(i % 28) + 2:02d}"
    pm.record_forecast(f)
    pm.record_forecast_evaluation({"forecast_id": f"FCST_L{i}", "realized_spot": 25010.0, "realized_gap_pts": 10.0,
                                   "absolute_error_pts": 6.0, "directional_hit": 1, "amplitude_accuracy_pct": 80.0,
                                   "composite_success_score": 70.0, "new_bias_offset": 1.5})


def _dec(ticker, directive, spot=100.0, day="2026-12-14"):
    return {"trading_date": day, "interval_id": 1, "ticker": ticker, "asset_type": "SWING", "composite_score": 50.0,
            "action_directive": directive, "tech_score": 0.0, "deriv_score": 0.0, "floor_score": 0.0, "cushion_pct": 0.0,
            "rationale": "r", "current_spot": spot, "spot_updated_at": now_ist().strftime("%Y-%m-%d %H:%M:%S")}


# ------------------------------------------------------------ content
def test_empty_database_says_not_learning_yet_and_never_invents_numbers(tmp_path):
    pm = _pm(tmp_path)
    data = lr.collect(pm)
    assert data["ok"]
    t = _by_topic(data)
    assert t["Overnight forecast correction"]["status"] == "Not learning yet"
    assert "has 0" in t["Overnight forecast correction"]["detail"] and "30" in t["Overnight forecast correction"]["detail"]
    assert t["Factor weights (shadow test)"]["status"] == "Waiting for data"
    assert t["Stock calls scored"]["status"] == "No results yet"
    assert t["Data behind this"]["status"] == "OK"
    md = lr.render_markdown(data)
    assert md.startswith("## What the engine has learned, and how sure it is") and "Not learning yet" in md


def test_bias_correction_shows_as_applied_once_30_forecasts_are_evaluated(tmp_path):
    pm = _pm(tmp_path)
    for i in range(31):
        _forecast_and_eval(pm, i)
    t = _by_topic(lr.collect(pm))
    row = t["Overnight forecast correction"]
    assert row["status"] == "Learning (applied)" and "31 past forecasts" in row["detail"] and "+1.5 pts" in row["detail"]


def test_small_samples_of_scored_calls_are_labelled_not_presented_as_a_verdict(tmp_path):
    pm = _pm(tmp_path)
    pm.record_stock_decisions([_dec("AAA", "ENTRY"), _dec("BBB", "EXIT")])
    for d, px in {"2026-12-15": 103.0, "2026-12-17": 110.0, "2026-12-21": 95.0}.items():
        pm.record_stock_daily_closes(d, {"AAA": px, "BBB": px})
    do.score_pending_outcomes(pm, as_of=date(2026, 12, 22))
    row = _by_topic(lr.collect(pm))["Stock calls scored"]
    assert row["status"] == "Early read"
    assert "Too few to trust" in row["detail"] and "95% range" in row["detail"]
    assert "Buy calls" in row["detail"] and "rose within 3 trading days" in row["detail"]
    assert "Sell or trim calls" in row["detail"] and "fell within 3 trading days" in row["detail"]
    assert "2 independent calls" in row["detail"]


def test_data_health_flags_stale_prices_and_unarchived_rows(tmp_path):
    pm = _pm(tmp_path)
    old = dict(_dec("AAA", "ENTRY"), spot_updated_at="2020-01-01 10:00:00")
    pm.record_stock_decisions([old, _dec("BBB", "ENTRY")])
    row = _by_topic(lr.collect(pm))["Data behind this"]
    assert row["status"] == "Check"
    assert "1 decisions used a stale price" in row["detail"] and "2 decision rows not yet archived" in row["detail"]
    pm.archive_stock_decision_matrix()
    assert "not yet archived" not in _by_topic(lr.collect(pm))["Data behind this"]["detail"]


def test_html_is_escaped_and_carries_the_card_title(tmp_path):
    pm = _pm(tmp_path)
    html_out = lr.render_html(lr.collect(pm))
    assert "What the engine has learned, and how sure it is" in html_out and "<table" in html_out
    assert "Not learning yet" in html_out
    bad = {"ok": True, "horizon": 3, "state": dict(lr.collect(pm)["state"]), "ols": {"status": "X", "n_pairs": 0, "min_pairs": 30},
           "outcomes": {"ok": False}, "last_bias_offset": None}
    bad["state"]["close_days"] = "<script>alert(1)</script>"
    assert "<script>" not in lr.render_html(bad) and "&lt;script&gt;" in lr.render_html(bad)


def test_failure_never_raises_and_renders_nothing():
    data = lr.collect(object())
    assert data["ok"] is False and "error" in data
    assert lr.render_html(data) == "" and lr.render_markdown(data) == "" and lr.rows(data) == []


def test_cli_prints_the_markdown(tmp_path, capsys):
    _pm(tmp_path)
    assert lr._main(["--db", str(tmp_path / "t.db")]) == 0
    assert "What the engine has learned" in capsys.readouterr().out


# ------------------------------------------------------------ email wiring
def test_with_learning_block_modes_and_failure_safety(tmp_path, monkeypatch):
    import one_minute_report as om
    import portfolio_manager
    monkeypatch.setattr(portfolio_manager, "portfolio", _pm(tmp_path))
    frag = "<div>report</div>"
    monkeypatch.setenv("SUTRANA_LEARNING_BLOCK", "off")
    assert om._with_learning_block(frag, "2045") == frag
    monkeypatch.setenv("SUTRANA_LEARNING_BLOCK", "eod")
    assert om._with_learning_block(frag, "0930") == frag and om._with_learning_block(frag, "1630") == frag
    assert "What the engine has learned" in om._with_learning_block(frag, "2045")
    monkeypatch.setenv("SUTRANA_LEARNING_BLOCK", "always")
    assert "What the engine has learned" in om._with_learning_block(frag, "0930")
    monkeypatch.setattr(lr, "collect", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    assert om._with_learning_block(frag, "2045") == frag                 # a failing card never breaks the report
    assert om._with_learning_block("", "2045") == ""


def _daily_dir(tmp_path, stamp_names):
    src = Path(__file__).resolve().parent.parent / "reports" / "2026" / "12" / "09122026"
    for name in stamp_names:
        shutil.copy(src / "interval_0930.md", tmp_path / name)
    return tmp_path


@pytest.mark.parametrize("mode,stamp,expected", [("eod", "2045", True), ("eod", "1630", False), ("always", "1630", True), ("off", "2045", False)])
def test_one_minute_report_contains_the_card_only_when_it_should(tmp_path, monkeypatch, mode, stamp, expected):
    import one_minute_report as om
    import portfolio_manager
    (tmp_path / "db").mkdir()
    monkeypatch.setattr(portfolio_manager, "portfolio", _pm(tmp_path / "db"))
    monkeypatch.setenv("ENABLE_ONE_MINUTE_VIEW", "true")
    monkeypatch.setenv("SUTRANA_LEARNING_BLOCK", mode)
    daily = tmp_path / "day"
    daily.mkdir()
    _daily_dir(daily, [f"interval_{stamp}.md"])
    result = om.generate_for_interval(str(daily))
    assert result["ok"] is True, result
    text = Path(result["html_path"]).read_text(encoding="utf-8")
    assert ("What the engine has learned" in text) is expected
