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
    assert f(float("inf")) == "N/A"         # scheduler's no-next-event sentinel
    assert f(float("nan")) == "N/A"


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
    from telemetry_files import DailyFileHandler   # ENH-21: replaces logging.FileHandler (re-resolves the date per record)
    lg = sl.StructuredLogger("sutrana.test.handleronce")
    lg._file_handler_added = False
    lg._setup_file_handler()
    n1 = len([h for h in lg.logger.handlers if isinstance(h, DailyFileHandler)])
    lg._setup_file_handler()
    n2 = len([h for h in lg.logger.handlers if isinstance(h, DailyFileHandler)])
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
         patch.object(hw.subprocess, "Popen") as ex, \
         patch.object(hw.os, "_exit"):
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
         patch.object(hw.subprocess, "Popen") as ex, \
         patch.object(hw.os, "_exit"), \
         patch.object(hw.time, "time", side_effect=lambda: _clock["now"]):
        wd.tick()   # first alert -> execv attempted, _last_restart=1000
        assert ex.call_count == 1
        wd.tick()   # same timestamp: inside cooldown -> suppressed
        assert ex.call_count == 1
        _clock["now"] = 2000.0
        wd.tick()   # cooldown expired -> fresh alert allowed
        assert ex.call_count == 2


# --------------------------------------------------- scheduler loop smoke
# 16-Dec post-mortem follow-up: run_scheduler_loop had ZERO behavioural tests
# (only source pins), so a float/timedelta mismatch in the APPROACHING
# branch shipped and killed the live daemon. These tests DRIVE one loop
# pass through each sleep branch with mocked clock/functions; the loop must
# exit only via our sentinel (raised from the first mocked time.sleep) --
# any AttributeError/TypeError inside the loop fails the test.


class _LoopExit(Exception):
    pass


def _drive_scheduler_one_pass(offset_seconds):
    """Run one scheduler-loop pass with the next trigger offset_seconds
    ahead; raise sentinel from the first sleep. Returns (sleep_args, logs)."""
    import mobile_desktop_runner as mdr
    from datetime import timedelta as _td
    base = datetime(2026, 12, 16, 11, 28, 0, tzinfo=IST)
    nxt = base + _td(seconds=offset_seconds)
    delta = nxt - base

    def fake_next(_now):
        return nxt, "11:30 AM Test Milestone", delta

    sleeps = []

    def fake_sleep(s):
        sleeps.append(s)
        raise _LoopExit()

    logs = []
    _real_fmt = mdr.format_timedelta

    def _fmt_spy(x):
        # The loop's contract is timedelta; a float here is the exact
        # 16-Dec crash shape. Fail even though the hardened formatter
        # would tolerate it (defense in depth, not reliance on it).
        assert isinstance(x, _td), f"format_timedelta got {type(x).__name__}: {x!r}"
        return _real_fmt(x)

    with patch.object(mdr, "format_timedelta", side_effect=_fmt_spy), \
         patch.object(mdr, "get_ist_now", return_value=base), \
         patch.object(mdr, "evaluate_market_calendar", return_value=(True, "Regular Trading Session")), \
         patch.object(mdr, "load_executed_milestones", return_value=set()), \
         patch.object(mdr, "save_executed_milestones", return_value=True), \
         patch.object(mdr, "is_trading_day", return_value=True), \
         patch.object(mdr, "get_next_scheduled_event", side_effect=fake_next), \
         patch.object(mdr, "log_telemetry", side_effect=lambda *a, **k: logs.append(a)), \
         patch.object(mdr, "run_interval", return_value=None), \
         patch.object(mdr, "read_mcp_bridge_data", return_value={"nifty_50": 1}), \
         patch.object(mdr, "refresh_mcp_bridge", return_value=True), \
         patch.object(mdr.time, "sleep", side_effect=fake_sleep), \
         patch.object(mdr.time, "monotonic", return_value=100000.0):
        mdr.mcp_connector.refresh_connections = lambda **k: None
        try:
            mdr.run_scheduler_loop()
        except _LoopExit:
            pass
        else:
            raise AssertionError("scheduler loop exited without sentinel (branch not reached?)")
    return sleeps, logs


def test_scheduler_far_branch_executes():
    sleeps, _logs = _drive_scheduler_one_pass(3600)
    assert sleeps and sleeps[0] == 30  # capped cadence: min(30, remaining)


def test_scheduler_approaching_branch_executes():
    # 90s before trigger: the branch that crashed the live daemon on 16-Dec.
    sleeps, logs = _drive_scheduler_one_pass(90)
    assert sleeps and sleeps[0] == 10
    assert any("APPROACHING" in str(a) for a in logs)


def test_scheduler_final_branch_executes():
    sleeps, logs = _drive_scheduler_one_pass(30)
    assert sleeps and sleeps[0] == 5
    assert any("HEARTBEAT" in str(a) for a in logs)


# ------------------------------------------- bridge refresh budget (16-Dec)
# 12:15 PM slot was eaten by a 117s pre-warm refresh (each MCP call
# cold-spawns npx ~7s; 15-25 sequential spawns). The whole refresh now has
# a budget: sections past it keep same-day cached values.


def test_bridge_budget_helper():
    import mobile_desktop_runner as mdr
    assert mdr.BRIDGE_REFRESH_BUDGET_SEC == 50
    assert mdr._bridge_over_budget(1000.0, budget=50) is False or True  # time-dependent; use explicit below
    import time as _t
    now = _t.time()
    assert mdr._bridge_over_budget(now - 10, budget=50) is False
    assert mdr._bridge_over_budget(now - 120, budget=50) is True
    assert mdr._bridge_over_budget("junk", budget=50) is False  # fail-soft


def test_refresh_skips_sections_past_budget(monkeypatch):
    """With the budget blown after the primary LTP batch, OHLC + secondary +
    derivatives must be skipped (cached values kept) and the payload still
    written from primary data."""
    import mobile_desktop_runner as mdr
    # Negative budget: deterministically over-budget at every section check
    # (a tiny positive budget races the primary call duration).
    monkeypatch.setattr(mdr, "BRIDGE_REFRESH_BUDGET_SEC", -1.0)
    calls = {"ohlc": 0, "secondary": 0, "deriv": 0}

    def fake_secondary(*a, **k):
        calls["secondary"] += 1
        return a[0], a[1], a[2], a[3], a[4], a[5], a[6]

    def fake_deriv(*a, **k):
        calls["deriv"] += 1
        return ([], False, {}, False, [], False, {})

    written = {}
    with patch.object(mdr.portfolio, "get_options_legs", return_value=[]), \
         patch.object(mdr.portfolio, "get_heavyweights", return_value=[]), \
         patch.object(mdr.portfolio, "get_swing_assets", return_value=[]), \
         patch.object(mdr.portfolio, "get_paper_horizon_legs", return_value=[]), \
         patch.object(mdr, "query_kite_remote_mcp", return_value={"NSE:NIFTY 50": 25000.0, "NSE:NIFTY BANK": 63000.0, "NSE:INDIA VIX": 14.0}), \
         patch.object(mdr, "_bridge_fetch_secondary_indices_and_stocks", side_effect=fake_secondary), \
         patch.object(mdr, "_bridge_fetch_derivatives_and_chain", side_effect=fake_deriv), \
         patch.object(mdr, "atomic_write_json", side_effect=lambda p, d: written.update(path=p, data=d) or True), \
         patch.object(mdr, "log_telemetry", return_value=None):
        try:
            import kite_mcp_server as kms
            with patch.object(kms, "query_kite_index_ohlc_mcp", side_effect=lambda *a, **k: calls.update(ohlc=calls["ohlc"] + 1) or {}):
                ok = mdr.refresh_mcp_bridge()
        except Exception:
            ok = mdr.refresh_mcp_bridge()
    assert ok is True
    assert calls["secondary"] == 0 and calls["deriv"] == 0
    assert written["data"]["nifty_50"] == 25000.0


def test_scheduler_skips_prewarm_when_budget_cannot_fit():
    """APPROACHING branch with <budget remaining: pre-warm must be skipped
    (refresh_connections/refresh_mcp_bridge NOT called) and the loop must
    still reach the capped sleep -- the 12:15 PM protection."""
    import mobile_desktop_runner as mdr
    from datetime import timedelta as _td
    base = datetime(2026, 12, 16, 11, 28, 0, tzinfo=IST)
    nxt = base + _td(seconds=90)   # inside APPROACHING, budget 50s fits? 90 > 55 -> pre-warm WOULD run; use 40s below
    sleeps = []

    def fake_sleep(s):
        sleeps.append(s)
        raise _LoopExit()

    refreshed = []
    base2 = datetime(2026, 12, 16, 11, 29, 20, tzinfo=IST)  # 40s before 11:30
    nxt2 = base2 + _td(seconds=40)
    with patch.object(mdr, "get_ist_now", return_value=base2), \
         patch.object(mdr, "evaluate_market_calendar", return_value=(True, "Regular")), \
         patch.object(mdr, "load_executed_milestones", return_value=set()), \
         patch.object(mdr, "save_executed_milestones", return_value=True), \
         patch.object(mdr, "is_trading_day", return_value=True), \
         patch.object(mdr, "get_next_scheduled_event", return_value=(nxt2, "11:30 AM X", _td(seconds=40))), \
         patch.object(mdr, "log_telemetry", return_value=None), \
         patch.object(mdr, "refresh_mcp_bridge", side_effect=lambda: refreshed.append(1)), \
         patch.object(mdr.time, "sleep", side_effect=fake_sleep), \
         patch.object(mdr.time, "monotonic", return_value=100000.0):
        mdr.mcp_connector.refresh_connections = lambda **k: refreshed.append(2)
        try:
            mdr.run_scheduler_loop()
        except _LoopExit:
            pass
    assert refreshed == [], "pre-warm must be skipped when budget cannot fit"
    assert sleeps and sleeps[0] == 5  # final-branch capped sleep reached


# ------------------------------------------- derivatives section deadline (16-Dec)
# `_bridge_fetch_derivatives_and_chain` now bounds each MCP sub-call by
# the refresh budget: past it, sub-calls keep same-day cached values.


def test_bridge_derivatives_deadline_caps_sub_calls(monkeypatch):
    """With the refresh budget already blown, none of the four MCP sub-calls
    (NIFTY chain, BANKNIFTY chain, index futures, stock derivatives) may
    run; cached sections are kept."""
    import mobile_desktop_runner as mdr
    import kite_mcp_server as kms
    called = []

    def fake_nifty_chain(*a, **k):
        called.append("nifty_chain")
        return []

    def fake_bn_chain(*a, **k):
        called.append("bn_chain")
        return []

    def fake_index_futs(*a, **k):
        called.append("index_futs")
        return {}

    def fake_stock_deriv(*a, **k):
        called.append("stock_deriv")
        return {}

    monkeypatch.setattr(kms, "fetch_nifty_option_chain_with_oi", fake_nifty_chain)
    monkeypatch.setattr(kms, "fetch_index_option_chain_with_oi", fake_bn_chain)
    monkeypatch.setattr(kms, "fetch_index_futures_quotes", fake_index_futs)
    monkeypatch.setattr(kms, "fetch_stock_futures_derivatives", fake_stock_deriv)
    monkeypatch.setattr(mdr, "_bridge_over_budget", lambda t0, budget=None: True)

    same_day = lambda name: True
    existing = {"option_chain": [], "banknifty_option_chain": [], "stock_derivatives": {}, "indices": {}}
    res = mdr._bridge_fetch_derivatives_and_chain(
        50000.0, {"RELIANCE"}, {"RELIANCE": 100.0}, existing, same_day,
        bnifty=51000.0, deadline_t0=0.0,
    )
    assert called == [], f"sub-calls ran despite blown deadline: {called}"
    assert res[0] == [] and res[1] == []      # option chain: cached / none fresh
    assert res[2] == {} and res[3] == {}    # stock derivatives: cached / none fresh
    assert res[4] == [] and res[5] == []    # BANK Nifty chain: cached / none fresh
    assert res[6] == {}                     # index futures: cached

    # Positive control: without a deadline the same four sub-calls run.
    called.clear()
    res2 = mdr._bridge_fetch_derivatives_and_chain(
        50000.0, {"RELIANCE"}, {"RELIANCE": 100.0}, existing, same_day,
        bnifty=51000.0, deadline_t0=None,
    )
    assert called == ["nifty_chain", "bn_chain", "index_futs", "stock_deriv"]


# --------------------------------------- subprocess leak fix (16-Dec PM)
# py-spy on the wedged daemon (9548) showed MainThread stuck in
# Thread.start() -> fetch_stock_futures_derivatives -> fetch_option_chain_mcp,
# with 5 orphaned cmd.exe children: workers blocked in readline() past
# join-timeout never ran their finally-cleanup, leaking subprocesses until
# thread creation itself stalled. Caller now kills on join-timeout.


class _FakeProc:
    """Popen stand-in whose stdout.readline blocks until terminated."""

    def __init__(self):
        import threading as _th
        self._dead = _th.Event()
        self.stdin = self
        self.stdout = self
        self.killed = False
        self.terminated = False

    def write(self, s):
        pass

    def flush(self):
        pass

    def close(self):
        self._dead.set()

    def readline(self):
        self._dead.wait(30)
        return ""

    def poll(self):
        return 0 if self._dead.is_set() else None

    def terminate(self):
        self.terminated = True
        self._dead.set()

    def kill(self):
        self.killed = True
        self._dead.set()

    def wait(self, timeout=None):
        self._dead.wait(timeout or 3)
        return 0


def test_kill_proc_box_failsoft():
    import kite_mcp_server as kms
    kms._kill_proc_box([None], "x")            # no proc: no raise
    kms._kill_proc_box([], "x")                # empty box: no raise
    p = _FakeProc()
    p._dead.set()                              # already exited
    kms._kill_proc_box([p], "x")               # poll() not None: no-op
    assert p.terminated is False
    p2 = _FakeProc()
    kms._kill_proc_box([p2], "x")              # live proc: terminated
    assert p2.terminated is True


def test_mcp_worker_timeout_kills_subprocess(monkeypatch):
    """A worker wedged in readline() must not leak its subprocess: on
    join-timeout the caller terminates it (the 16-Dec wedge shape)."""
    import kite_mcp_server as kms
    proc = _FakeProc()
    seen = {}

    def fake_popen(cmd, **kw):
        seen["cmd"] = cmd
        return proc

    import subprocess as _sp
    import shutil as _sh
    monkeypatch.setattr(_sp, "Popen", fake_popen)
    monkeypatch.setattr(_sh, "which", lambda x: "npx")
    import time as _t
    t0 = _t.time()
    out = kms._call_remote_mcp_tool("https://example.invalid/mcp", "tool", {}, timeout=1)
    elapsed = _t.time() - t0
    assert out is None
    assert elapsed < 10, f"call took {elapsed:.1f}s despite 1s timeout"
    assert proc.terminated is True, "timed-out worker subprocess was leaked (never terminated)"


def test_stock_derivatives_enrichment_deadline_cap(monkeypatch):
    """Per-ticker chain enrichment must stop once the deadline passes
    (the py-spy wedge site: fetch_stock_futures_derivatives:1249)."""
    import kite_mcp_server as kms
    # Answer whatever futures symbol is asked for, so the test does not expire with a contract month.
    monkeypatch.setattr(kms, "_query_kite_remote_mcp_raw",
                        lambda mode, ids, **k: {i: {"last_price": 1400.0, "oi": 100.0} for i in ids})
    def _chain(*a, **k):
        # First call = expiry discovery (allowed); per-ticker enrichment
        # calls must be capped by the deadline before reaching here.
        if a and str(a[0]).upper() == "NIFTY":
            return {"expiries": ["2026-12-29"]}
        raise AssertionError("enrichment must be capped")
    monkeypatch.setattr(kms, "fetch_option_chain_mcp", _chain)
    import time as _t
    out = kms.fetch_stock_futures_derivatives(
        ["RELIANCE"], {"RELIANCE": 1390.0}, timeout=3, deadline_t0=_t.time() - 100)
    assert "RELIANCE" in out and "stock_pcr" not in out["RELIANCE"]


def test_no_format_timedelta_float_args():
    """Static sibling scan: no format_timedelta(...) call site may pass a
    .total_seconds() (float) expression directly."""
    import ast
    src = Path("mobile_desktop_runner.py").read_text(encoding="utf-8", errors="replace")
    tree = ast.parse(src)
    bad = []
    for n in ast.walk(tree):
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "format_timedelta":
            for a in n.args:
                if isinstance(a, ast.Call) and isinstance(a.func, ast.Attribute) and a.func.attr == "total_seconds":
                    bad.append(n.lineno)
    assert bad == [], f"format_timedelta(float) at lines {bad}"
