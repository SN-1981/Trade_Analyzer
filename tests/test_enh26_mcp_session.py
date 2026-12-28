"""ENH-26: persistent MCP sessions and parallel bridge sections. Uses a real subprocess (tests/fake_mcp_server.py)
that speaks the same newline-delimited JSON-RPC as `npx mcp-remote`; no network, no npx."""
import sys
import threading
import time
from pathlib import Path

import psutil
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import mcp_session  # noqa: E402
from mcp_session import McpSession, SessionUnavailable  # noqa: E402

FAKE = str(Path(__file__).resolve().parent / "fake_mcp_server.py")


def _factory(url):
    return [sys.executable, FAKE]


@pytest.fixture
def session():
    made = []

    def make(**kw):
        s = McpSession("test://server", command_factory=_factory, **kw)
        made.append(s)
        return s

    yield make
    for s in made:
        s.close()
    mcp_session.shutdown_all()


# ------------------------------------------------------------------ reuse
def test_one_process_serves_many_calls(session):
    s = session()
    results = [s.call("echo", {"i": i}, timeout=5) for i in range(5)]
    assert len({r["pid"] for r in results}) == 1                      # the same process every time
    assert [r["n"] for r in results] == [1, 2, 3, 4, 5]
    assert [r["args"]["i"] for r in results] == list(range(5))
    assert s.stats()["starts"] == 1 and s.stats()["ok"] == 5


def test_startup_cost_is_paid_once(session, monkeypatch):
    monkeypatch.setenv("FAKE_START_DELAY", "0.8")                     # emulates a slow `npx` start
    s = session()
    t0 = time.time()
    assert s.call("echo", {}, timeout=5)["ok"]
    first = time.time() - t0
    t0 = time.time()
    for _ in range(10):
        assert s.call("echo", {}, timeout=5)["ok"]
    later = time.time() - t0
    assert first >= 0.7 and later < first                              # ten more calls cost less than the one start


def test_noise_and_notifications_are_ignored(session):
    s = session()
    assert s.call("noise", {"x": 1}, timeout=5)["args"] == {"x": 1}
    assert s.call("echo", {}, timeout=5)["ok"]


def test_concurrent_callers_each_get_their_own_answer(session):
    s = session(max_inflight=4)
    out, errors = {}, []

    def work(i):
        try:
            out[i] = s.call("echo", {"who": i}, timeout=10)["args"]["who"]
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=work, args=(i,)) for i in range(12)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert not errors and out == {i: i for i in range(12)}            # no cross-wired replies


# ------------------------------------------------------------------ failure handling
def test_a_timeout_returns_none_and_one_timeout_does_not_restart(session):
    s = session()
    pid = s.call("echo", {}, timeout=5)["pid"]
    assert s.call("sleep", {"sec": 1.0}, timeout=0.3) is None          # slow server: same answer the one-shot gives
    after = s.call("echo", {}, timeout=5)                              # waits behind the slow call, then works
    assert after["pid"] == pid and s.stats()["starts"] == 1


def test_two_consecutive_timeouts_restart_the_session(session):
    s = session()
    pid = s.call("echo", {}, timeout=5)["pid"]
    assert s.call("sleep", {"sec": 3}, timeout=0.2) is None
    assert s.call("sleep", {"sec": 3}, timeout=0.2) is None
    fresh = s.call("echo", {}, timeout=5)
    assert fresh["pid"] != pid and s.stats()["starts"] == 2            # wedged process replaced


def test_process_crash_is_a_transport_failure_and_the_next_call_recovers(session):
    s = session()
    pid = s.call("echo", {}, timeout=5)["pid"]
    with pytest.raises(SessionUnavailable):
        s.call("crash", {}, timeout=5)                                  # caller will fall back to one-shot
    again = s.call("echo", {}, timeout=5)
    assert again["ok"] and again["pid"] != pid


def test_tool_errors_and_unparseable_replies_return_none_without_restart(session):
    s = session()
    pid = s.call("echo", {}, timeout=5)["pid"]
    assert s.call("error", {}, timeout=5) is None
    assert s.call("badjson", {}, timeout=5) is None
    assert s.call("echo", {}, timeout=5)["pid"] == pid
    assert s.stats()["tool_errors"] == 2


def test_idle_session_is_restarted(session):
    s = session(idle_ttl=0.3)
    pid = s.call("echo", {}, timeout=5)["pid"]
    time.sleep(0.5)
    assert s.call("echo", {}, timeout=5)["pid"] != pid


def test_unstartable_commands_raise_session_unavailable():
    for factory in (lambda u: ["/no/such/binary-xyz"], lambda u: [sys.executable, "-c", "pass"]):   # missing / exits at once
        s = McpSession("test://bad", command_factory=factory, start_timeout=5)
        t0 = time.time()
        with pytest.raises(SessionUnavailable):
            s.call("echo", {}, timeout=2)
        assert time.time() - t0 < 4                                     # the exit wakes the waiter; no full-timeout sleep


def test_close_kills_the_process(session):
    s = session()
    pid = s.call("echo", {}, timeout=5)["pid"]
    s.close()
    time.sleep(0.3)
    assert not psutil.pid_exists(pid) or psutil.Process(pid).status() == psutil.STATUS_ZOMBIE


# ------------------------------------------------------------------ wiring into kite_mcp_server
@pytest.fixture
def persistent(monkeypatch):
    monkeypatch.setenv("SUTRANA_MCP_PERSISTENT", "1")
    monkeypatch.setattr(mcp_session, "COMMAND_FACTORY", _factory)
    yield
    mcp_session.shutdown_all()


def test_call_remote_mcp_tool_uses_the_session_when_enabled(persistent):
    import kite_mcp_server as k
    a = k._call_remote_mcp_tool("https://example.test/mcp", "echo", {"q": 1}, timeout=5)
    b = k._call_remote_mcp_tool("https://example.test/mcp", "echo", {"q": 2}, timeout=5)
    assert a["pid"] == b["pid"] and b["args"] == {"q": 2}


def test_kite_quote_and_chain_helpers_use_the_session(persistent):
    import kite_mcp_server as k
    q = k._query_kite_remote_mcp_raw("quote", ["NSE:NIFTY 50", "NSE:RELIANCE"], timeout=5)
    assert q == {"mode": "quote", "instruments": ["NSE:NIFTY 50", "NSE:RELIANCE"]}
    k._CHAIN_CACHE.clear()
    chain = k.fetch_option_chain_mcp("NIFTY", limit=5, timeout=5)
    assert chain is not None and chain["strike_map"] == {} and chain["expiry"] is None   # parsed by the shared helper
    k._CHAIN_CACHE.clear()


def test_chain_payload_parser_matches_the_documented_shape():
    import kite_mcp_server as k
    res = k._chain_result_from_payload({"data": {"expiry": "2026-12-29", "expiries": ["2026-12-29"], "future": {"ltp": 1},
                                                 "strikes": [{"strike": 25000, "call": {"oi": 5}, "put": {"oi": 7}}]}})
    assert res == {"expiry": "2026-12-29", "expiries": ["2026-12-29"], "future": {"ltp": 1},
                   "strike_map": {25000.0: {"CE": {"oi": 5}, "PE": {"oi": 7}}}}
    with pytest.raises((KeyError, TypeError, ValueError)):
        k._chain_result_from_payload({"data": {"strikes": [{"nope": 1}]}})


def test_off_by_default_the_session_code_is_never_touched(monkeypatch):
    import shutil
    import kite_mcp_server as k
    monkeypatch.delenv("SUTRANA_MCP_PERSISTENT", raising=False)
    monkeypatch.setattr(mcp_session, "get_session", lambda *a, **kw: (_ for _ in ()).throw(AssertionError("session used while off")))
    monkeypatch.setattr(shutil, "which", lambda name: None)             # one-shot path then returns at once
    assert k._call_remote_mcp_tool("https://example.test/mcp", "echo", {}, timeout=1) is None
    assert k._query_kite_remote_mcp_raw("ltp", ["NSE:X"], timeout=1) == {}


def test_transport_failure_falls_back_to_the_one_shot_path(monkeypatch):
    import shutil
    import kite_mcp_server as k
    monkeypatch.setenv("SUTRANA_MCP_PERSISTENT", "1")
    monkeypatch.setattr(mcp_session, "COMMAND_FACTORY", lambda u: ["/no/such/binary-xyz"])
    monkeypatch.setattr(shutil, "which", lambda name: None)             # make the one-shot path return immediately
    try:
        assert k._call_remote_mcp_tool("https://example.test/mcp", "echo", {}, timeout=1) is None   # no exception escapes
        assert k._query_kite_remote_mcp_raw("ltp", ["NSE:X"], timeout=1) == {}
    finally:
        mcp_session.shutdown_all()


def test_registry_shares_one_session_per_url_and_reports_stats(monkeypatch):
    monkeypatch.setattr(mcp_session, "COMMAND_FACTORY", _factory)
    try:
        a = mcp_session.get_session("test://a")
        assert mcp_session.get_session("test://a") is a and mcp_session.get_session("test://b") is not a
        a.call("echo", {}, timeout=5)
        line = mcp_session.stats_line()
        assert "a[starts=1 calls=1 ok=1" in line
    finally:
        mcp_session.shutdown_all()
    assert mcp_session.stats_line() == "no sessions"
