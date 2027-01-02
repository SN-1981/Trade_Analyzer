"""P13: sectoral-family scan. Hermetic: fixture HTML, patched fetch, state in tmp_path."""
import json
import os
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

import sector_family as sf
import sector_map

ROOT = Path(__file__).resolve().parent.parent
NOW = datetime(2027, 1, 2, 20, 45)
EXTRA = [
    "cement", "capital-goods", "chemicals", "commercial-transport-services", "construction", "consumer-services",
    "hospitals", "housing-finance", "insurance", "nbfc", "power", "retail", "telecommunications",
    "financial-services-25-50-index", "financial-services-ex-bank", "reits-realty", "500-healthcare",
    "midsmall-financial-services", "midsmall-healthcare", "midsmall-it-telecom",
]
FAMILY = sorted(sf.FAMILY_SLUGS.values()) + ["nifty-" + s for s in EXTRA]


def page(slugs, closed=True):
    links = "".join(
        f'<li><a href="https://www.niftyindices.com/indices/equity/sectoral-indices/{s}"><span>{s}</span></a></li>'
        for s in slugs)
    return f"<html><body><ul>{links}</ul>" + ("</body></html>" if closed else "")


class Web:
    def __init__(self):
        self.body, self.calls = page(FAMILY), 0

    def __call__(self, url, timeout):
        self.calls += 1
        if isinstance(self.body, Exception):
            raise self.body
        return self.body


@pytest.fixture
def web(monkeypatch, tmp_path):
    fake = Web()
    monkeypatch.setattr(sf, "_http_get", fake)
    monkeypatch.setattr(sf, "STATE_FILE", str(tmp_path / "state" / "sector_family.json"))
    monkeypatch.setenv("SUTRANA_SECTOR_FAMILY_AUTOREFRESH", "1")
    monkeypatch.delenv("SUTRANA_SECTOR_FAMILY_REFRESH_DAYS", raising=False)
    monkeypatch.setattr(sys, "argv", ["runner"])
    return fake


@pytest.fixture
def logs():
    seen = []

    def log(category, message, level="INFO"):
        seen.append((level, message))

    log.seen = seen
    return log


def state():
    return json.loads(Path(sf.STATE_FILE).read_text(encoding="utf-8"))


def test_every_tracked_index_is_mapped_or_declared_outside():
    assert {i[0] for i in sector_map.INDICES} == set(sf.FAMILY_SLUGS) | sf.OUTSIDE_FAMILY


def test_first_scan_lists_untracked_without_calling_energy_delisted(web, logs):
    before = sector_map.INDICES
    result = sf.scan_family(log=logs, now=NOW)
    assert len(result["slugs"]) == 34 and len(result["new"]) == 20 and result["gone"] == []
    assert logs.seen[0][0] == "WARN" and "nifty-telecommunications" in logs.seen[0][1]
    assert sector_map.INDICES is before
    saved = state()
    assert saved["_source"] == sf.SOURCE_URL
    assert saved["_updated"] == saved["_checked"] == "2027-01-02T20:45:00"


def test_unchanged_family_is_quiet_and_keeps_provenance(web, logs):
    sf.scan_family(log=logs, now=NOW)
    first = state()
    sf.scan_family(log=logs, now=NOW + timedelta(days=30))
    assert logs.seen[-1][0] == "INFO"
    second = state()
    assert (second["slugs"], second["_updated"]) == (first["slugs"], first["_updated"])
    assert second["_checked"] > first["_checked"]


def test_launch_and_delisting_warn(web, logs):
    sf.scan_family(log=logs, now=NOW)
    web.body = page([s for s in FAMILY if s != "nifty-media"] + ["nifty-defence"])
    result = sf.scan_family(log=logs, now=NOW + timedelta(days=30))
    level, message = logs.seen[-1]
    assert level == "WARN" and result["gone"] == ["Media"]
    assert "added ['nifty-defence']" in message and "removed ['nifty-media']" in message


@pytest.mark.parametrize("body", [
    OSError("unreachable"), TimeoutError("slow"), "<html>Access Denied</html>",
    page(FAMILY, closed=False), page(FAMILY[:20]), page(FAMILY[:28]),
])
def test_bad_fetch_keeps_snapshot(web, logs, body):
    sf.scan_family(log=logs, now=NOW)
    before = state()
    logs.seen.clear()
    web.body = body
    assert sf.scan_family(log=logs, now=NOW + timedelta(days=30))["ok"] is False
    assert state() == before
    assert [level for level, _ in logs.seen] == ["INFO"]


def test_monthly_cadence(web):
    assert sf.family_if_due(now=NOW) is True
    assert sf.family_if_due(now=NOW + timedelta(days=29)) is False
    assert sf.family_if_due(now=NOW + timedelta(days=30)) is True
    assert sf.family_if_due(now=NOW + timedelta(days=31)) is False  # unchanged list still advances the clock
    assert web.calls == 2


def test_failed_scan_retries_next_day_not_on_every_restart(web):
    web.body = OSError("down")
    assert sf.family_if_due(now=NOW) is False
    assert sf.family_if_due(now=NOW + timedelta(hours=1)) is False
    assert web.calls == 1
    assert "slugs" not in state() and "_checked" not in state()
    web.body = page(FAMILY)
    assert sf.family_if_due(now=NOW + timedelta(days=1)) is True


@pytest.mark.parametrize("env,argv", [
    ("0", ["runner"]), ("1", ["runner", "--test"]), ("1", ["runner", "--dry-run"]), ("1", ["runner", "--force-now"]),
])
def test_off_and_dry_runs_touch_nothing(web, monkeypatch, env, argv):
    monkeypatch.setenv("SUTRANA_SECTOR_FAMILY_AUTOREFRESH", env)
    monkeypatch.setattr(sys, "argv", argv)
    assert sf.family_if_due(now=NOW) is False
    assert web.calls == 0 and not os.path.exists(sf.STATE_FILE)


def test_calculation_modules_never_import_the_scan():
    for name in ("forecast_engine.py", "portfolio_manager.py"):
        assert not re.search(r"\bsector_family\b", (ROOT / name).read_text(encoding="utf-8"))


def test_block_page_for_a_held_sector_keeps_the_existing_map(monkeypatch, tmp_path, logs):
    from portfolio_manager import PortfolioManager
    portfolio = PortfolioManager(db_path=str(tmp_path / "p.db"))
    monkeypatch.setattr(sys, "argv", ["runner"])
    monkeypatch.setenv("SUTRANA_SECTOR_BREADTH", "1")
    blocked: set = set()

    def fetch(url, timeout):
        name = url.rsplit("/", 1)[-1]
        return "<html>blocked</html>" if name in blocked else f"Symbol,Industry\n{name[:-4].upper()},X\n"

    monkeypatch.setattr(sector_map, "_http_get", fetch)
    assert sector_map.refresh_if_due(portfolio, log=logs, now=NOW) is True
    before = sector_map.load_map(portfolio)
    blocked.add("ind_niftyautolist.csv")
    assert sector_map.refresh_if_due(portfolio, log=logs, now=NOW + timedelta(days=7)) is False
    assert sector_map.load_map(portfolio) == before
