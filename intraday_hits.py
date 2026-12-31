"""Same-day direction hit-rate: did Nifty move the way the composite regime pointed by the next interval?

Display only. Nothing that calibrates or scores forecasts or decisions may import this module
(tests/test_session_learning.py enforces it).
"""
from __future__ import annotations

import json
import os
from datetime import datetime
from typing import Any, Dict, Optional

from state_io import atomic_write_json

SESSION_START, SESSION_END = "09:15", "15:30"
MIN_GAP_MIN, MAX_GAP_MIN = 5.0, 30.0   # outside this the two readings are not consecutive intervals


def direction_of(regime: Optional[str]) -> str:
    r = str(regime or "").upper()
    return "BULLISH" if "BULLISH" in r else ("BEARISH" if "BEARISH" in r else "NEUTRAL")


def state_path(state_dir: str, day: str) -> str:
    return os.path.join(state_dir, f"intraday_hits_{day}.json")


def _load(path: str) -> Dict[str, Any]:
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and isinstance(data.get("entries"), list):
            return data
    except (OSError, ValueError):
        pass
    return {"entries": [], "hits": 0, "graded": 0, "streak": 0}


def update(state_dir: str, now: datetime, interval_num: int, timestamp_str: str, regime: Optional[str],
           score: float, nifty_spot: float, data_is_stale: bool = False, write: bool = True) -> Dict[str, Any]:
    """Grade the previous entry against this spot, then record this interval.

    NEUTRAL calls and unchanged spot are not graded. Stale or out-of-session readings are neither graded nor
    recorded. Returns {"hits", "graded", "streak", "changed"}.
    """
    path = state_path(state_dir, now.strftime("%Y-%m-%d"))
    st = _load(path)
    changed = False
    live = (write and not data_is_stale and nifty_spot and float(nifty_spot) > 0
            and SESSION_START <= now.strftime("%H:%M") <= SESSION_END)
    if live:
        entries = st["entries"]
        prev = entries[-1] if entries else None
        gap = None
        if prev:
            gap = (now.replace(tzinfo=None) - datetime.fromisoformat(prev["recorded_at"])).total_seconds() / 60.0
        if gap is None or gap >= MIN_GAP_MIN:
            if prev and gap <= MAX_GAP_MIN and prev["direction"] != "NEUTRAL":
                delta = float(nifty_spot) - float(prev["nifty_spot"])
                if delta != 0:
                    hit = (delta > 0) == (prev["direction"] == "BULLISH")
                    st["graded"] += 1
                    st["hits"] += int(hit)
                    st["streak"] = st["streak"] + 1 if hit else 0
                    changed = True
            entries.append({"interval": interval_num, "time": timestamp_str, "direction": direction_of(regime),
                            "score": float(score or 0.0), "nifty_spot": float(nifty_spot),
                            "recorded_at": now.replace(tzinfo=None).isoformat(timespec="seconds")})
            atomic_write_json(path, st)
    return {"hits": st["hits"], "graded": st["graded"], "streak": st["streak"], "changed": changed}
