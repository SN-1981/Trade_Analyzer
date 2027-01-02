"""P9: sector breadth. Display and intraday proxy only - never an input to forecasts or calibration.

Two views, always labelled: "close <date>" = all mapped constituents from NSE Bhavcopy closes;
"watchlist proxy" = only the names the runner already quotes this interval. Public functions never raise.
"""
from __future__ import annotations

import logging
import os
from datetime import datetime, timedelta
from statistics import median
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

import sector_map
from ist_clock import now_ist

_logger = logging.getLogger("sutrana.sector")

MIN_MEMBERS_EOD = 3
MIN_MEMBERS_INTRADAY = 2
MIN_SECTORS_FOR_DIVERGENCE = 5
MAX_PLAUSIBLE_MOVE_PCT = 25.0   # beyond this it is a split/bonus artefact, not a day's move
EOD_MAX_AGE_DAYS = 4
KEEP_DAYS = 60

_interval: Dict[str, Any] = {}  # this interval's fresh watchlist quotes, set by the mark-stocks phase


def _returns(prices: Dict[str, float], priors: Dict[str, float]) -> Dict[str, float]:
    out = {}
    for ticker, px in prices.items():
        prev = priors.get(ticker)
        try:
            ret = (float(px) / float(prev) - 1.0) * 100.0
        except (TypeError, ValueError, ZeroDivisionError):
            continue
        if abs(ret) <= MAX_PLAUSIBLE_MOVE_PCT:
            out[ticker] = ret
    return out


def _summarise(returns: Dict[str, float], mapping: Dict[str, str], min_members: int) -> Dict[str, Any]:
    groups: Dict[str, List[float]] = {}
    for ticker, ret in returns.items():
        if ticker in mapping:
            groups.setdefault(mapping[ticker], []).append(ret)
    sectors = {name: {"median_pct": round(median(v), 2), "advancing_pct": round(100.0 * sum(r > 0 for r in v) / len(v), 1),
                      "n": len(v)} for name, v in groups.items() if len(v) >= min_members}
    if not sectors:
        return {"ok": False}
    ranked = sorted(sectors.items(), key=lambda kv: (-kv[1]["median_pct"], kv[0]))
    return {"ok": True, "sectors": sectors, "total": len(sectors),
            "advancing": sum(s["median_pct"] > 0 for s in sectors.values()),
            "leaders": [[n, s["median_pct"]] for n, s in ranked[:2] if s["median_pct"] > 0],
            "laggards": [[n, s["median_pct"]] for n, s in ranked[::-1][:2] if s["median_pct"] < 0]}


def daily_breadth(portfolio, trading_date: str) -> Dict[str, Any]:
    try:
        mapping = sector_map.load_map(portfolio)
        with portfolio._get_connection() as c:
            rows = c.execute("SELECT ticker, close, prev_close FROM sector_daily_close WHERE trading_date = ?",
                             (str(trading_date)[:10],)).fetchall()
        out = _summarise(_returns({r[0]: r[1] for r in rows}, {r[0]: r[2] for r in rows}), mapping, MIN_MEMBERS_EOD)
        if out["ok"]:
            out.update(basis="close", date=str(trading_date)[:10])
        return out
    except Exception as exc:  # noqa: BLE001
        _logger.debug("daily breadth unavailable: %s", exc)
        return {"ok": False}


def intraday_breadth(fresh_prices: Dict[str, float], prior_closes: Dict[str, float],
                     mapping: Dict[str, str]) -> Dict[str, Any]:
    try:
        prices = {sector_map.normalize(t): p for t, p in (fresh_prices or {}).items()}
        priors = {sector_map.normalize(t): p for t, p in (prior_closes or {}).items()}
        returns = _returns(prices, priors)
        out = _summarise(returns, mapping, MIN_MEMBERS_INTRADAY)
        if out["ok"]:
            out.update(basis="watchlist proxy", returns={t: round(r, 3) for t, r in returns.items()})
        return out
    except Exception as exc:  # noqa: BLE001
        _logger.debug("intraday breadth unavailable: %s", exc)
        return {"ok": False}


def divergence(composite_score: Any, breadth: Dict[str, Any]) -> bool:
    """Index score and sector participation disagree. Evidence for the reader only."""
    try:
        if not breadth.get("ok") or breadth["total"] < MIN_SECTORS_FOR_DIVERGENCE:
            return False
        share, score = breadth["advancing"] / breadth["total"], float(composite_score)
        return (score > 20 and share < 0.40) or (score < -20 and share > 0.60)
    except (KeyError, TypeError, ValueError, ZeroDivisionError):
        return False


def format_line(breadth: Dict[str, Any]) -> str:
    if not breadth.get("ok"):
        return ""
    label = "watchlist proxy" if breadth.get("basis") == "watchlist proxy" else \
        f"close {datetime.strptime(breadth['date'], '%Y-%m-%d').strftime('%d-%b')}"
    parts = [f"{breadth['advancing']}/{breadth['total']} advancing ({label})"]
    for title, key in (("Leaders", "leaders"), ("Laggards", "laggards")):
        if breadth.get(key):
            parts.append(f"{title}: " + ", ".join(f"{n} {v:+.1f}%" for n, v in breadth[key]))
    return " | ".join(parts)


def _previous_trading_day(today: datetime, is_trading_day: Callable[[datetime], bool]) -> Optional[str]:
    day = today
    for _ in range(10):
        day -= timedelta(days=1)
        if is_trading_day(day):
            return day.strftime("%Y-%m-%d")
    return None


def _prior_closes(portfolio, day: str) -> Dict[str, float]:
    out: Dict[str, float] = {}
    with portfolio._get_connection() as c:
        for table in ("sector_daily_close", "stock_daily_close"):  # the watchlist capture wins
            try:
                out.update({r[0]: r[1] for r in c.execute(
                    f"SELECT ticker, close FROM {table} WHERE trading_date = ?", (day,))})
            except Exception as exc:  # noqa: BLE001 - table not created yet
                _logger.debug("prior closes from %s skipped: %s", table, exc)
    return out


def set_interval_prices(fresh_prices: Dict[str, float]) -> None:
    _interval.clear()
    _interval.update(fresh_prices or {})


def snapshot(portfolio, now: Optional[datetime] = None,
             is_trading_day: Callable[[datetime], bool] = lambda d: d.weekday() < 5) -> Dict[str, Any]:
    """What to show this interval: today's full close breadth, else today's proxy, else the last close. Read-only."""
    try:
        now = now or now_ist()
        today = now.strftime("%Y-%m-%d")
        close = daily_breadth(portfolio, today)
        prior_day = _previous_trading_day(now, is_trading_day)
        proxy = intraday_breadth(_interval, _prior_closes(portfolio, prior_day), sector_map.load_map(portfolio)) \
            if _interval and prior_day and is_trading_day(now) else {"ok": False}
        out = close if close["ok"] else proxy
        if not out["ok"]:
            with portfolio._get_connection() as c:
                row = c.execute("SELECT MAX(trading_date) FROM sector_daily_close WHERE trading_date >= ?",
                                ((now - timedelta(days=EOD_MAX_AGE_DAYS)).strftime("%Y-%m-%d"),)).fetchone()
            out = daily_breadth(portfolio, row[0]) if row and row[0] else {"ok": False}
            out["current"] = False
        else:
            out["current"] = True
        if out["ok"]:
            out["line"] = format_line(out)
        return out
    except Exception as exc:  # noqa: BLE001
        _logger.debug("sector breadth unavailable: %s", exc)
        return {"ok": False}


def peer_returns(portfolio, now: Optional[datetime] = None,
                 is_trading_day: Callable[[datetime], bool] = lambda d: d.weekday() < 5) -> Dict[str, float]:
    """{ticker: median move of its sector peers this interval, excluding itself}; needs two peers."""
    try:
        now = now or now_ist()
        mapping = sector_map.load_map(portfolio)
        prior_day = _previous_trading_day(now, is_trading_day)
        if not mapping or not prior_day or not is_trading_day(now):
            return {}
        returns = intraday_breadth(_interval, _prior_closes(portfolio, prior_day), mapping).get("returns", {})
        out = {}
        for ticker in _interval:
            peers = [r for t, r in returns.items() if t != ticker and mapping.get(t) == mapping.get(ticker)]
            if mapping.get(ticker) and len(peers) >= 2:
                out[ticker] = round(median(peers), 3)
        return out
    except Exception as exc:  # noqa: BLE001
        _logger.debug("peer returns unavailable: %s", exc)
        return {}


def capture_closes(portfolio, log: Optional[Callable] = None, now: Optional[datetime] = None) -> int:
    """Post-close: fetch constituent closes (50 per request) and store them under the QUOTE'S OWN date.

    Repeats at later post-close intervals only until today's date has been stored. Never raises.
    """
    if not sector_map.network_allowed():
        return 0
    try:
        now = now or now_ist()
        today = now.strftime("%Y-%m-%d")
        if sector_map.get_meta(portfolio, "capture_date") == today:
            return 0
        tickers = sorted(sector_map.load_map(portfolio))
        if not tickers:
            return 0
        from kite_mcp_server import query_nse_bhavcopy_quotes
        quotes = query_nse_bhavcopy_quotes(tickers, timeout=8, budget_sec=60)
        stamp = now.strftime("%Y-%m-%d %H:%M:%S")
        rows = [(q["date"], t, q["close"], q["prev_close"], stamp) for t, q in quotes.items()
                if q.get("date") and q["date"] <= today]
        if not rows:
            if log:
                why = "no quotes returned" if not quotes else \
                    f"quotes carry no usable trade date (fields: {next(iter(quotes.values())).get('fields')})"
                log("SECTOR_BREADTH", f"close capture skipped: {why}", level="WARN")
            return 0
        with portfolio._get_connection() as c:
            sector_map.ensure_tables(c)
            c.executemany("INSERT OR REPLACE INTO sector_daily_close (trading_date, ticker, close, prev_close, "
                          "captured_at) VALUES (?,?,?,?,?)", rows)
            c.execute("DELETE FROM sector_daily_close WHERE trading_date < ?",
                      ((now - timedelta(days=KEEP_DAYS)).strftime("%Y-%m-%d"),))
            c.commit()
        latest = max(r[0] for r in rows)
        # Done for the day only with today's date and most of the universe.
        if sum(r[0] == today for r in rows) >= 0.8 * len(tickers):
            sector_map.set_meta(portfolio, "capture_date", today)
        if log:
            log("SECTOR_BREADTH", f"stored {len(rows)}/{len(tickers)} constituent closes (dated {latest})")
        return len(rows)
    except Exception as exc:  # noqa: BLE001
        _logger.debug("constituent close capture skipped: %s", exc)
        if log:
            log("SECTOR_BREADTH", f"close capture skipped: {type(exc).__name__}", level="WARN")
        return 0


def log_on_change(portfolio, breadth: Dict[str, Any], diverged: bool, log: Callable, write: bool = True) -> None:
    try:
        if not write or not breadth.get("ok"):
            return
        key = f"{breadth.get('basis')}:{breadth.get('advancing')}/{breadth.get('total')}:{int(diverged)}"
        if sector_map.get_meta(portfolio, "last_logged") != key:
            sector_map.set_meta(portfolio, "last_logged", key)
            log("SECTOR_BREADTH", format_line(breadth).encode("ascii", "replace").decode()
                + (" | DIVERGENCE" if diverged else ""))
    except Exception as exc:  # noqa: BLE001
        _logger.debug("breadth telemetry skipped: %s", exc)


def factor_enabled() -> bool:
    """Opt-in: lets peer momentum move the stock macro factor (changes scores, so off by default)."""
    return sector_map.enabled() and os.getenv("SUTRANA_SECTOR_FACTOR", "0").strip().lower() in ("1", "true", "yes", "on")
