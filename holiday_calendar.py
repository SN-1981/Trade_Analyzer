"""NSE trading-holiday calendar: the single loader for holidays_YYYY.json (P10).

Fail-open: with no holiday data, weekdays are trading days, but a missing current-year
file is logged. The network is touched only by refresh_if_enabled() (opt-in, cold path).
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import sys
import urllib.request
from datetime import date, datetime, timedelta, timezone
from typing import Callable, Optional

from state_io import atomic_write_json

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
_IST = timezone(timedelta(hours=5, minutes=30))
_FILE_RE = re.compile(r"^holidays_(\d{4})\.json$")
_logger = logging.getLogger("sutrana")

# Candidate refresh sources. Best effort: NSE API hosts often refuse non-browser clients.
REFRESH_SOURCES = ("https://www.nseindia.com/api/holiday-master?type=trading",)
MIN_REFRESH_ENTRIES = 8  # a shorter list is treated as truncated and never written

_CACHE: dict = {}      # year -> {path, mtime, month, holidays, special, partial}
_WARNED: set = set()   # keys of warnings already emitted by this process


def _default_emit(category: str, message: str, level: str = "INFO") -> None:
    _logger.log(logging.WARNING if level == "WARN" else logging.INFO, "[%s] %s", category, message)


_emit: Callable = _default_emit


def set_telemetry(sink: Callable) -> None:
    """The runner passes its log_telemetry so calendar events reach the daily log."""
    global _emit
    _emit = sink


def reset_cache() -> None:
    _CACHE.clear()
    _WARNED.clear()


def _now() -> datetime:
    return datetime.now(_IST)


def _log(category: str, message: str, level: str = "INFO", once: Optional[tuple] = None) -> None:
    if once is not None:
        if once in _WARNED:
            return
        _WARNED.add(once)
    try:
        _emit(category, message, level=level)
    except Exception:  # noqa: BLE001 - telemetry never breaks the calendar
        _logger.warning("[%s] %s", category, message)


def _year_path(year: int) -> str:
    return os.path.join(BASE_DIR, f"holidays_{year}.json")


def _fallback_path(year: int) -> Optional[str]:
    """Newest file not after `year`, else the newest file there is."""
    try:
        years = sorted(int(m.group(1)) for m in map(_FILE_RE.match, os.listdir(BASE_DIR)) if m)
    except OSError:
        return None
    if not years:
        return None
    return _year_path(max([y for y in years if y <= year] or years))


def _load(year: int, path: str) -> dict:
    """Cached read; reloads on a new month, a changed file or a different path."""
    entry = _CACHE.get(year)
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        mtime = 0
    month = (_now().year, _now().month)
    if entry and entry["path"] == path and entry["mtime"] == mtime and entry["month"] == month:
        return entry
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        holidays = data.get("holidays", {})
        special = data.get("special_sessions", {})
        if not isinstance(holidays, dict) or not isinstance(special, dict):
            raise ValueError("holidays and special_sessions must be objects")
    except (OSError, ValueError, AttributeError) as exc:
        _log("CALENDAR_REFRESH", f"Calendar load error for {path}: {exc}", "WARN", once=("load", path, mtime))
        if entry and entry["path"] == path:
            return entry  # a half-saved edit keeps the last good copy
        return {"path": path, "mtime": mtime, "month": month, "holidays": {}, "special": {}, "partial": False}
    new = {"path": path, "mtime": mtime, "month": month, "holidays": holidays,
           "special": special, "partial": bool(data.get("_partial"))}
    _CACHE[year] = new
    if entry:
        _log("CALENDAR_REFRESH",
             f"Holiday calendar reloaded from {os.path.basename(path)} ({len(holidays)} holidays).")
    return new


def _warn_missing(year: int) -> None:
    _log("HOLIDAY_FILE_MISSING",
         f"holidays_{year}.json not found: {year} weekday holidays are NOT known and will be treated "
         f"as trading days. Add the file from the NSE circular.", "WARN", once=("missing", year))


def get_holiday_calendar(target_dt: Optional[date] = None, force_refresh: bool = False) -> tuple[dict, dict]:
    """(holidays, special_sessions) for the year of `target_dt` (default: today IST). Never raises."""
    year = (target_dt or _now()).year
    if force_refresh:
        _CACHE.pop(year, None)
    path = _year_path(year)
    if not os.path.exists(path):
        _warn_missing(year)
        path = _fallback_path(year)
        if path is None:
            return {}, {}
    entry = _load(year, path)
    if entry["partial"]:
        _log("HOLIDAY_PARTIAL", f"{os.path.basename(path)} is marked partial: some holidays are missing.",
             "WARN", once=("partial", year, _now().date()))
    return entry["holidays"], entry["special"]


def get_holidays_set(year: Optional[int] = None) -> set:
    return set(get_holiday_calendar(date(year, 1, 1) if year else None)[0])


def get_holidays_span(first_year: int, last_year: int) -> set:
    """Holidays of every year in the range that has a file (for ranges crossing New Year)."""
    today = _now()
    found: set = set()
    for year in range(first_year, last_year + 1):
        if os.path.exists(_year_path(year)):
            found |= get_holidays_set(year)
        elif year == today.year or (today.month == 12 and year == today.year + 1):
            _warn_missing(year)
    return found


def holidays_around(day) -> set:
    """Holidays for the year before, of and after `day` (date or YYYY-MM-DD): expiry arithmetic."""
    try:
        year = int(str(day)[:4])
        return get_holidays_span(year - 1, year + 1)
    except ValueError:
        return set()


def is_trading_day(d: date) -> bool:
    return d.weekday() < 5 and d.strftime("%Y-%m-%d") not in get_holidays_set(d.year)


# --------------------------------------------------------------------------- opt-in refresh
def _http_get(url: str, timeout: float) -> bytes:
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)", "Accept": "application/json",
        "Referer": "https://www.nseindia.com"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        if getattr(resp, "status", 200) != 200:
            raise OSError(f"HTTP {resp.status}")
        return resp.read()


def _parse(raw: bytes, year: int) -> dict:
    data = json.loads(raw.decode("utf-8"))
    rows = data.get("FO") or data.get("CM") or []
    out = {}
    for row in rows:
        day = datetime.strptime(row["tradingDate"], "%d-%b-%Y").date()
        if day.year != year:
            raise ValueError(f"entry {day} is outside {year}")
        out[day.isoformat()] = str(row["description"]).strip()
    if len(out) < MIN_REFRESH_ENTRIES:
        raise ValueError(f"only {len(out)} entries")
    return dict(sorted(out.items()))


def refresh_from_nse(year: int, timeout: float = 8.0) -> str:
    """'written', 'unchanged' or 'skipped'. Writes only parsed, year-matching data. Never raises."""
    errors = []
    for url in REFRESH_SOURCES:
        try:
            holidays = _parse(_http_get(url, timeout), year)
        except Exception as exc:  # noqa: BLE001 - probe, report, never fabricate
            errors.append(f"{url}: {exc}")
            continue
        try:
            path = _year_path(year)
            old: dict = {}
            if os.path.exists(path):
                try:
                    with open(path, "r", encoding="utf-8") as f:
                        old = json.load(f)
                except ValueError:
                    old = {}
                if not old.get("_partial") and set(old.get("holidays", {})) == set(holidays):
                    return "unchanged"
                shutil.copy2(path, path + ".bak")
            new = {"_comment": f"NSE India Trading Holidays {year} (auto-refreshed)", "_source": url,
                   "_last_updated": _now().date().isoformat(), "holidays": holidays,
                   "special_sessions": old.get("special_sessions", {})}
            if not atomic_write_json(path, new):
                return "skipped"
            added = sorted(set(holidays) - set(old.get("holidays", {})))
            removed = sorted(set(old.get("holidays", {})) - set(holidays))
            _CACHE.pop(year, None)
            _log("CALENDAR_REFRESH", f"holidays_{year}.json written from {url} (added {added}, removed {removed}).",
                 "WARN" if removed else "INFO")
            return "written"
        except Exception as exc:  # noqa: BLE001
            errors.append(f"write failed: {exc}")
    _log("HOLIDAY_REFRESH_SKIPPED", f"{year}: local file kept. {'; '.join(errors)}")
    return "skipped"


def refresh_if_enabled(argv: Optional[list] = None) -> None:
    """Daemon startup / post-close hook. Off unless SUTRANA_HOLIDAY_AUTOREFRESH is set."""
    if os.getenv("SUTRANA_HOLIDAY_AUTOREFRESH", "0").strip().lower() not in ("1", "true", "yes", "on"):
        return
    args = sys.argv if argv is None else argv
    if any(a in args for a in ("--test", "--dry-run", "--force-now")):
        return
    today = _now()
    for year in (today.year, today.year + 1) if today.month == 12 else (today.year,):
        refresh_from_nse(year)
