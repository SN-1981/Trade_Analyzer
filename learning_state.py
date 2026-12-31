"""ENH-23: a one-line, human-readable answer to "what has the engine learned, and how sure is it?".

Also the single place that names the tables learning depends on, so a test can guarantee that no retention
code ever deletes from them (see tests/test_enh23_learning.py).
"""
from __future__ import annotations

from typing import Any, Dict

# Never apply row retention to these: the learning windows (30+ evaluated forecasts, weeks of horizon stats,
# realised trades) are far longer than any retention window used for the decision audit table.
LEARNING_TABLES = (
    "forecast_ledger",
    "forecast_evaluation",
    "derivatives_snapshot",
    "horizon_feedback_stats",
    "swing_realized_trades",
    "options_realized_trades",
    "trade_history",
    "stock_daily_close",
    "stock_decision_outcomes",
)

BIAS_GATE_MIN = 30  # forecast_engine.compute_gated_bias_offset needs this many clean errors


def _scalar(conn, sql: str, params=()) -> int:
    try:
        row = conn.execute(sql, params).fetchone()
        return int(row[0] or 0) if row else 0
    except Exception:  # noqa: BLE001 - table may not exist on a fresh/legacy DB
        return 0


def summarize(portfolio) -> Dict[str, Any]:
    """Counts and statuses for each learning loop. Read-only; never raises."""
    out: Dict[str, Any] = {}
    try:
        with portfolio._get_connection() as c:
            out["forecast_evals"] = _scalar(c, "SELECT COUNT(*) FROM forecast_evaluation")
            out["clean_errors"] = _scalar(c, "SELECT COUNT(*) FROM forecast_evaluation WHERE absolute_error_pts <= 250")
            out["overnight_forecasts"] = _scalar(c, "SELECT COUNT(*) FROM forecast_ledger WHERE generation_interval = 25")
            out["factor_rows"] = _scalar(
                c,
                "SELECT COUNT(*) FROM forecast_evaluation fe JOIN forecast_ledger fl ON fe.forecast_id = fl.forecast_id "
                "WHERE fl.generation_interval = 25 AND fl.factors_json IS NOT NULL",
            )
            out["decisions_in_db"] = _scalar(c, "SELECT COUNT(*) FROM stock_decision_matrix")
            watermark = portfolio.get_decision_archive_watermark()
            out["decisions_unarchived"] = _scalar(c, "SELECT COUNT(*) FROM stock_decision_matrix WHERE id > ?", (watermark,))
            out["outcomes_scored"] = _scalar(c, "SELECT COUNT(*) FROM stock_decision_outcomes WHERE horizon_days = 3")
            out["close_days"] = _scalar(c, "SELECT COUNT(DISTINCT trading_date) FROM stock_daily_close")
            out["decisions_with_price"] = _scalar(c, "SELECT COUNT(*) FROM stock_decision_matrix WHERE spot IS NOT NULL")
            out["decisions_fresh_price"] = _scalar(c, "SELECT COUNT(*) FROM stock_decision_matrix WHERE spot_fresh = 1")
            out["decisions_stale_price"] = _scalar(c, "SELECT COUNT(*) FROM stock_decision_matrix WHERE spot_fresh = 0")
        out["bias_gate"] = "open" if out["clean_errors"] >= BIAS_GATE_MIN else f"closed({out['clean_errors']}/{BIAS_GATE_MIN})"
        try:
            from forecast_engine import ForecastEngine
            ols = ForecastEngine.estimate_coefficients_guarded(portfolio.get_clean_eval_pairs(limit=60))
            out["ols"] = f"{ols['status']}({ols['n_pairs']}/{ols['min_pairs']})"
        except Exception as exc:  # noqa: BLE001
            out["ols"] = f"unavailable({type(exc).__name__})"
        out["ok"] = True
    except Exception as exc:  # noqa: BLE001
        out["ok"] = False
        out["error"] = f"{type(exc).__name__}: {exc}"
    return out


def format_brief_line(state: Dict[str, Any]) -> str:
    """Plain-language version of the state for the phone brief."""
    if not state.get("ok"):
        return "learning state unavailable"
    gate = "on" if state["bias_gate"] == "open" else f"off ({state['clean_errors']}/{BIAS_GATE_MIN} clean errors)"
    return (f"{state['forecast_evals']} forecasts checked, bias correction {gate}, "
            f"{state['outcomes_scored']} stock calls scored at 3 days")


def format_line(state: Dict[str, Any]) -> str:
    if not state.get("ok"):
        return f"unavailable ({state.get('error', 'unknown')})"
    return (
        f"forecast_evals={state['forecast_evals']} overnight_forecasts={state['overnight_forecasts']} "
        f"bias_gate={state['bias_gate']} factor_rows={state['factor_rows']} ols_shadow={state['ols']} "
        f"decisions_in_db={state['decisions_in_db']} decisions_unarchived={state['decisions_unarchived']} "
        f"decisions_with_price={state['decisions_with_price']} fresh={state['decisions_fresh_price']} "
        f"stale={state['decisions_stale_price']} close_days={state['close_days']} "
        f"outcomes_scored_h3={state['outcomes_scored']}"
    )
