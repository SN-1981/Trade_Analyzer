"""P13: monthly scan of the NSE sectoral index family (advisory only, cold path only).

The scan reports which indices exist that sector_map.INDICES does not track, and which tracked ones have
left the family. It never edits INDICES: constituent file names are not uniform, so the operator verifies
each CSV once (see sector_map.py). A scan that cannot be trusted as complete changes nothing.
"""
from __future__ import annotations

import gzip
import json
import logging
import os
import sys
import urllib.request
from datetime import datetime
from html.parser import HTMLParser
from typing import Callable, Dict, Optional
from urllib.parse import urlsplit

import sector_map
from ist_clock import now_ist
from state_io import atomic_write_json

SOURCE_URL = "https://www.nseindia.in/static/products-services/indices-sectoral"
STATE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "state", "sector_family.json")

# sector_map slug -> last path segment of the index's link on the family page.
FAMILY_SLUGS: Dict[str, str] = {
    "auto": "nifty-auto",
    "it": "nifty-it",
    "privatebank": "nifty-private-bank",
    "psubank": "nifty-psu-bank",
    "bank": "nifty-bank",
    "pharma": "nifty-pharma",
    "healthcare": "nifty-healthcare-index",
    "metal": "nifty-metal",
    "fmcg": "nifty-fmcg",
    "realty": "nifty-realty",
    "media": "nifty-media",
    "oilgas": "nifty-oil-and-gas-index",
    "consumerdurables": "nifty-consumer-durables-index",
    "finance": "nifty-financial-services",
}
# Tracked by sector_map but never listed on the sectoral page, so its absence is not a delisting.
OUTSIDE_FAMILY = frozenset({"energy"})

MIN_LINKS = 25          # the page listed 34 in Jan 2027; fewer than this is treated as a partial page
MAX_SHRINK = 3          # losing more than this many at once is treated as a partial page
MAX_BYTES = 5_000_000
_logger = logging.getLogger("sutrana.sector_family")


def enabled() -> bool:
    return os.getenv("SUTRANA_SECTOR_FAMILY_AUTOREFRESH", "0").strip().lower() in ("1", "true", "yes", "on")


def network_allowed(argv: Optional[list] = None) -> bool:
    args = sys.argv if argv is None else argv
    return enabled() and not any(a in args for a in ("--test", "--dry-run", "--force-now"))


def refresh_days() -> int:
    try:
        return max(1, int(os.getenv("SUTRANA_SECTOR_FAMILY_REFRESH_DAYS", "") or 30))
    except ValueError:
        return 30


def _emit(log: Optional[Callable], message: str, level: str = "INFO") -> None:
    try:
        if log:
            log("SECTOR_FAMILY", message, level=level)
        else:
            _logger.log(logging.WARNING if level == "WARN" else logging.INFO, "[SECTOR_FAMILY] %s", message)
    except Exception:  # noqa: BLE001 - telemetry never breaks the scan
        _logger.warning("[SECTOR_FAMILY] %s", message)


class _Links(HTMLParser):
    """{slug: link text} for every <a> that points into sectoral-indices/."""

    def __init__(self) -> None:
        super().__init__()
        self.found: Dict[str, str] = {}
        self._slug: Optional[str] = None
        self._text: list = []

    def handle_starttag(self, tag, attrs):
        if tag != "a":
            return
        path = urlsplit(dict(attrs).get("href") or "").path.rstrip("/").lower()
        parts = path.split("/")
        self._slug = parts[-1] if len(parts) > 1 and parts[-2] == "sectoral-indices" else None
        self._text = []

    def handle_data(self, data):
        if self._slug:
            self._text.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self._slug:
            self.found[self._slug] = " ".join("".join(self._text).split()) or self._slug
            self._slug = None


def parse_family(page: str) -> Dict[str, str]:
    """{slug: name}. Raises ValueError when the page cannot be trusted as the complete list."""
    if "</html>" not in page.lower():
        raise ValueError("page is truncated (no closing </html>)")
    parser = _Links()
    parser.feed(page)
    parser.close()
    found = parser.found
    if len(found) < MIN_LINKS:
        raise ValueError(f"only {len(found)} sectoral links (need {MIN_LINKS})")
    return found


def _http_get(url: str, timeout: float) -> str:
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)", "Accept": "text/html,*/*"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        if getattr(resp, "status", 200) != 200:
            raise OSError(f"HTTP {resp.status}")
        raw = resp.read(MAX_BYTES)
    if raw[:2] == b"\x1f\x8b":  # some edges compress even when not asked to
        raw = gzip.decompress(raw)
    return raw.decode("utf-8", errors="replace")


def load_state() -> dict:
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(state: dict, log: Optional[Callable]) -> None:
    try:
        os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
        if atomic_write_json(STATE_FILE, state):
            return
    except Exception as exc:  # noqa: BLE001
        _logger.debug("sector family state write failed: %s", exc)
    _emit(log, "snapshot could not be written", "WARN")


def diff_tracked(family: Dict[str, str]):
    """(names in the family that are not tracked, tracked display names missing from the family)."""
    tracked = set(FAMILY_SLUGS.values())
    new = sorted(name for slug, name in family.items() if slug not in tracked)
    gone = sorted(label for slug, label, _file in sector_map.INDICES
                  if slug not in OUTSIDE_FAMILY and FAMILY_SLUGS.get(slug) not in family)
    return new, gone


def scan_family(log: Optional[Callable] = None, now: Optional[datetime] = None, timeout: float = 8.0) -> dict:
    """Fetch, compare and snapshot. {"ok": False} leaves the last snapshot as it was. Never raises."""
    try:
        now = now or now_ist()
        previous = load_state()
        old = set(previous.get("slugs") or [])
        try:
            family = parse_family(_http_get(SOURCE_URL, timeout))
            lost = old - set(family)
            if len(lost) > MAX_SHRINK:
                raise ValueError(f"{len(lost)} known indices missing at once; if NSE really removed them, "
                                 f"delete {os.path.basename(STATE_FILE)}")
        except Exception as exc:  # noqa: BLE001 - probe, report, never fabricate
            _emit(log, f"scan skipped, last snapshot kept: {type(exc).__name__}: {exc}")
            return {"ok": False, "error": str(exc)}
        new, gone = diff_tracked(family)
        changed = old != set(family)
        notes = []
        if old and changed:
            added = sorted(family[s] for s in set(family) - old)
            removed = sorted((previous.get("names") or {}).get(s, s) for s in lost)
            notes.append(f"since last scan: added {added or 'none'}, removed {removed or 'none'}")
        notes.append(f"not tracked ({len(new)}): {', '.join(new) or 'none'}")
        if gone:
            notes.append(f"tracked but no longer listed (delisted or renamed): {', '.join(gone)}")
        # WARN when the family changed (the first scan counts); otherwise one quiet line per scan.
        level = "WARN" if changed and (old or new or gone) else "INFO"
        head = "family changed" if changed else "family unchanged"
        _emit(log, f"{head}; {'; '.join(notes)}. INDICES is not edited automatically.", level)

        stamp = now.strftime("%Y-%m-%dT%H:%M:%S")
        state = dict(previous)
        if changed:
            state.update({"slugs": sorted(family), "names": dict(sorted(family.items())),
                          "_source": SOURCE_URL, "_updated": stamp})
        state.update({"_checked": stamp, "_attempted": stamp})
        _save(state, log)
        return {"ok": True, "changed": changed, "slugs": sorted(family), "new": new, "gone": gone}
    except Exception as exc:  # noqa: BLE001 - reference data must never stop the runner
        _emit(log, f"scan skipped: {type(exc).__name__}: {exc}")
        return {"ok": False, "error": str(exc)}


def is_due(now: datetime) -> bool:
    state = load_state()
    if str(state.get("_attempted", ""))[:10] == now.strftime("%Y-%m-%d"):
        return False  # at most one attempt a day, so a blocked host is not retried on every restart
    try:
        checked = datetime.strptime(str(state.get("_checked"))[:10], "%Y-%m-%d").date()
    except ValueError:
        return True
    age = (now.date() - checked).days
    return age >= refresh_days() or age < 0


def family_if_due(portfolio=None, now: Optional[datetime] = None, log: Optional[Callable] = None) -> bool:
    """Daemon startup / post-close hook. True when a scan succeeded. Never raises.

    `portfolio` is accepted for parity with sector_map.refresh_if_due; the snapshot is a state file.
    """
    if not network_allowed():
        return False
    try:
        now = now or now_ist()
        if not is_due(now):
            return False
        ok = bool(scan_family(log=log, now=now).get("ok"))
        if not ok:  # remember the attempt only; the last good snapshot fields stay as they are
            _save(dict(load_state(), _attempted=now.strftime("%Y-%m-%dT%H:%M:%S")), log)
        return ok
    except Exception as exc:  # noqa: BLE001
        _emit(log, f"refresh skipped: {type(exc).__name__}", "WARN")
        return False
