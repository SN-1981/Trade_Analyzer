"""ENH-27: "What the engine has learned, and how sure it is" - a short block for the end-of-day email.

It answers four plain questions from the database, nothing else:
  1. Is the overnight-forecast correction learning yet?          (needs 30 evaluated forecasts)
  2. Has the shadow regression found anything that beats the engine on days it had not seen?
  3. How did the stock calls turn out after 3 trading days?       (hit rates, with a 95% range and a reliability label)
  4. Is the data behind all of that healthy?                      (fresh prices, closes captured, archive up to date)

Everything shown is MEASUREMENT. Nothing in this block changes a forecast or a directive (the one exception, the
forecast bias correction, is described as such). Small samples are labelled instead of being presented as verdicts.

Never raises: ``collect`` returns a dict with ``ok: False`` on any failure and the renderers then return "".

Show it any time:  python learning_report.py [--db portfolio.db]
Email control:     SUTRANA_LEARNING_BLOCK = eod (default: only the 08:45 PM report) | always | off
"""
from __future__ import annotations

import html
import sys
from typing import Any, Dict, List, Optional

BIAS_GATE_MIN = 30


def _scalar(conn, sql: str, params=()) -> Optional[float]:
    try:
        row = conn.execute(sql, params).fetchone()
        return None if row is None or row[0] is None else row[0]
    except Exception:  # noqa: BLE001 - a missing table on an old database is not an error here
        return None


def collect(portfolio, horizon: int = 3, min_n: int = 30) -> Dict[str, Any]:
    """Gather the numbers. Read-only."""
    out: Dict[str, Any] = {"ok": False, "horizon": horizon, "min_n": min_n}
    try:
        import decision_outcomes
        import learning_state
        from forecast_engine import ForecastEngine

        state = learning_state.summarize(portfolio)
        if not state.get("ok"):
            out["error"] = state.get("error", "learning state unavailable")
            return out
        out["state"] = state
        out["ols"] = ForecastEngine.estimate_coefficients_guarded(portfolio.get_clean_eval_pairs(limit=60))
        out["outcomes"] = decision_outcomes.summarize_outcomes(portfolio, horizon=horizon, min_n=min_n)
        with portfolio._get_connection() as c:
            out["last_bias_offset"] = _scalar(c, "SELECT new_bias_offset FROM forecast_evaluation ORDER BY eval_id DESC LIMIT 1")
        out["ok"] = True
    except Exception as exc:  # noqa: BLE001
        out["error"] = f"{type(exc).__name__}: {exc}"
    return out


def _pct(x: Optional[float]) -> str:
    return "n/a" if x is None else f"{x * 100:.0f}%"


def _calls_line(label: str, cell: Optional[Dict[str, Any]], rose_word: str, horizon: int) -> str:
    if not cell or not cell.get("n_judged"):
        return f"{label}: none scored yet."
    lo, hi = cell["hit_ci95"]
    trust = "" if cell["reliable"] else " Too few to trust."
    return (f"{label}: {_pct(cell['hit_rate_abs'])} {rose_word} within {horizon} trading days "
            f"(95% range {lo * 100:.0f}-{hi * 100:.0f}%, {cell['n_judged']} calls).{trust}")


def rows(data: Dict[str, Any]) -> List[Dict[str, str]]:
    """The block as plain rows: [{'topic','status','detail'}]. The HTML and markdown renderers both use this."""
    if not data.get("ok"):
        return []
    st, ols, oc, h = data["state"], data["ols"], data["outcomes"], data["horizon"]
    r: List[Dict[str, str]] = []

    # 1. forecast bias correction (the one learner that is applied to a forecast)
    n = st["clean_errors"]
    if n >= BIAS_GATE_MIN:
        off = data.get("last_bias_offset")
        r.append({"topic": "Overnight forecast correction",
                  "status": "Learning (applied)",
                  "detail": f"Based on {n} past forecasts. Latest suggested correction: "
                            f"{'none' if not off else f'{off:+.1f} pts'}. It is only added when the bias is statistically clear."})
    else:
        r.append({"topic": "Overnight forecast correction",
                  "status": "Not learning yet",
                  "detail": f"Needs {BIAS_GATE_MIN} evaluated forecasts and has {n}. Until then the forecast is not adjusted."})

    # 2. shadow regression
    status = ols.get("status", "INSUFFICIENT_DATA")
    if ols.get("ols_active"):
        r.append({"topic": "Factor weights (shadow test)", "status": "Promising, not applied",
                  "detail": f"On {ols['holdout_n']} days it had not seen, its average miss was {ols['holdout_mae_ols']:.1f} pts "
                            f"against the engine's {ols['holdout_mae_engine']:.1f} pts. It does not change any forecast."})
    elif status == "NOT_BETTER_OUT_OF_SAMPLE":
        r.append({"topic": "Factor weights (shadow test)", "status": "Tested, no improvement",
                  "detail": f"On {ols.get('holdout_n', 0)} unseen days it missed by {ols.get('holdout_mae_ols', 0):.1f} pts "
                            f"against the engine's {ols.get('holdout_mae_engine', 0):.1f} pts, so nothing was learned."})
    else:
        r.append({"topic": "Factor weights (shadow test)", "status": "Waiting for data",
                  "detail": f"{ols.get('n_pairs', 0)} of {ols.get('min_pairs', 30)} forecasts with saved factors. "
                            "It never changes a forecast."})

    # 3. stock calls scored against outcomes
    n_ind, n_raw = oc.get("n_independent", 0), oc.get("n_raw", 0)
    if not oc.get("ok") or n_ind == 0:
        r.append({"topic": "Stock calls scored", "status": "No results yet",
                  "detail": "Each call is judged by the price a few trading days later, so the first results appear about "
                            f"{h} trading days after the new price tracking starts."})
    else:
        bull = oc["by_class"].get("BULLISH")
        prot = oc["by_class"].get("PROTECTIVE")
        reliable = any(c.get("reliable") for c in (bull, prot) if c)
        detail = " ".join([
            _calls_line("Buy calls (ENTRY, ACCUMULATE)", bull, "rose", h),
            _calls_line("Sell or trim calls", prot, "fell", h),
            f"{n_ind} independent calls (one per stock per day per call type) from {n_raw} decisions.",
        ])
        r.append({"topic": "Stock calls scored", "status": "Early read" if not reliable else "Measured", "detail": detail})

    # 4. data health
    fresh, stale, unarch = st["decisions_fresh_price"], st["decisions_stale_price"], st["decisions_unarchived"]
    flags = []
    if stale:
        flags.append(f"{stale} decisions used a stale price and are excluded from scoring")
    if unarch:
        flags.append(f"{unarch} decision rows not yet archived")
    r.append({"topic": "Data behind this", "status": "Check" if flags else "OK",
              "detail": f"{st['close_days']} days of closing prices captured; {fresh} decisions with a fresh price. "
                        + ("; ".join(flags) + "." if flags else "Nothing needs attention.")})
    return r


def render_markdown(data: Dict[str, Any]) -> str:
    rs = rows(data)
    if not rs:
        return ""
    lines = ["## What the engine has learned, and how sure it is", "",
             "Measurements only. Nothing here changes today's forecast or advice unless it says (applied).", "",
             "| Topic | State | Detail |", "|---|---|---|"]
    lines += [f"| {x['topic']} | {x['status']} | {x['detail']} |" for x in rs]
    return "\n".join(lines) + "\n"


_COLOURS = {"OK": "#15803d", "Measured": "#15803d", "Learning (applied)": "#15803d", "Promising, not applied": "#1d4ed8",
            "Check": "#b45309", "Early read": "#b45309", "Not learning yet": "#64748b", "Waiting for data": "#64748b",
            "No results yet": "#64748b", "Tested, no improvement": "#64748b"}


def render_html(data: Dict[str, Any]) -> str:
    """Email-safe card in the same style as the one-minute layer. '' when there is nothing to show."""
    rs = rows(data)
    if not rs:
        return ""
    E = html.escape
    try:
        import report_priority_layer as rpl
        card = rpl._card
    except Exception:  # noqa: BLE001 - own minimal card if the layer's helper is unavailable
        def card(title, body, sub=""):
            return (f'<div style="background:#ffffff;border:1px solid #e2e8f0;border-radius:8px;margin-bottom:20px;">'
                    f'<div style="padding:12px 16px;background:#f8fafc;font-size:14px;font-weight:800;">{E(title)}</div>'
                    f'<div style="padding:16px;">{body}</div></div>')
    cells = []
    for x in rs:
        col = _COLOURS.get(x["status"], "#334155")
        cells.append(
            '<tr>'
            f'<td style="padding:8px 10px;border-bottom:1px solid #e2e8f0;font-size:13px;font-weight:700;vertical-align:top;width:26%;">{E(x["topic"])}</td>'
            f'<td style="padding:8px 10px;border-bottom:1px solid #e2e8f0;font-size:13px;font-weight:800;color:{col};vertical-align:top;width:20%;">{E(x["status"])}</td>'
            f'<td style="padding:8px 10px;border-bottom:1px solid #e2e8f0;font-size:13px;color:#334155;vertical-align:top;">{E(x["detail"])}</td>'
            '</tr>')
    body = ('<table width="100%" cellpadding="0" cellspacing="0" border="0" style="border-collapse:collapse;">'
            + "".join(cells) + '</table>')
    return card("What the engine has learned, and how sure it is", body,
                "Measurements only. Nothing here changes today's forecast or advice unless it says (applied).")


def _main(argv: List[str]) -> int:
    import argparse
    import os
    ap = argparse.ArgumentParser(description="Print the learning summary from portfolio.db")
    ap.add_argument("--db", default=os.getenv("PORTFOLIO_DB_PATH", "portfolio.db"))
    ap.add_argument("--horizon", type=int, default=3)
    a = ap.parse_args(argv)
    from portfolio_manager import PortfolioManager
    text = render_markdown(collect(PortfolioManager(db_path=a.db), horizon=a.horizon))
    print(text or "Learning summary unavailable.")
    return 0


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
