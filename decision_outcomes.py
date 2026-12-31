"""ENH-24: score stock decisions against what the price did next.

Until now the stock engine wrote ~800 decisions a day and never checked any of them. This module closes that
loop in the simplest honest way:

    decision (ticker, directive, score, price at decision time)  +  later daily closes  ->  forward return, hit/miss

Inputs (all produced by the running system, no new data feed):
  * stock_decision_matrix.spot      price when the decision was made
  * stock_decision_matrix.spot_fresh   1 if that price was fetched within ~20 minutes of the decision (ENH-25)
  * stock_daily_close               one post-close price per ticker per trading day
  * daily_market_snapshot.nifty_close   used to also judge each call relative to the market

Only decisions with a FRESH price are scored. A decision made on a stale price (the live feed failed, so the last
stored price was reused) would produce a meaningless return, so it is counted as ``stale_spot_skipped`` and left out;
decisions whose price age is unknown (made before ENH-25) are ``unflagged_skipped`` unless ``include_unflagged``.

Rules (deliberately simple and written down so they can be argued with):
  * Horizons: 1, 3 and 5 TRADING days after the decision date (weekends and NSE holidays skipped).
  * return = close(target day) / spot - 1.   excess = return - NIFTY return over the same window.
  * ENTRY, PARTIALLY_ACCUMULATE  = bullish calls: hit when the return is above zero.
  * PARTIALLY_EXIT, DEFENSIVE_TRIM, EXIT, FULL_SETTLE = protective calls: hit when the return is below zero
    (the sale avoided a fall). FULL_SETTLE also fires on reaching a target, so its hit rate understates how
    well it did; read it with that in mind.
  * HOLD = neutral: the return is recorded as a baseline, no hit or miss is assigned.
  * hit_abs uses the raw return; hit_rel uses the excess over NIFTY (NULL when NIFTY closes are missing).

Statistics: one stock gets a decision every interval (~40 a day), and those are not independent. Summaries
count ONE observation per (day, ticker, directive): the first decision of the day with that directive.
Cells with fewer than ``min_n`` observations are labelled unreliable instead of being shown as a verdict.

Run ``python decision_outcomes.py`` for a printed summary of the live database.
"""
from __future__ import annotations

import math
import os
import sys
from datetime import date, datetime, timedelta
from typing import Any, Dict, Iterable, List, Optional, Tuple

from ist_clock import now_ist

HORIZONS: Tuple[int, ...] = (1, 3, 5)
BULLISH = frozenset({"ENTRY", "PARTIALLY_ACCUMULATE"})
PROTECTIVE = frozenset({"PARTIALLY_EXIT", "DEFENSIVE_TRIM", "EXIT", "FULL_SETTLE"})
SCORE_BUCKET_EDGES: Tuple[float, ...] = (-100.0, -40.0, -10.0, 10.0, 40.0, 100.01)
LOOKBACK_DAYS = 45


def directive_class(directive: Optional[str]) -> str:
    d = str(directive or "").upper().strip()
    if d in BULLISH:
        return "BULLISH"
    if d in PROTECTIVE:
        return "PROTECTIVE"
    return "NEUTRAL"


# --------------------------------------------------------------------------- calendar
def _is_trading_day(day: date) -> bool:
    """Weekday + NSE holiday file check (same rule the health watchdog uses)."""
    try:
        from health_watchdog import _is_trading_day_ist
        return bool(_is_trading_day_ist(day))
    except Exception:  # noqa: BLE001 - fall back to weekdays only
        return day.weekday() < 5


def add_trading_days(start: date, n: int) -> date:
    """The date ``n`` trading days after ``start`` (n >= 1)."""
    d = start
    left = int(n)
    guard = 0
    while left > 0 and guard < 60:
        d += timedelta(days=1)
        guard += 1
        if _is_trading_day(d):
            left -= 1
    return d


# --------------------------------------------------------------------------- statistics
def wilson_interval(hits: int, n: int, z: float = 1.96) -> Tuple[float, float]:
    """95% Wilson score interval for a hit rate (fractions). (0, 1) when n == 0."""
    if n <= 0:
        return (0.0, 1.0)
    p = hits / n
    denom = 1.0 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return (max(0.0, centre - half), min(1.0, centre + half))


def _hit(cls: str, value: Optional[float]) -> Optional[int]:
    if value is None or cls == "NEUTRAL":
        return None
    if cls == "BULLISH":
        return 1 if value > 0 else 0
    return 1 if value < 0 else 0   # PROTECTIVE: the price fell after we reduced


# --------------------------------------------------------------------------- scoring
def score_pending_outcomes(portfolio, as_of: Optional[date] = None, horizons: Iterable[int] = HORIZONS,
                           lookback_days: int = LOOKBACK_DAYS, max_rows: int = 50000,
                           include_unflagged: bool = False) -> Dict[str, Any]:
    """Score every decision whose horizon has arrived and has not been scored yet. Idempotent. Never raises.

    Returns {"scored", "pending", "missing_close", "no_spot_skipped", "stale_spot_skipped", "unflagged_skipped", "examined"}:
      pending            the target date has not arrived (or today's close is not captured yet)
      missing_close      the target date passed but no close was captured for that ticker (cannot be scored)
      stale_spot_skipped the decision's price was older than the freshness limit (not a trustworthy starting price)
      unflagged_skipped  the decision's price age was never recorded (decisions made before ENH-25)
    """
    out = {"scored": 0, "pending": 0, "missing_close": 0, "no_spot_skipped": 0,
           "stale_spot_skipped": 0, "unflagged_skipped": 0, "examined": 0}
    try:
        as_of = as_of or now_ist().date()
        horizons = tuple(int(h) for h in horizons)
        start = (as_of - timedelta(days=int(lookback_days))).strftime("%Y-%m-%d")
        with portfolio._get_connection() as c:
            decisions = c.execute(
                "SELECT id, trading_date, interval_id, ticker, action_directive, composite_score, spot, spot_fresh "
                "FROM stock_decision_matrix WHERE trading_date >= ? ORDER BY id LIMIT ?", (start, int(max_rows))).fetchall()
            done = {(r[0], r[1]) for r in c.execute(
                "SELECT decision_id, horizon_days FROM stock_decision_outcomes WHERE trading_date >= ?", (start,))}
            closes = {(r[0], r[1]): float(r[2]) for r in c.execute(
                "SELECT trading_date, ticker, close FROM stock_daily_close WHERE trading_date >= ?", (start,))}
            nifty = {r[0]: float(r[1]) for r in c.execute(
                "SELECT trading_date, nifty_close FROM daily_market_snapshot "
                "WHERE trading_date >= ? AND nifty_close IS NOT NULL AND nifty_close > 0", (start,))}
            now_str = now_ist().strftime("%Y-%m-%d %H:%M:%S")
            batch: List[tuple] = []
            for d in decisions:
                spot = d[6]
                if spot is None or float(spot) <= 0:
                    out["no_spot_skipped"] += 1
                    continue
                if d[7] == 0:
                    out["stale_spot_skipped"] += 1
                    continue
                if d[7] is None and not include_unflagged:
                    out["unflagged_skipped"] += 1
                    continue
                out["examined"] += 1
                dec_date = datetime.strptime(str(d[1])[:10], "%Y-%m-%d").date()
                cls = directive_class(d[4])
                for h in horizons:
                    if (d[0], h) in done:
                        continue
                    target = add_trading_days(dec_date, h)
                    tkey = target.strftime("%Y-%m-%d")
                    px = closes.get((tkey, str(d[3]).upper()))
                    if px is None:
                        out["pending" if target >= as_of else "missing_close"] += 1
                        continue
                    ret = (px / float(spot) - 1.0) * 100.0
                    n0, n1 = nifty.get(str(d[1])[:10]), nifty.get(tkey)
                    nret = ((n1 / n0 - 1.0) * 100.0) if (n0 and n1) else None
                    excess = (ret - nret) if nret is not None else None
                    batch.append((d[0], h, str(d[1])[:10], d[2], str(d[3]).upper(), str(d[4]).upper(), d[5],
                                  float(spot), tkey, px, round(ret, 4),
                                  None if nret is None else round(nret, 4),
                                  None if excess is None else round(excess, 4),
                                  _hit(cls, ret), _hit(cls, excess), now_str))
            if batch:
                c.executemany(
                    "INSERT OR IGNORE INTO stock_decision_outcomes (decision_id, horizon_days, trading_date, interval_id, "
                    "ticker, directive, composite_score, spot, target_date, close_price, ret_pct, nifty_ret_pct, "
                    "excess_pct, hit_abs, hit_rel, scored_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", batch)
                c.commit()
            out["scored"] = len(batch)
    except Exception as exc:  # noqa: BLE001 - scoring is a diagnostic, never fail the interval
        out["error"] = f"{type(exc).__name__}: {exc}"
    return out


# --------------------------------------------------------------------------- interim (intraday, derived only)
def interim_snapshot(portfolio, live_spots: Dict[str, float], as_of: Optional[date] = None,
                     current_interval_id: Optional[int] = None, lookback_days: int = LOOKBACK_DAYS) -> Dict[str, Any]:
    """How recorded directives are doing against the live price. Reads only; writes nothing. Never raises.

    ``live_spots`` must hold FRESH prices only. A decision's price counts only when ``spot_fresh`` = 1.

    Returns {"ok", "tickers", "buckets"}:
      tickers  tickers whose latest directive is protective (EXIT/TRIM) and was first given before today:
               {ticker: {"directive", "since", "ret_pct"}}; "since" starts the current unbroken run of days
      buckets  one observation per (ticker, day): {class: {"n", "mean_ret_pct"}}
    """
    out: Dict[str, Any] = {"ok": True, "tickers": {}, "buckets": {}}
    try:
        today = (as_of or now_ist().date()).strftime("%Y-%m-%d")
        start = ((as_of or now_ist().date()) - timedelta(days=int(lookback_days))).strftime("%Y-%m-%d")
        spots = {str(k).upper(): float(v) for k, v in (live_spots or {}).items() if v and float(v) > 0}
        if not spots:
            return out
        marks = ",".join("?" * len(spots))
        conn = portfolio._get_connection()
        try:
            rows = conn.execute(
                "SELECT UPPER(ticker), trading_date, interval_id, action_directive, spot, spot_fresh "
                "FROM stock_decision_matrix WHERE trading_date >= ? AND trading_date <= ? "
                f"AND UPPER(ticker) IN ({marks}) ORDER BY trading_date, id", (start, today, *spots)).fetchall()
        finally:
            conn.close()
        days: Dict[str, Dict[str, List[tuple]]] = {}
        for ticker, day, interval_id, directive, spot, fresh in rows:
            days.setdefault(ticker, {}).setdefault(str(day)[:10], []).append(
                (interval_id, str(directive).upper(), spot, fresh))
        obs: Dict[str, List[float]] = {}
        for ticker, by_day in days.items():
            anchors: Dict[str, Tuple[str, str, Optional[float]]] = {}  # day -> (class, directive, spot)
            for day, recs in by_day.items():
                cls = directive_class(recs[-1][1])   # the day's standing call is its latest one
                px = next((float(s) for i, d, s, f in recs
                           if directive_class(d) == cls and f == 1 and s and float(s) > 0
                           and not (day == today and i == current_interval_id)), None)
                anchors[day] = (cls, recs[-1][1], px)
                if px:
                    obs.setdefault(cls, []).append((spots[ticker] / px - 1.0) * 100.0)
            ordered = sorted(anchors, reverse=True)
            if anchors[ordered[0]][0] != "PROTECTIVE":
                continue
            first = None
            for day in ordered:
                cls, directive, px = anchors[day]
                if cls != "PROTECTIVE":
                    break
                if px and day < today:
                    first = (day, directive, px)
            if first:
                out["tickers"][ticker] = {"directive": first[1], "since": first[0],
                                          "ret_pct": round((spots[ticker] / first[2] - 1.0) * 100.0, 2)}
        out["buckets"] = {k: {"n": len(v), "mean_ret_pct": round(sum(v) / len(v), 2)} for k, v in sorted(obs.items())}
    except Exception as exc:  # noqa: BLE001 - diagnostic only, never fail the interval
        out = {"ok": False, "tickers": {}, "buckets": {}, "error": f"{type(exc).__name__}: {exc}"}
    return out


# --------------------------------------------------------------------------- summary
def _bucket(score: Optional[float]) -> str:
    if score is None:
        return "n/a"
    for lo, hi in zip(SCORE_BUCKET_EDGES, SCORE_BUCKET_EDGES[1:]):
        if lo <= score < hi:
            return f"{lo:+.0f}..{min(hi, 100):+.0f}"
    return "n/a"


def _cell(rows: List[tuple], min_n: int) -> Dict[str, Any]:
    n = len(rows)
    judged = [r for r in rows if r[0] is not None]       # r = (hit_abs, hit_rel, ret, excess)
    hits = sum(1 for r in judged if r[0] == 1)
    lo, hi = wilson_interval(hits, len(judged))
    rel = [r for r in rows if r[1] is not None]
    rets = [r[2] for r in rows if r[2] is not None]
    exc = [r[3] for r in rows if r[3] is not None]
    return {
        "n": n,
        "n_judged": len(judged),
        "hit_rate_abs": (hits / len(judged)) if judged else None,
        "hit_ci95": (round(lo, 3), round(hi, 3)) if judged else None,
        "hit_rate_rel": (sum(1 for r in rel if r[1] == 1) / len(rel)) if rel else None,
        "mean_ret_pct": round(sum(rets) / len(rets), 3) if rets else None,
        "mean_excess_pct": round(sum(exc) / len(exc), 3) if exc else None,
        "reliable": len(judged) >= min_n if judged else n >= min_n,
    }


def summarize_outcomes(portfolio, horizon: int = 3, min_n: int = 30) -> Dict[str, Any]:
    """Hit rates by directive class, directive and score bucket at one horizon (one observation per day/ticker/directive)."""
    res: Dict[str, Any] = {"horizon": int(horizon), "min_n": int(min_n), "ok": True,
                           "by_class": {}, "by_directive": {}, "by_bucket": {}}
    try:
        with portfolio._get_connection() as c:
            res["n_raw"] = c.execute("SELECT COUNT(*) FROM stock_decision_outcomes WHERE horizon_days = ?", (horizon,)).fetchone()[0]
            rows = c.execute(
                "SELECT directive, composite_score, hit_abs, hit_rel, ret_pct, excess_pct FROM stock_decision_outcomes "
                "WHERE horizon_days = ? AND decision_id IN (SELECT MIN(decision_id) FROM stock_decision_outcomes "
                "WHERE horizon_days = ? GROUP BY trading_date, ticker, directive)", (horizon, horizon)).fetchall()
        res["n_independent"] = len(rows)
        groups: Dict[str, Dict[str, List[tuple]]] = {"by_class": {}, "by_directive": {}, "by_bucket": {}}
        for directive, score, ha, hr, ret, exc in rows:
            cell = (ha, hr, ret, exc)
            cls = directive_class(directive)
            groups["by_class"].setdefault(cls, []).append(cell)
            groups["by_directive"].setdefault(str(directive), []).append(cell)
            if cls != "NEUTRAL":
                groups["by_bucket"].setdefault(f"{cls} | score {_bucket(score)}", []).append(cell)
        for k, g in groups.items():
            res[k] = {name: _cell(v, min_n) for name, v in sorted(g.items())}
    except Exception as exc:  # noqa: BLE001
        res["ok"] = False
        res["error"] = f"{type(exc).__name__}: {exc}"
    return res


def format_summary(s: Dict[str, Any]) -> str:
    if not s.get("ok"):
        return f"outcome summary unavailable ({s.get('error')})"
    lines = [f"Stock decision outcomes at +{s['horizon']} trading days "
             f"({s.get('n_independent', 0)} independent observations from {s.get('n_raw', 0)} scored decisions; "
             f"cells under {s['min_n']} are marked UNRELIABLE)"]
    for title, key in (("By type", "by_class"), ("By directive", "by_directive"), ("By score bucket", "by_bucket")):
        if not s.get(key):
            continue
        lines.append(f"\n{title}")
        lines.append(f"{'':<42}{'n':>5}{'hit%':>7}{'95% range':>14}{'avg ret%':>10}{'vs NIFTY%':>11}  note")
        for name, c in s[key].items():
            hit = "  n/a" if c["hit_rate_abs"] is None else f"{c['hit_rate_abs'] * 100:5.0f}"
            ci = "" if not c["hit_ci95"] else f"{c['hit_ci95'][0] * 100:.0f}-{c['hit_ci95'][1] * 100:.0f}%"
            ret = "" if c["mean_ret_pct"] is None else f"{c['mean_ret_pct']:+.2f}"
            exc = "" if c["mean_excess_pct"] is None else f"{c['mean_excess_pct']:+.2f}"
            lines.append(f"{name:<42}{c['n']:>5}{hit:>7}{ci:>14}{ret:>10}{exc:>11}  {'' if c['reliable'] else 'UNRELIABLE'}")
    return "\n".join(lines)


def format_state_line(portfolio, horizon: int = 3) -> str:
    """Short fragment for the LEARNING_STATE telemetry line."""
    try:
        with portfolio._get_connection() as c:
            n = c.execute("SELECT COUNT(*) FROM stock_decision_outcomes WHERE horizon_days = ?", (horizon,)).fetchone()[0]
            days = c.execute("SELECT COUNT(DISTINCT trading_date) FROM stock_daily_close").fetchone()[0]
        return f"outcomes_scored_h{horizon}={n} close_days={days}"
    except Exception:  # noqa: BLE001
        return "outcomes_scored=unavailable"


def _main(argv: List[str]) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="Print stock decision outcome statistics from portfolio.db")
    ap.add_argument("--db", default=os.getenv("PORTFOLIO_DB_PATH", "portfolio.db"))
    ap.add_argument("--horizon", type=int, default=3, choices=HORIZONS)
    ap.add_argument("--min-n", type=int, default=30)
    ap.add_argument("--score-now", action="store_true", help="score anything due before printing")
    a = ap.parse_args(argv)
    from portfolio_manager import PortfolioManager
    pm = PortfolioManager(db_path=a.db)
    if a.score_now:
        print("scored:", score_pending_outcomes(pm))
    print(format_summary(summarize_outcomes(pm, a.horizon, a.min_n)))
    return 0


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
