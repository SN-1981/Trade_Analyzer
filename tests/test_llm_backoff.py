"""P4: LLM provider cooldown after HTTP 429. Hermetic: urlopen is faked, the clock is pinned."""
import json
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from email.message import Message

import pytest

import ist_clock
import llm_market_analyst as lma

T0 = datetime(2026, 12, 30, 11, 0, tzinfo=ist_clock.IST)
TEXT = " ".join(["steady"] * 40) + "."


class _Resp:
    status = 200

    def __init__(self, body):
        self.body = json.dumps(body).encode("utf-8")

    def read(self):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class _Net:
    """Fake urlopen: records each call; a provider is ``ok`` unless given an HTTP status."""

    def __init__(self):
        self.calls, self.gemini, self.openrouter, self.retry_after = [], None, None, None

    def __call__(self, req, timeout=None):
        name = "gemini" if "googleapis" in req.full_url else "openrouter"
        self.calls.append(name)
        status = getattr(self, name)
        if status:
            hdrs = Message()
            if self.retry_after is not None:
                hdrs["Retry-After"] = self.retry_after
            raise urllib.error.HTTPError(req.full_url, status, "err", hdrs, None)
        if name == "gemini":
            return _Resp({"candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": TEXT}]}}]})
        return _Resp({"choices": [{"message": {"content": TEXT}}]})


@pytest.fixture
def net(monkeypatch):
    fake = _Net()
    monkeypatch.setattr(urllib.request, "urlopen", fake)
    monkeypatch.setattr(lma.time, "sleep", lambda s: None)
    for k, v in {"LLM_PROVIDER": "hybrid", "GEMINI_API_KEY": "g", "OPENROUTER_API_KEY": "o",
                 "GEMINI_MODEL": "gemini-test", "OPENROUTER_FREE_MODELS": "m1,m2",
                 "SUTRANA_LLM_CACHE": "0"}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("SUTRANA_LLM_429_COOLDOWN_SEC", raising=False)
    ist_clock.override_now(T0)
    yield fake
    ist_clock.clear_override()


def _run(logs=None, report="r"):
    """One interval, with a new analyst each time, as the runner does."""
    logs = [] if logs is None else logs
    a = lma.LLMMarketAnalyst(enabled=True, logger=lambda c, m, level="INFO": logs.append((c, level, m)))
    return a.synthesize_interval(report, "11:00 AM"), a, logs


def _after(seconds):
    ist_clock.override_now(T0 + timedelta(seconds=seconds))


def test_gemini_429_is_skipped_until_expiry(net):
    net.gemini = 429
    _run()
    net.calls.clear()
    _after(900)
    out, analyst, logs = _run()
    assert net.calls == ["openrouter"]
    assert TEXT in out and analyst.last_model_used == "openrouter:m1"
    assert [(lvl, m) for c, lvl, m in logs if c == "LLM_GEMINI_COOLDOWN"] == [
        ("INFO", "skipping until 11:30 (429 at 11:00)")]
    assert not [c for c, *_ in logs if c == "LLM_GEMINI_FAIL"]
    net.gemini, net.calls[:] = None, []
    _after(1801)
    _run()
    assert net.calls == ["gemini"]


def test_a_429_day_makes_one_gemini_attempt_per_window(net):
    net.gemini = 429
    fails = 0
    for minute in range(0, 120, 15):  # 8 intervals across four 30-minute windows
        _after(minute * 60)
        fails += sum(c == "LLM_GEMINI_FAIL" for c, *_ in _run()[2])
    assert net.calls.count("gemini") == 4 and fails == 4


@pytest.mark.parametrize("floor, header, expected", [
    ("60", "120", 120), ("600", "120", 600), (None, "120", 1800), (None, "3600", 3600),
    ("60", "Wed, 30 Dec 2026 06:00:00 GMT", 60), ("junk", None, 1800),
    ("60", "inf", 60), ("60", "999999999", 86400),
])
def test_cooldown_length(net, monkeypatch, floor, header, expected):
    if floor is not None:
        monkeypatch.setenv("SUTRANA_LLM_429_COOLDOWN_SEC", floor)
    net.gemini, net.retry_after = 429, header
    _run()
    entry = lma._COOLDOWNS["gemini:gemini-test"]
    assert entry["until"] - entry["at"] == expected


def test_openrouter_candidate_cools_down_on_its_own(net):
    net.gemini = net.openrouter = 429
    _run()
    assert net.calls == ["gemini", "openrouter", "openrouter"]
    assert set(lma._COOLDOWNS) == {"gemini:gemini-test", "openrouter:m1", "openrouter:m2"}


def test_all_cooling_goes_straight_to_fallback_without_network(net):
    net.gemini = net.openrouter = 429
    _run()
    net.calls.clear()
    out, analyst, logs = _run()
    assert net.calls == []
    assert analyst.last_model_used == "pure-python-fallback" and "0 LLM tokens" in out
    assert not [1 for _, lvl, _ in logs if lvl == "WARN"]
    assert [m for c, _, m in logs if c == "LLM_FALLBACK"][0].startswith("All LLM providers cooling down")


def test_other_errors_start_no_cooldown(net):
    net.gemini = 503
    _run()
    _run()
    assert net.calls.count("gemini") == 2 and not lma._COOLDOWNS


def test_cache_hit_short_circuits_before_any_provider(net, monkeypatch):
    monkeypatch.setenv("SUTRANA_LLM_CACHE", "1")
    _run()
    lma._set_cooldown("gemini:gemini-test")
    net.calls.clear()
    out, _, logs = _run()
    assert net.calls == [] and "inputs unchanged" in out
    assert [c for c, *_ in logs if c.endswith(("COOLDOWN", "CACHE_HIT"))] == ["LLM_CACHE_HIT"]


def test_restart_honours_persisted_cooldown(net):
    net.gemini = 429
    _run()
    lma._COOLDOWNS.clear()  # new process
    net.calls.clear()
    _after(600)
    _run()
    assert net.calls == ["openrouter"]


def test_cooldown_survives_the_daily_counter_reset(net):
    lma._set_cooldown("gemini:gemini-test")
    lma._record_disk_call("openrouter", "m1")
    lma._COOLDOWNS.clear()
    assert lma._active_cooldown("gemini:gemini-test")


@pytest.mark.parametrize("content", ["not json", "[1, 2]", '{"cooldowns": [1]}',
                                     '{"cooldowns": {"gemini:gemini-test": "x"}}'])
def test_corrupt_usage_file_is_fail_soft(net, content):
    with open(lma.USAGE_FILE, "w", encoding="utf-8") as f:
        f.write(content)
    out, _, _ = _run()
    assert TEXT in out and net.calls == ["gemini"]


def test_unwritable_usage_file_keeps_the_in_memory_cooldown(net, monkeypatch):
    def boom(*a, **k):
        raise OSError("locked")
    monkeypatch.setattr(lma, "atomic_write_json", boom)
    net.gemini = 429
    _run()
    net.calls.clear()
    _run()
    assert net.calls == ["openrouter"]
