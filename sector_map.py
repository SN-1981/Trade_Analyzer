"""P9: index-constituent maps from the niftyindices.com static CSVs (reference data, cold path only).

Nothing is invented: a file that does not answer with a real constituent CSV is logged and left out. The map is
never refreshed inside the 15-minute window of market hours; callers are daemon startup and the post-close path.
Tables are created on first write, so with SUTRANA_SECTOR_BREADTH=0 the database is untouched.
"""
from __future__ import annotations

import csv
import io
import logging
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Tuple

from ist_clock import now_ist

_logger = logging.getLogger("sutrana.sector")

_BASE = "https://www.niftyindices.com/IndexConstituent/"
# (slug, display name, file). Order is the tie-break when two indices are equally narrow.
# File names are NOT uniform: private bank and consumer durables differ from the ind_nifty<slug>list pattern.
INDICES: Tuple[Tuple[str, str, str], ...] = (
    ("auto", "Auto", "ind_niftyautolist.csv"),
    ("it", "IT", "ind_niftyitlist.csv"),
    ("privatebank", "Private Bank", "ind_nifty_privatebanklist.csv"),
    ("psubank", "PSU Bank", "ind_niftypsubanklist.csv"),
    ("bank", "Bank", "ind_niftybanklist.csv"),
    ("pharma", "Pharma", "ind_niftypharmalist.csv"),
    ("healthcare", "Healthcare", "ind_niftyhealthcarelist.csv"),
    ("metal", "Metal", "ind_niftymetallist.csv"),
    ("fmcg", "FMCG", "ind_niftyfmcglist.csv"),
    ("realty", "Realty", "ind_niftyrealtylist.csv"),
    ("media", "Media", "ind_niftymedialist.csv"),
    ("oilgas", "Oil & Gas", "ind_niftyoilgaslist.csv"),
    ("energy", "Energy", "ind_niftyenergylist.csv"),
    ("consumerdurables", "Consumer Durables", "ind_niftyconsumerdurableslist.csv"),
    ("finance", "Financial Services", "ind_niftyfinancelist.csv"),
)
FETCH_BUDGET_SEC = 60.0


def enabled() -> bool:
    return os.getenv("SUTRANA_SECTOR_BREADTH", "1").strip().lower() not in ("0", "false", "no", "off")


def network_allowed() -> bool:
    return enabled() and not any(a in sys.argv for a in ("--test", "--dry-run", "--force-now"))


def refresh_days() -> int:
    try:
        return max(1, int(os.getenv("SUTRANA_SECTOR_MAP_REFRESH_DAYS", "") or 7))
    except ValueError:
        return 7


def normalize(symbol: Any) -> str:
    """NSE symbol exactly as Bhavcopy spells it (keeps '&' and '-')."""
    return str(symbol or "").replace("&amp;", "&").strip().upper()


def ensure_tables(conn) -> None:
    conn.execute("CREATE TABLE IF NOT EXISTS sector_map (ticker TEXT PRIMARY KEY, sector TEXT, industry TEXT, "
                 "source TEXT, updated_at TEXT)")
    conn.execute("CREATE TABLE IF NOT EXISTS sector_meta (key TEXT PRIMARY KEY, value TEXT)")
    # Deliberately NOT stock_daily_close: that table feeds decision scoring and must not gain rows from here.
    conn.execute("CREATE TABLE IF NOT EXISTS sector_daily_close (trading_date TEXT, ticker TEXT, close REAL, "
                 "prev_close REAL, captured_at TEXT, PRIMARY KEY (trading_date, ticker))")


def get_meta(portfolio, key: str) -> Optional[str]:
    try:
        with portfolio._get_connection() as c:
            row = c.execute("SELECT value FROM sector_meta WHERE key = ?", (key,)).fetchone()
        return row[0] if row else None
    except Exception:  # noqa: BLE001 - table absent until first write
        return None


def set_meta(portfolio, key: str, value: str) -> None:
    with portfolio._get_connection() as c:
        ensure_tables(c)
        c.execute("INSERT OR REPLACE INTO sector_meta (key, value) VALUES (?, ?)", (key, value))
        c.commit()


def load_map(portfolio) -> Dict[str, str]:
    """{ticker: sector}. Empty when never refreshed or unreadable."""
    try:
        with portfolio._get_connection() as c:
            return {r[0]: r[1] for r in c.execute("SELECT ticker, sector FROM sector_map")}
    except Exception:  # noqa: BLE001
        return {}


def parse_constituents(text: str) -> List[Tuple[str, str]]:
    """[(symbol, industry)] from a constituent CSV; [] for anything else (e.g. an HTML error page)."""
    reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")))
    fields = [str(f).strip() for f in (reader.fieldnames or [])]
    if "Symbol" not in fields:
        return []
    out = []
    for raw in reader:
        row = {str(k).strip(): v for k, v in raw.items() if k is not None}
        symbol = normalize(row.get("Symbol"))
        if symbol and not symbol.startswith("DUMMY"):  # NSE placeholder rows during demergers
            out.append((symbol, str(row.get("Industry") or "").strip()))
    return out


def _http_get(url: str, timeout: float) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", "Accept": "text/csv,*/*"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8-sig", errors="replace")


def fetch_all(timeout: float = 8.0, log: Optional[Callable] = None):
    """({slug: [(symbol, industry)]}, set of slugs that failed in a way worth retrying)."""
    got: Dict[str, List[Tuple[str, str]]] = {}
    transient: set = set()
    started, streak = time.time(), 0
    for slug, _name, filename in INDICES:
        if streak >= 3 or time.time() - started > FETCH_BUDGET_SEC:
            transient.add(slug)  # host looks down: do not stall startup on the rest
            continue
        try:
            rows = parse_constituents(_http_get(_BASE + filename, timeout))
            status = f"OK {len(rows)} rows" if rows else "not a constituent CSV"
            streak = 0
            if rows:
                got[slug] = rows
            else:
                transient.add(slug)  # a 200 block/error page must not drop a sector already held
        except urllib.error.HTTPError as exc:
            status, streak = f"HTTP {exc.code}", 0
            if exc.code != 404:
                transient.add(slug)
        except Exception as exc:  # noqa: BLE001 - URLError, timeout, reset
            status, streak = type(exc).__name__, streak + 1
            transient.add(slug)
        if log:
            log("SECTOR_MAP", f"{slug}: {status}", level="DEBUG" if status.startswith("OK") else "WARN")
    return got, transient


def build_map(got: Dict[str, List[Tuple[str, str]]]) -> Dict[str, Tuple[str, str, str]]:
    """{ticker: (sector, industry, slug)} - the narrowest index a ticker belongs to wins."""
    order = [i for i in INDICES if i[0] in got]
    order.sort(key=lambda i: len(got[i[0]]))  # stable: INDICES order breaks ties
    out: Dict[str, Tuple[str, str, str]] = {}
    for slug, name, _file in order:
        for symbol, industry in got[slug]:
            out.setdefault(symbol, (name, industry, slug))
    return out


def is_due(portfolio, now: datetime) -> bool:
    last = get_meta(portfolio, "map_refreshed_at")
    attempt = get_meta(portfolio, "map_attempted_on")
    if attempt == now.strftime("%Y-%m-%d"):
        return False  # at most one attempt a day
    try:
        return (now.date() - datetime.strptime(str(last)[:10], "%Y-%m-%d").date()).days >= refresh_days()
    except (TypeError, ValueError):
        return True


def refresh_if_due(portfolio, log: Optional[Callable] = None, now: Optional[datetime] = None) -> bool:
    """Refresh the map when due. Keeps the existing rows on any incomplete fetch. Never raises."""
    if not network_allowed():
        return False
    try:
        now = now or now_ist()
        if not is_due(portfolio, now):
            return False
        set_meta(portfolio, "map_attempted_on", now.strftime("%Y-%m-%d"))
        got, transient = fetch_all(log=log)
        previous = set(filter(None, (get_meta(portfolio, "map_slugs") or "").split(",")))
        lost = transient & previous
        if not got or (previous and lost):
            if log:
                log("SECTOR_MAP", f"refresh incomplete ({len(got)}/{len(INDICES)} slugs, lost: "
                    f"{','.join(sorted(lost)) or 'all'}); keeping the existing map", level="WARN")
            return False
        mapping = build_map(got)
        stamp = now.strftime("%Y-%m-%d %H:%M:%S")
        with portfolio._get_connection() as c:
            ensure_tables(c)
            c.execute("DELETE FROM sector_map")
            c.executemany("INSERT INTO sector_map (ticker, sector, industry, source, updated_at) VALUES (?,?,?,?,?)",
                          [(t, s, ind, slug, stamp) for t, (s, ind, slug) in mapping.items()])
            c.commit()
        set_meta(portfolio, "map_slugs", ",".join(sorted(got)))
        if not transient:  # a partial map is retried tomorrow, not next week
            set_meta(portfolio, "map_refreshed_at", stamp)
        if log:
            log("SECTOR_MAP", f"refreshed {len(got)}/{len(INDICES)} slugs, {len(mapping)} tickers, "
                f"{len({v[0] for v in mapping.values()})} sectors")
        return True
    except Exception as exc:  # noqa: BLE001 - reference data must never stop the runner
        _logger.debug("sector map refresh skipped: %s", exc)
        if log:
            log("SECTOR_MAP", f"refresh skipped: {type(exc).__name__}", level="WARN")
        return False
