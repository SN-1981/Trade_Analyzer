"""P6 A5: once-per-key-per-day alert registry, stored under ``alert_registry`` in alert_state.json.

Key form is ``kind:detail``. A key is emitted on first sight, optionally once more at a
re-arm deadline, and again only if its magnitude worsens by more than ESCALATION_RATIO.
Fails soft: an unreadable state file means the alert is emitted.
"""
from __future__ import annotations

import json
import logging
import os
import re
from typing import Any, Dict, Optional

STATE_KEY = "alert_registry"
ESCALATION_RATIO = 1.20
DEFAULT_REARM_HHMM = "15:15"
_logger = logging.getLogger("sutrana.alert_registry")


def rearm_deadline() -> Optional[str]:
    """SUTRANA_ALERT_REARM_HHMM (default 15:15). Empty or ``off`` disables the re-arm."""
    raw = os.getenv("SUTRANA_ALERT_REARM_HHMM", DEFAULT_REARM_HHMM).strip().lower()
    if raw in ("", "off", "false", "none"):
        return None
    if re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", raw):
        return raw
    _logger.warning("SUTRANA_ALERT_REARM_HHMM=%r is not HH:MM; using %s", raw, DEFAULT_REARM_HHMM)
    return DEFAULT_REARM_HHMM


def for_day(stored: Any, day: str) -> Dict[str, Any]:
    """Return today's registry, discarding any earlier day's keys."""
    if isinstance(stored, dict) and stored.get("date") == day and isinstance(stored.get("keys"), dict):
        return {"date": day, "keys": dict(stored["keys"])}
    return {"date": day, "keys": {}}


def check(registry: Dict[str, Any], key: str, now_hhmm: str, rearm_hhmm: Optional[str] = None,
          magnitude: Optional[float] = None) -> Optional[str]:
    """Return ``first``, ``rearm``, ``escalate`` or None (suppress), updating ``registry``."""
    entry = registry["keys"].get(key)
    if not isinstance(entry, dict):
        registry["keys"][key] = {"at": now_hhmm, "rearmed": False, "magnitude": magnitude}
        return "first"
    previous = entry.get("magnitude")
    if magnitude is not None and previous and magnitude > previous * ESCALATION_RATIO:
        registry["keys"][key] = {**entry, "magnitude": magnitude}
        return "escalate"
    if rearm_hhmm and not entry.get("rearmed") and str(entry.get("at", "")) < rearm_hhmm <= now_hhmm:
        registry["keys"][key] = {**entry, "rearmed": True}
        return "rearm"
    return None


def claim(key: str, day: str, now_hhmm: str, magnitude: Optional[float] = None,
          state_path: Optional[str] = None) -> Optional[str]:
    """``check`` against the state file, preserving everything else stored in it."""
    from state_io import atomic_write_json

    path = state_path or os.getenv("SUTRANA_ALERT_STATE_PATH", "alert_state.json")
    state: Dict[str, Any] = {}
    try:
        with open(path, "r", encoding="utf-8") as fh:
            loaded = json.load(fh)
        if isinstance(loaded, dict):
            state = loaded
    except (OSError, ValueError):
        pass
    registry = for_day(state.get(STATE_KEY), day)
    verdict = check(registry, key, now_hhmm, magnitude=magnitude)
    if verdict:
        state[STATE_KEY] = registry
        try:
            atomic_write_json(path, state)
        except OSError as exc:
            _logger.debug("registry write skipped: %s", exc)
    return verdict
