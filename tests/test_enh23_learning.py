"""ENH-23: stored forecast factors, guarded SHADOW regression, learning-state line, learning-table guard rail.

Hermetic: temp dirs only; nothing touches live logs/, reports/, portfolio.db or current_interval.json.
"""
import gzip
import json
import os
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

IST = timezone(timedelta(hours=5, minutes=30))
import csv
import random
import re

import learning_state  # noqa: E402
from forecast_engine import ForecastEngine as FE  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


def _pm(tmp_path):
    from portfolio_manager import PortfolioManager
    return PortfolioManager(db_path=str(tmp_path / "t.db"))


def _seed(pm, dates, per_date=10):
    rows = [{"trading_date": d, "interval_id": i % 40, "ticker": f"T{i % 20}", "asset_type": "SWING",
             "composite_score": 1.0, "action_directive": "HOLD", "tech_score": 0.0, "deriv_score": 0.0,
             "floor_score": 0.0, "cushion_pct": 0.0, "rationale": "r"} for d in dates for i in range(per_date)]
    pm.record_stock_decisions(rows)


def _count(pm, where="1=1"):
    with pm._get_connection() as c:
        return c.execute(f"SELECT COUNT(*) FROM stock_decision_matrix WHERE {where}").fetchone()[0]


# ------------------------------------------------------------ factor breakdown stored and read back
def _forecast(pm, i, gift=20.0, pcr=3.0):
    f = FE.generate_overnight_gap_forecast(
        nifty_spot=25000.0, nifty_fut=25030.0, basis=30.0, gift_nifty_price=25000.0 + gift,
        global_macro={"us_10y_change_bp": 1.0, "brent_pct": 0.5, "dxy_pct": 0.2}, iv_skew=1.5,
        forecast_id=f"FCST_T{i}", pcr_oi=1.05 + pcr / 30.0, vwap_spread_pct=0.1)
    f["generation_date"], f["target_date"] = f"2026-11-{(i % 28) + 1:02d}", f"2026-11-{(i % 28) + 2:02d}"
    return f


def _evaluate(pm, fid, realized):
    pm.record_forecast_evaluation({"forecast_id": fid, "realized_spot": 25000.0 + realized, "realized_gap_pts": realized,
                                   "absolute_error_pts": 5.0, "directional_hit": 1, "amplitude_accuracy_pct": 80.0,
                                   "composite_success_score": 70.0, "new_bias_offset": 0.0})


def test_record_forecast_stores_every_model_term(tmp_path):
    pm = _pm(tmp_path)
    f = _forecast(pm, 1)
    pm.record_forecast(f)
    with pm._get_connection() as c:
        raw = c.execute("SELECT factors_json FROM forecast_ledger WHERE forecast_id='FCST_T1'").fetchone()[0]
    d = json.loads(raw)
    assert set(d) == {"gift_spread", "basis", "macro_pts", "hw_pts", "fut_pts", "vwap_pts", "pcr_pts", "iv_skew_pts"}
    assert d["basis"] == 30.0 and d["iv_skew_pts"] == -7.5 and d["gift_spread"] == 20.0


def test_legacy_database_gets_the_column_added_and_old_rows_stay_null(tmp_path):
    pm = _pm(tmp_path)
    pm.record_forecast(_forecast(pm, 1))
    with pm._get_connection() as c:
        c.execute("ALTER TABLE forecast_ledger DROP COLUMN factors_json")
        c.commit()
    pm2 = _pm(tmp_path)                                                   # re-open: migration re-adds it
    with pm2._get_connection() as c:
        cols = {r[1] for r in c.execute("PRAGMA table_info(forecast_ledger)")}
        assert "factors_json" in cols
        assert c.execute("SELECT factors_json FROM forecast_ledger").fetchone()[0] is None


def test_clean_pairs_use_stored_factors_and_skip_rows_without_them(tmp_path):
    pm = _pm(tmp_path)
    pm.record_forecast(_forecast(pm, 1, gift=20.0))
    _evaluate(pm, "FCST_T1", 18.0)
    legacy = _forecast(pm, 2)
    pm.record_forecast(legacy)
    with pm._get_connection() as c:
        c.execute("UPDATE forecast_ledger SET factors_json = NULL WHERE forecast_id = 'FCST_T2'")
        c.commit()
    _evaluate(pm, "FCST_T2", 5.0)
    pairs = pm.get_clean_eval_pairs(limit=10)
    assert len(pairs) == 1                                                # legacy row skipped, NOT zero-filled
    p = pairs[0]
    assert p["gift_spread"] == 20.0 and p["realized_gap_pts"] == 18.0 and p["predicted_gap_pts"] != 0.0
    assert p["macro_pts"] != 0.0                                          # real value, not the old constant 0.0


# ------------------------------------------------------------ guarded shadow regression
def _synthetic(n, signal=True, zero_extra=False, seed=3):
    rnd = random.Random(seed)
    out = []
    for _ in range(n):
        g, pcr = rnd.uniform(-60, 60), rnd.uniform(-12, 12)
        extra = {} if zero_extra else {}
        row = {"gift_spread": g, "macro_pts": 0.0 if zero_extra else rnd.uniform(-20, 20),
               "hw_pts": 0.0 if zero_extra else rnd.uniform(-20, 20), "fut_pts": 0.0 if zero_extra else rnd.uniform(-15, 15),
               "vwap_pts": 0.0 if zero_extra else rnd.uniform(-20, 20), "pcr_pts": pcr, "predicted_gap_pts": 0.0}
        row["realized_gap_pts"] = (0.9 * g + 1.5 * pcr if signal else 0.0) + rnd.gauss(0, 12 if signal else 60)
        out.append(row)
    return out                                                            # newest-first not required for synthetic


def test_guarded_never_returns_none_and_never_raises_on_garbage():
    for bad in (None, [], [{}], [{"gift_spread": "x"}], [1, 2, 3]):
        r = FE.estimate_coefficients_guarded(bad)
        assert isinstance(r, dict) and r["ols_active"] is False and r["status"] == "INSUFFICIENT_DATA"


def test_guarded_needs_30_pairs():
    assert FE.estimate_coefficients_guarded(_synthetic(29))["status"] == "INSUFFICIENT_DATA"
    assert FE.estimate_coefficients_guarded(_synthetic(40))["n_pairs"] == 40


def test_guarded_accepts_real_signal_in_shadow_mode_and_can_activate():
    """Regression guard for the original bug: with real inputs the regression MUST be able to activate."""
    r = FE.estimate_coefficients_guarded(_synthetic(60))
    assert r["ols_active"] is True and r["status"] == "ACCEPTED_SHADOW" and r["mode"] == "SHADOW"
    assert r["holdout_mae_ols"] < r["holdout_mae_engine"] and r["r_squared"] > 0.5
    assert r["learned_weights"]["gift_spread"] > 0.5                      # recovered roughly the true 0.9


def test_guarded_rejects_noise_out_of_sample():
    r = FE.estimate_coefficients_guarded(_synthetic(60, signal=False))
    assert r["ols_active"] is False and r["status"] == "NOT_BETTER_OUT_OF_SAMPLE"


def test_guarded_survives_zero_variance_columns_instead_of_going_singular():
    """The old estimator returned None for ANY n when four columns were constant 0.0."""
    pairs = _synthetic(60, zero_extra=True)
    assert FE.estimate_coefficients_from_history(pairs) is None           # documents the original failure
    r = FE.estimate_coefficients_guarded(pairs)
    assert r["ols_active"] is True and r["learned_weights"]["macro_pts"] == 0.0


def test_guarded_all_constant_features():
    pairs = [{"gift_spread": 1.0, "macro_pts": 0.0, "hw_pts": 0.0, "fut_pts": 0.0, "vwap_pts": 0.0, "pcr_pts": 0.0,
              "predicted_gap_pts": 0.0, "realized_gap_pts": float(i)} for i in range(40)]
    assert FE.estimate_coefficients_guarded(pairs)["status"] == "NO_VARIABLE_FEATURES"


# ------------------------------------------------------------ learning state line
def test_learning_state_on_a_fresh_db(tmp_path):
    pm = _pm(tmp_path)
    st = learning_state.summarize(pm)
    assert st["ok"] and st["bias_gate"] == "closed(0/30)" and st["ols"] == "INSUFFICIENT_DATA(0/30)"
    line = learning_state.format_line(st)
    for part in ("bias_gate=closed(0/30)", "ols_shadow=INSUFFICIENT_DATA(0/30)", "decisions_unarchived=0",
                 "outcomes_scored_h3=0"):
        assert part in line


def test_learning_state_reports_unarchived_rows_and_never_raises(tmp_path):
    pm = _pm(tmp_path)
    _seed(pm, ["2026-12-01"])
    assert learning_state.summarize(pm)["decisions_unarchived"] == 10
    pm.archive_stock_decision_matrix()
    assert learning_state.summarize(pm)["decisions_unarchived"] == 0
    assert learning_state.format_line(learning_state.summarize(object()))  # broken input: a string, not an exception


# ------------------------------------------------------------ guard rail
_SCAN_SKIP = ("tests", "docs", "enhancements", "scratch", ".git", "adr", "archive", "logs", "reports")


def _prod_py_files():
    for p in ROOT.rglob("*.py"):
        if not any(part in _SCAN_SKIP for part in p.relative_to(ROOT).parts):
            yield p


def test_learning_tables_exist_and_no_production_code_deletes_from_them(tmp_path):
    pm = _pm(tmp_path)
    with pm._get_connection() as c:
        real = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    missing = [t for t in learning_state.LEARNING_TABLES if t not in real]
    assert not missing, f"LEARNING_TABLES names tables that do not exist: {missing}"
    pat = re.compile(r"(?:DELETE\s+FROM|DROP\s+TABLE(?:\s+IF\s+EXISTS)?|TRUNCATE\s+TABLE)\s+([A-Za-z_]\w*)", re.I)
    offenders = []
    for path in _prod_py_files():
        for m in pat.finditer(path.read_text(encoding="utf-8", errors="ignore")):
            if m.group(1).lower() in learning_state.LEARNING_TABLES:
                offenders.append(f"{path.name}: {m.group(0)}")
    assert not offenders, offenders
