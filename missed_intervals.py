"""P6 A7: make restart gaps explicit. No backfill happens here.

The reported gap is kept in ``state/missed_intervals_<date>.json`` because the startup
seeding later writes skipped tags into executed_milestones, which would hide the gap.
No runner import, so health_watchdog can use this safely.
"""
from __future__ import annotations

import json
import os
from typing import Iterable, List, Optional, Sequence, Tuple

GRACE_MINUTES = 2  # same window the startup seeding uses


def _path(date_str: str, state_dir: Optional[str]) -> str:
    base = (os.getenv("SUTRANA_MISSED_STATE_DIR") or state_dir
            or os.path.join(os.path.dirname(os.path.abspath(__file__)), "state"))
    return os.path.join(base, f"missed_intervals_{date_str}.json")


def compute_missed(schedule: Sequence[Tuple[str, str]], executed: Iterable[str],
                   now_minutes: int) -> List[str]:
    """Tags of ``schedule`` [(HH:MM, tag)] that elapsed and are not in ``executed``."""
    done = set(executed)
    missed = []
    for trigger_hm, tag in schedule:
        hours, minutes = trigger_hm.split(":")
        if tag not in done and int(hours) * 60 + int(minutes) < now_minutes - GRACE_MINUTES:
            missed.append(tag)
    return missed


def format_ranges(schedule: Sequence[Tuple[str, str]], tags: Iterable[str]) -> str:
    """``11:30-14:30`` for consecutive slots, comma-separated when there are several runs."""
    wanted = set(tags)
    runs: List[List[str]] = []
    open_run = False
    for trigger_hm, tag in schedule:
        if tag not in wanted:
            open_run = False
            continue
        if open_run:
            runs[-1][1] = trigger_hm
        else:
            runs.append([trigger_hm, trigger_hm])
        open_run = True
    return ", ".join(a if a == b else f"{a}-{b}" for a, b in runs)


def load(date_str: str, state_dir: Optional[str] = None) -> List[str]:
    try:
        with open(_path(date_str, state_dir), "r", encoding="utf-8") as fh:
            return [str(t) for t in json.load(fh).get("missed", [])]
    except (OSError, ValueError, AttributeError, TypeError):
        return []


def record(date_str: str, tags: Iterable[str], state_dir: Optional[str] = None) -> List[str]:
    """Persist ``tags`` and return only those not already reported today."""
    from state_io import atomic_write_json

    known = load(date_str, state_dir)
    fresh = [t for t in tags if t not in known]
    if fresh:
        atomic_write_json(_path(date_str, state_dir), {"missed": known + fresh})
    return fresh
