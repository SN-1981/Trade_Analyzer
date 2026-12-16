"""2026-12-16: bounded critical catch-up + log-handler leak + watchdog alert-once.

Incident: daemon started 22:19 on 15-Dec fired the missed 20:45 overnight
run 97 minutes late (V-62 catch-up had no lateness bound, and the 04:30 PM
gate never persisted its skip so the main latch fired it anyway).
Also: structured_logging added a FileHandler on EVERY log call
(37,948 lines / 2,993 unique), and health_watchdog called the missing
StructuredLogger.debug().
"""
import inspect
import logging
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

IST = timezone(timedelta(hours=5, minutes=30))


def test_catchup_validity_boundaries():
    import mobile_desktop_runner as mdr
    v = mdr._critical_catchup_still_valid
    assert mdr.CRITICAL_CATCHUP_GRACE_MINUTES == 60
    assert v("20:45", 1245) is True          # on time
    assert v("20:45", 1245 + 30) is True     # 30m late
    assert v("20:45", 1245 + 60) is True     # exactly at grace edge
    assert v("20:45", 1245 + 61) is False    # 61m late -> too late
    assert v("20:45", 1245 + 97) is False    # the 15-Dec 22:22 case
    assert v("20:45", 1240) is True          # future trigger: trivially valid
    assert v("16:30", 990 + 45) is True
    assert v("16:30", 990 + 61) is False
    assert v("junk", 100) is True            # fail-soft: never drop on bad clock
    assert v(None, 100) is True
    assert v("20:45", "junk") is True


def test_critical_trigger_elapsed():
    import mobile_desktop_runner as mdr
    at = lambda h, m: datetime(2026, 12, 15, h, m, tzinfo=IST)  # noqa: E731
    e = mdr._critical_trigger_elapsed
    assert e("20:45", at(20, 44)) is False
    assert e("20:45", at(20, 45)) is False   # not > trigger yet at the minute
    assert e("20:45", at(20, 46)) is True
    assert e("20:45", at(22, 19)) is True
    assert e("junk", at(22, 19)) is False    # fail-soft: never skip on bad input
    assert e("20:45", object()) is False


def test_scheduler_source_bounds_catchup_and_persists_skip():
    import mobile_desktop_runner as mdr
    src = inspect.getsource(mdr.run_scheduler_loop)
    assert "_critical_catchup_still_valid" in src
    # skip persisted at startup AND resume path -> latch cannot re-fire
    assert src.count("save_executed_milestones(today_str, executed_today)") >= 4
    assert "CATCHUP SKIPPED" in src
    assert "16 * 60 + 31" not in src         # old ineffective gate gone


def test_fmt_timedelta_accepts_float_seconds():
    """16-Dec 11:28 crash: V-68's APPROACHING branch passed float seconds to
    format_timedelta (timedelta API) -> AttributeError killed the daemon.
    The formatter must accept timedelta AND float seconds, never raise."""
    import mobile_desktop_runner as mdr
    from datetime import timedelta
    f = mdr.format_timedelta
    assert f(timedelta(seconds=90)) == "1m 30s"
    assert f(90.0) == "1m 30s"              # the crashing input shape
    assert f(90) == "1m 30s"
    assert f(timedelta(days=1, hours=2, minutes=3, seconds=4)) == "1d 2h 3m 04s"
    assert f(0) == "0m 00s"
    assert f("junk") == "N/A"               # fail-soft: label never kills loop
    assert f(None) == "N/A"


def test_scheduler_heartbeat_paths_pass_timedelta():
    """Source pin complementing the behavioural test above: both recomputed
    countdowns must be timedelta-typed at the format_timedelta call sites
    (sleep helper converts via .total_seconds())."""
    import mobile_desktop_runner as mdr
    src = inspect.getsource(mdr.run_scheduler_loop)
    assert "_remaining_after = (next_dt - _now_after_prewarm) if next_dt else" in src
    assert "_remaining_now = max(timedelta(0), (next_dt - get_ist_now()))" in src
    assert "_remaining_after.total_seconds()" in src
    assert "_remaining_now.total_seconds()" in src


def test_stale_helper_still_excludes_critical():
    import mobile_desktop_runner as mdr
    skipped = mdr._stale_noncritical_slices_to_skip(datetime(2026, 12, 15, 22, 19, tzinfo=IST), set())
    assert "08:45 PM" not in skipped and "04:30 PM" not in skipped


def test_structured_logger_file_handler_added_once():
    import structured_logging as sl
    lg = sl.StructuredLogger("sutrana.test.handleronce")
    lg._file_handler_added = False
    lg._setup_file_handler()
    n1 = len([h for h in lg.logger.handlers if isinstance(h, logging.FileHandler)])
    lg._setup_file_handler()
    n2 = len([h for h in lg.logger.handlers if isinstance(h, logging.FileHandler)])
    assert lg._file_handler_added is True
    assert n1 == 1 and n2 == 1
    for h in list(lg.logger.handlers):
        try:
            h.close()
        except Exception:
            pass
    lg.logger.handlers.clear()


def test_structured_logger_has_debug():
    import structured_logging as sl
    assert hasattr(sl._logger, "debug")
    assert callable(sl._logger.debug)


def test_watchdog_logger_has_debug():
    import health_watchdog as hw
    assert callable(getattr(hw.logger, "debug", None))


def _unready():
    return {"ready": False, "checks": {"db": False, "bridge": False}, "circuits": {"kite": "open"}}


def test_watchdog_alert_once_enabled_mode(monkeypatch):
    """SA-19 extended: enabled mode previously re-entered _act() every tick
    (DISABLED->execv->suppressed triplet in the 15-Dec log). Now one
    execv attempt per episode; later ticks stay suppressed. Uses the real
    _act (which stamps _last_restart) with execv mocked out."""
    import health_watchdog as hw
    monkeypatch.setenv("ENABLE_AUTO_RESTART", "true")
    wd = hw.HealthWatchdog(interval_seconds=30, fail_threshold=2, restart_cooldown_seconds=1800)
    with patch.object(hw, "evaluate_health", return_value=_unready()), \
         patch.object(hw.os, "execv") as ex:
        for _ in range(6):
            wd.tick()
        assert ex.call_count == 1


def test_watchdog_alert_once_disabled_mode(monkeypatch):
    import health_watchdog as hw
    monkeypatch.delenv("ENABLE_AUTO_RESTART", raising=False)
    wd = hw.HealthWatchdog(interval_seconds=30, fail_threshold=2)
    with patch.object(hw, "evaluate_health", return_value=_unready()), \
         patch.object(wd, "_act") as act:
        for _ in range(6):
            wd.tick()
        assert act.call_count == 1


def test_watchdog_realerts_after_cooldown(monkeypatch):
    import health_watchdog as hw
    monkeypatch.setenv("ENABLE_AUTO_RESTART", "true")
    wd = hw.HealthWatchdog(interval_seconds=30, fail_threshold=1, restart_cooldown_seconds=60)
    _clock = {"now": 1000.0}
    with patch.object(hw, "evaluate_health", return_value=_unready()), \
         patch.object(hw.os, "execv") as ex, \
         patch.object(hw.time, "time", side_effect=lambda: _clock["now"]):
        wd.tick()   # first alert -> execv attempted, _last_restart=1000
        assert ex.call_count == 1
        wd.tick()   # same timestamp: inside cooldown -> suppressed
        assert ex.call_count == 1
        _clock["now"] = 2000.0
        wd.tick()   # cooldown expired -> fresh alert allowed
        assert ex.call_count == 2
