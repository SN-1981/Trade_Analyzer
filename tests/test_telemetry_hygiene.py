"""P6 telemetry hygiene: A4 duplicates, A5 alert dedup, A6 backfill notice, A7 restart gap."""
import inspect
import logging
from datetime import timedelta
from unittest.mock import MagicMock, patch

import pytest

import alert_registry
import missed_intervals
import mobile_desktop_runner as mdr
import trading_automation_engine as tae
from mdr_phases import phase_distribute, phase_oi_and_snapshot

DAY = "2026-12-29"
LEG = {"name": "NIFTY 25,550 CE", "strike_price": 25550.0, "expiry_date": DAY, "delta": 0.1}


def _lines(caplog, marker):
    return [r.getMessage() for r in caplog.records if marker in r.getMessage()]


@pytest.fixture(autouse=True)
def _capture(caplog, monkeypatch):
    monkeypatch.delenv("SUTRANA_ALERT_REARM_HHMM", raising=False)
    monkeypatch.delenv("SUTRANA_WP_A_SLO_ROWS", raising=False)
    caplog.set_level(logging.DEBUG)


# --- A4 --------------------------------------------------------------------------------------
def test_one_interval_complete_line_per_interval(caplog):
    with patch.object(mdr, "_run_phase_ingest") as ingest, \
         patch.object(mdr, "_run_phase_mark_stocks", return_value=([], [])), \
         patch.object(mdr, "_run_phase_mark_options", return_value=[]), \
         patch.object(mdr, "_run_phase_derivatives_and_feedback", return_value={}), \
         patch.object(mdr, "_run_phase_execute_and_render"):
        ingest.return_value = dict.fromkeys(
            ["heavyweights", "swing_assets", "mcp_data", "is_trading_day", "nifty_spot",
             "banknifty_spot", "data_source_label", "mcp_timestamp", "data_is_stale"])
        for num, tag in ((11, "11:30 AM"), (12, "11:45 AM")):
            mdr.run_interval(num, tag)
    done = _lines(caplog, "[INTERVAL_COMPLETE]")
    assert len(done) == 2 and "#11 (11:30 AM)" in done[0] and "#12 (11:45 AM)" in done[1]
    assert "INTERVAL OK" not in inspect.getsource(mdr.run_scheduler_loop)


@pytest.mark.parametrize("platform", ["win32", "linux"])
def test_one_push_alert_line_per_dispatched_alert(caplog, monkeypatch, platform):
    monkeypatch.delenv("ANDROID_ROOT", raising=False)
    with patch.object(tae.sys, "platform", platform), \
         patch.object(tae, "_send_external_push", return_value=None):
        tae.dispatch_native_alert("ACTION: exit X")
        tae.dispatch_native_alert("[WARN] Expiry", title="SUTRANA EVENT")
    lines = _lines(caplog, "PUSH_ALERT")
    assert lines == ["[PUSH_ALERT] ACTION: exit X", "[PUSH_ALERT] SUTRANA EVENT: [WARN] Expiry"]


def test_distribute_does_not_log_a_second_push_line():
    assert '"PUSH_ALERT"' not in inspect.getsource(phase_distribute)


# --- A5 --------------------------------------------------------------------------------------
def _events(state, clock, legs=(LEG,)):
    return mdr.evaluate_event_alerts(
        nifty_spot=25000.0, banknifty_spot=60000.0, options_legs=list(legs),
        data_source_label="LIVE_MCP", today_iso=DAY, state_path=str(state), now_hhmm=clock)


def test_expiry_once_even_when_leg_drops_out_then_one_rearm(tmp_path):
    state = tmp_path / "s.json"
    assert len(_events(state, "09:30")) == 1
    assert _events(state, "09:45", legs=()) == []   # leg missing for one interval
    assert _events(state, "10:00") == []            # the old transition dedup re-alerted here
    rearm = _events(state, "15:15")
    assert len(rearm) == 1 and "still open at deadline" in rearm[0]["title"]
    assert _events(state, "15:30") == []


def test_rearm_can_be_disabled(tmp_path, monkeypatch):
    monkeypatch.setenv("SUTRANA_ALERT_REARM_HHMM", "off")
    state = tmp_path / "s.json"
    assert len(_events(state, "09:30")) == 1
    assert _events(state, "15:15") == []


def test_outage_recurrence_still_alerts(tmp_path):
    def run(label):
        return mdr.evaluate_event_alerts(nifty_spot=25000.0, banknifty_spot=60000.0, data_source_label=label,
                                         today_iso=DAY, state_path=str(tmp_path / "s.json"))
    assert len(run("STALE")) == 1
    assert run("LIVE_MCP") == []
    assert len(run("STALE")) == 1


def test_three_intervals_give_one_event_line_and_one_push(caplog, monkeypatch):
    monkeypatch.setattr(phase_distribute.sys, "argv", ["x", "--no-email"])
    pushes = []
    with patch.object(mdr, "dispatch_native_alert", side_effect=lambda *a, **k: pushes.append(k.get("title"))):
        for _ in range(3):
            phase_distribute._run_phase_distribute(
                "09:30 AM", 3, 25000.0, 60000.0, [LEG], [], [], "LIVE_MCP", DAY, "PENDING: none",
                "", "", "", "", None, None, None, None, None, None)
    assert len(_lines(caplog, "[EVENT_ALERT]")) == 1
    assert pushes == ["SUTRANA EVENT"]


def test_squeeze_re_emits_only_above_twenty_percent(tmp_path):
    state = str(tmp_path / "s.json")

    def claim(size, day=DAY):
        return alert_registry.claim("oi_squeeze:NIFTY CE", day, "10:00", magnitude=size, state_path=state)

    assert claim(100000) == "first"
    assert claim(120000) is None          # exactly +20% is not an escalation
    assert claim(121000) == "escalate"
    assert claim(130000) is None          # measured from the last emission
    assert claim(50000, "2026-12-30") == "first"


def test_squeeze_wiring_and_state_survives_event_evaluation(caplog, tmp_path):
    analysis = {"call_unwinding": True, "tot_ce_change_oi": -100000.0}
    chain = [{"strike": 25000, "option_type": "CE", "oi": 10}]

    def interval():
        phase_oi_and_snapshot._run_phase_oi_and_snapshot(
            chain, analysis, {}, 60000.0, 25000.0, None, MagicMock(), DAY, 3, "09:30 AM",
            0.0, 0.0, 0.0, 0.0, 0.0, 0.0)

    with patch.object(mdr, "portfolio"):
        interval()
        mdr.evaluate_event_alerts(nifty_spot=25000.0, banknifty_spot=60000.0, today_iso=DAY)
        interval()
    assert len(_lines(caplog, "[OI_SQUEEZE_ALERT]")) == 1


# --- A6 --------------------------------------------------------------------------------------
def test_wp_a_info_once_then_debug(caplog, monkeypatch):
    caplog.set_level(logging.DEBUG, logger="sutrana.runner")
    monkeypatch.setattr(mdr, "_wp_a_status_logged", False)
    mdr._log_wp_a_status(256)
    mdr._log_wp_a_status(256)
    records = [r for r in caplog.records if "WP_A_BACKFILL" in r.getMessage()]
    assert [r.levelno for r in records] == [logging.INFO, logging.DEBUG]
    assert "backfilled to endpoint cap: 256 rows (cap ~246)" in records[0].getMessage()
    assert "<750" not in records[0].getMessage()


def test_wp_a_slo_default_and_override(monkeypatch):
    assert mdr._wp_a_slo_rows() == 250
    monkeypatch.setenv("SUTRANA_WP_A_SLO_ROWS", "200")
    assert mdr._wp_a_slo_rows() == 200
    monkeypatch.setenv("SUTRANA_WP_A_SLO_ROWS", "junk")
    assert mdr._wp_a_slo_rows() == 250


# --- A7 --------------------------------------------------------------------------------------
def _schedule():
    return [(hm, tag) for hm, _i, tag in mdr.MASTER_TIMETABLE
            if mdr.is_runnable_milestone(tag) and tag not in mdr.CRITICAL_TAGS]


def test_missed_computation_and_ranges():
    schedule = _schedule()
    ran = [tag for hm, tag in schedule if hm < "11:30"]
    missed = missed_intervals.compute_missed(schedule, ran, 14 * 60 + 46)
    assert len(missed) == 13
    assert missed_intervals.format_ranges(schedule, missed) == "11:30-14:30"
    assert missed_intervals.format_ranges(schedule, [missed[0], missed[2]]) == "11:30, 12:00"


class _Stop(BaseException):
    pass


def test_restart_logs_one_gap_line_and_stays_quiet_on_second_restart(tmp_path, monkeypatch):
    monkeypatch.setattr(mdr, "STATE_DIR", str(tmp_path))
    now = mdr.get_ist_now().replace(year=2026, month=12, day=29, hour=14, minute=46, second=0)
    mdr.save_executed_milestones(DAY, {tag for hm, tag in _schedule() if hm < "11:30"})
    logs = []
    with patch.object(mdr, "get_ist_now", return_value=now), \
         patch.object(mdr, "evaluate_market_calendar", return_value=(True, "Regular Trading Session")), \
         patch.object(mdr, "is_trading_day", return_value=True), \
         patch.object(mdr, "_run_interval_with_outbox"), \
         patch.object(mdr, "get_next_scheduled_event",
                      return_value=(now + timedelta(hours=1), "next", timedelta(hours=1))), \
         patch.object(mdr, "log_telemetry", side_effect=lambda *a, **k: logs.append(a)), \
         patch.object(mdr, "read_mcp_bridge_data", return_value={"nifty_50": 1}), \
         patch.object(mdr, "refresh_mcp_bridge", return_value=True), \
         patch.object(mdr.mcp_connector, "refresh_connections", create=True), \
         patch.object(mdr.time, "sleep", side_effect=_Stop):
        for _restart in range(2):
            with pytest.raises(_Stop):
                mdr.run_scheduler_loop()
    gap = [a[1] for a in logs if a[0] == "MISSED_INTERVALS"]
    assert gap == ["n=13 (11:30-14:30) - not backfilled"]
    assert len(missed_intervals.load(DAY)) == 13

    import health_watchdog
    assert health_watchdog.evaluate_health(now=now.replace(tzinfo=health_watchdog._IST))["missed_intervals"] == 13
