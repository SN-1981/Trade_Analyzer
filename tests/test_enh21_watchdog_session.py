"""ENH-21: session-aware health watchdog.

Hermetic: temp dirs only; nothing touches live logs/, reports/, portfolio.db or current_interval.json.
"""
import gzip
import json
import os
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

IST = timezone(timedelta(hours=5, minutes=30))
import health_watchdog as hw  # noqa: E402


# ----------------------------------------------------------------- ENH-21 watchdog
def _bridge_files(tmp_path, stale):
    db = tmp_path / "t.db"
    db.write_bytes(b"")
    bridge = tmp_path / "mcp_live_feed.json"
    interval = tmp_path / "current_interval.json"
    ts = datetime.now(timezone.utc) - (timedelta(hours=5) if stale else timedelta(seconds=5))
    bridge.write_text(json.dumps({"nifty_50": 1.0, "bank_nifty": 2.0, "timestamp": ts.isoformat()}))
    interval.write_text(json.dumps({"updated_at": ts.isoformat()}))
    t = ts.timestamp()
    os.utime(interval, (t, t))   # the watchdog measures interval age from file mtime, not from the JSON body
    return dict(db_path=str(db), bridge_path=str(bridge), interval_path=str(interval))


def test_stale_data_is_unready_in_session_but_not_after_close_or_on_weekend_or_holiday(tmp_path):
    kw = _bridge_files(tmp_path, stale=True)
    mon_11 = datetime(2026, 12, 14, 11, 0, tzinfo=IST)
    assert hw.evaluate_health(now=mon_11, **kw)["ready"] is False
    for label, when in (("post-close", datetime(2026, 12, 14, 18, 0, tzinfo=IST)),
                        ("pre-open", datetime(2026, 12, 14, 8, 0, tzinfo=IST)),
                        ("saturday", datetime(2026, 12, 19, 11, 0, tzinfo=IST)),
                        ("holiday", datetime(2026, 12, 25, 11, 0, tzinfo=IST))):
        h = hw.evaluate_health(now=when, **kw)
        assert h["ready"] is True and h["session_active"] is False, label


def test_overnight_window_enforces_interval_only(tmp_path):
    kw = _bridge_files(tmp_path, stale=True)
    h = hw.evaluate_health(now=datetime(2026, 12, 14, 21, 0, tzinfo=IST), **kw)
    assert h["checks"]["feed_fresh"] is True and h["checks"]["interval_fresh"] is False and h["ready"] is False


def test_db_and_bridge_are_still_required_outside_session(tmp_path):
    h = hw.evaluate_health(db_path=str(tmp_path / "x.db"), bridge_path=str(tmp_path / "none.json"),
                           interval_path=str(tmp_path / "none2.json"), now=datetime(2026, 12, 19, 11, 0, tzinfo=IST))
    assert h["ready"] is False and h["checks"]["bridge"] is False


def test_fresh_data_is_ready_in_session(tmp_path):
    kw = _bridge_files(tmp_path, stale=False)
    assert hw.evaluate_health(now=datetime(2026, 12, 14, 11, 0, tzinfo=IST), **kw)["ready"] is True
