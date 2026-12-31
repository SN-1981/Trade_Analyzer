"""SA-19: hermetic tests for health_watchdog (evaluate_health / tick semantics).
No network, no real DB: temp paths + monkeypatched evaluate_health."""
import json, time
import os
from datetime import datetime, timedelta, timezone
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import health_watchdog as hw  # noqa: E402


def _ready():
    return {"ready": True, "checks": {"db": True, "bridge": True}, "circuits": {}}


def _unready():
    return {"ready": False, "checks": {"db": False, "bridge": False}, "circuits": {"kite": "open"}}


def test_evaluate_health_ready_with_real_tmp(tmp_path):
    db = tmp_path / "t.db"
    db.write_bytes(b"")  # sqlite can open an empty file lazily; SELECT 1 works
    bridge = tmp_path / "mcp_live_feed.json"
    interval = tmp_path / "current_interval.json"
    # Include freshness timestamps so bridge/file are NOT stale:
    # feed_fresh checks bridge timestamp age <= 900s; interval_fresh checks interval age <= 1800s
    # Bridge also requires nifty_50 and bank_nifty fields
    import time, json
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc)
    with open(bridge, "w", encoding="utf-8") as bf:
        json.dump({
            "nifty_50": 25000.0,
            "bank_nifty": 55000.0,
            "timestamp": now.isoformat(),
        }, bf)
    with open(interval, "w", encoding="utf-8") as ifl:
        json.dump({
            "updated_at": now.isoformat(),
        }, ifl)
    h = hw.evaluate_health(db_path=str(db), bridge_path=str(bridge), interval_path=str(interval))
    assert h["ready"] is True and h["checks"]["db"] is True and h["checks"]["bridge"] is True and h["checks"]["feed_fresh"] is True and h["checks"]["interval_fresh"] is True


def test_evaluate_health_stale_bridge_tmp(tmp_path):
    """Stale bridge file ({} without timestamps) correctly fails feed/interval freshness."""
    db = tmp_path / "t.db"
    db.write_bytes(b"")
    bridge = tmp_path / "mcp_live_feed.json"
    bridge.write_text("{}", encoding="utf-8")
    in_session = datetime(2026, 12, 14, 11, 0, tzinfo=timezone(timedelta(hours=5, minutes=30)))  # Monday, intraday
    # Hermetic: pass an explicit missing interval file. Without this the check falls
    # back to the repo-live current_interval.json, which a running daemon keeps fresh.
    h = hw.evaluate_health(db_path=str(db), bridge_path=str(bridge), interval_path=str(tmp_path / "missing_interval.json"), now=in_session)
    assert h["ready"] is False
    assert h["checks"]["db"] is True
    assert h["checks"]["bridge"] is False
    assert h["checks"]["feed_fresh"] is False
    assert h["checks"]["interval_fresh"] is False


def test_evaluate_health_unready_missing_bridge(tmp_path):
    h = hw.evaluate_health(db_path=str(tmp_path / "nope.db"), bridge_path=str(tmp_path / "nope.json"))
    assert h["ready"] is False


def test_tick_recovers_and_resets(tmp_path):
    wd = hw.HealthWatchdog(interval_seconds=30, fail_threshold=3)
    with patch.object(hw, "evaluate_health", side_effect=[_unready(), _unready(), _ready()]):
        wd.tick(); wd.tick()
        assert wd._failures == 2
        wd.tick()
        assert wd._failures == 0


def test_tick_alerts_once_per_episode_when_restart_disabled(monkeypatch):
    monkeypatch.delenv("ENABLE_AUTO_RESTART", raising=False)
    wd = hw.HealthWatchdog(interval_seconds=30, fail_threshold=2)
    with patch.object(hw, "evaluate_health", return_value=_unready()), \
         patch.object(wd, "_act") as act:
        for _ in range(5):
            wd.tick()
        assert act.call_count == 1  # SA-19: one ERROR alert per sustained episode


def test_tick_realerts_after_recovery(monkeypatch):
    monkeypatch.delenv("ENABLE_AUTO_RESTART", raising=False)
    wd = hw.HealthWatchdog(interval_seconds=30, fail_threshold=2)
    seq = [_unready(), _unready(), _ready(), _unready(), _unready()]
    with patch.object(hw, "evaluate_health", side_effect=seq), \
         patch.object(wd, "_act") as act:
        for _ in range(5):
            wd.tick()
        assert act.call_count == 2


def test_act_never_execv_when_disabled(monkeypatch):
    monkeypatch.delenv("ENABLE_AUTO_RESTART", raising=False)
    wd = hw.HealthWatchdog(interval_seconds=30, fail_threshold=1)
    with patch.object(hw.subprocess, "Popen") as ex, \
         patch.object(hw.os, "_exit") as ex_exit:
        wd._act(_unready())
        ex.assert_not_called()
        ex_exit.assert_not_called()


def test_act_execv_once_then_cooldown_when_enabled(monkeypatch):
    monkeypatch.setenv("ENABLE_AUTO_RESTART", "true")
    wd = hw.HealthWatchdog(interval_seconds=30, fail_threshold=1, restart_cooldown_seconds=1800)
    with patch.object(hw.subprocess, "Popen") as ex, \
         patch.object(hw.os, "_exit") as ex_exit:
        wd._act(_unready())
        assert ex.call_count == 1
        assert ex_exit.call_count == 1
        wd._act(_unready())  # inside cooldown: suppressed
        assert ex.call_count == 1
        assert ex_exit.call_count == 1


def test_env_true_variants():
    assert hw._env_true("PATH") is False  # unset-ish name, present but not truthy value
    os.environ["HW_TEST_FLAG"] = "true"
    try:
        assert hw._env_true("HW_TEST_FLAG") is True
    finally:
        del os.environ["HW_TEST_FLAG"]
