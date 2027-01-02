"""SA-32: synthetic Dec-9 interval fixtures for tests that read live report data.

On a clean checkout `reports/2026/12/09122026` does not exist (it is gitignored
daemon output), which made 12 tests silently skip. This session fixture
materialises fully synthetic interval files there from the committed templates
in tests/fixtures/synthetic (fake tickers / randomised amounts) before any test
runs. Existing files are never overwritten, so a live daemon day directory is
left untouched.
"""

import os
import shutil
import tempfile
from pathlib import Path

# ENH-21: keep test runs out of the daemon's real telemetry logs. Set before any test module
# imports mobile_desktop_runner (which reads LOGS_BASE_DIR at import). A developer-set value wins.
os.environ.setdefault("LOGS_BASE_DIR", tempfile.mkdtemp(prefix="sutrana_test_logs_"))
# ENH-27: the learning card reads the real portfolio.db; keep existing report tests independent of it.
os.environ.setdefault("SUTRANA_LEARNING_BLOCK", "off")

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
DAY = REPO_ROOT / "reports" / "2026" / "12" / "09122026"
TEMPLATES = Path(__file__).resolve().parent / "fixtures" / "synthetic"
NEEDED = [
    "interval_0920.md", "interval_0920.html", "interval_0920.json",
    "interval_0930.md", "interval_0930.html", "interval_0930.json",
]


@pytest.fixture(scope="session", autouse=True)
def ensure_synthetic_fixtures():
    missing_tpl = [n for n in NEEDED if not (TEMPLATES / n).is_file()]
    assert not missing_tpl, f"synthetic fixture templates missing: {missing_tpl}"
    DAY.mkdir(parents=True, exist_ok=True)
    copied = []
    for n in NEEDED:
        dst = DAY / n
        if not dst.exists():
            shutil.copyfile(TEMPLATES / n, dst)
            copied.append(n)
    if copied:
        print(f"[conftest] materialised synthetic fixtures: {copied}")
    yield


ALLOWED_SKIP_MARKERS = {"skip", "skipif", "xfail"}


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    rep = outcome.get_result()
    if rep.skipped:
        marker_names = {m.name for m in item.own_markers}
        if not (marker_names & ALLOWED_SKIP_MARKERS):
            rep.outcome = "failed"
            rep.longrepr = (
                f"UNEXPECTED SKIP (no explicit skip marker): {item.nodeid}\n"
                f"implicit pytest.skip() is not allowed; use @pytest.mark.skip explicitly "
                f"or fix the fixture dependency instead."
            )



@pytest.fixture(autouse=True)
def _isolated_alert_state(monkeypatch, tmp_path):
    """P6: a test must never mark an alert or a gap as already reported for the real daemon."""
    monkeypatch.setenv("SUTRANA_ALERT_STATE_PATH", str(tmp_path / "alert_state.json"))
    monkeypatch.setenv("SUTRANA_MISSED_STATE_DIR", str(tmp_path))


@pytest.fixture(autouse=True)
def _no_same_day_rule(monkeypatch):
    """Older tests roll on the live calendar; the expiry-day rule has its own test."""
    monkeypatch.setenv("SUTRANA_NO_SAME_DAY_LEGS", "false")


@pytest.fixture(autouse=True)
def _isolated_llm_cache(monkeypatch, tmp_path):
    """SA-06: never reuse or write the daemon's commentary cache from a test."""
    import llm_market_analyst
    monkeypatch.setattr(llm_market_analyst, "CACHE_FILE", str(tmp_path / "llm_cache.json"))
    # P4: a live 429 cooldown (disk or memory) must not change what a test calls.
    monkeypatch.setattr(llm_market_analyst, "USAGE_FILE", str(tmp_path / "llm_usage.json"))
    monkeypatch.setattr(llm_market_analyst, "_COOLDOWNS", {})


@pytest.fixture(autouse=True)
def _no_sector_network(monkeypatch):
    """P9: no test reaches niftyindices.com. Tests that exercise fetching replace this stub."""
    import sector_map

    def _blocked(url, timeout):
        raise OSError("network disabled in tests")

    monkeypatch.setattr(sector_map, "_http_get", _blocked)
    import holiday_calendar
    monkeypatch.setattr(holiday_calendar, "_http_get", _blocked)
    import sector_family
    monkeypatch.setattr(sector_family, "_http_get", _blocked)
