"""P10: shared holiday calendar, the 2027 file, opt-in refresh and the rewired consumers (hermetic)."""
import json
import os
from datetime import date, datetime
from pathlib import Path

import pytest

import holiday_calendar as hc

REPO = Path(__file__).resolve().parent.parent


@pytest.fixture
def cal(monkeypatch, tmp_path):
    events = []
    monkeypatch.setattr(hc, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(hc, "_emit", lambda c, m, level="INFO": events.append((c, level, m)))
    monkeypatch.setattr(hc, "_now", lambda: datetime(2027, 1, 4, 10, 0))
    hc.reset_cache()

    def write(year, holidays, **extra):
        path = tmp_path / f"holidays_{year}.json"
        path.write_text(json.dumps({"holidays": holidays, **extra}), encoding="utf-8")
        return path

    yield type("Cal", (), {"write": staticmethod(write), "events": events, "dir": tmp_path,
                           "names": lambda self: [e[0] for e in events]})()
    hc.reset_cache()


def test_resolution_and_single_missing_warn(cal):
    cal.write(2025, {"2025-08-15": "old"})
    cal.write(2026, {"2026-01-26": "R"})
    assert hc.get_holiday_calendar(date(2026, 3, 1))[0] == {"2026-01-26": "R"}
    for _ in range(2):
        assert hc.get_holiday_calendar(date(2027, 3, 1))[0] == {"2026-01-26": "R"}
    assert cal.names().count("HOLIDAY_FILE_MISSING") == 1


def test_no_files_and_corrupt_file_fail_open(cal):
    assert hc.get_holiday_calendar() == ({}, {})
    assert hc.is_trading_day(date(2027, 1, 26))
    (cal.dir / "holidays_2027.json").write_text("{broken", encoding="utf-8")
    assert hc.get_holiday_calendar() == ({}, {})
    assert "CALENDAR_REFRESH" in cal.names()


def test_reload_on_mtime_month_and_force(cal, monkeypatch):
    path = cal.write(2027, {"2027-01-26": "R"})
    assert len(hc.get_holidays_set(2027)) == 1
    cal.write(2027, {"2027-01-26": "R", "2027-03-22": "Holi"})
    os.utime(path, (1, 1))
    assert len(hc.get_holidays_set(2027)) == 2
    hc.get_holidays_set(2027)
    assert cal.names().count("CALENDAR_REFRESH") == 1
    monkeypatch.setattr(hc, "_now", lambda: datetime(2027, 2, 1))
    hc.get_holidays_set(2027)
    assert cal.names().count("CALENDAR_REFRESH") == 2
    hc.get_holiday_calendar(force_refresh=True)
    assert len(hc.get_holidays_set(2027)) == 2


def test_partial_warns_once_per_day(cal, monkeypatch):
    cal.write(2027, {"2027-01-26": "R"}, _partial=True)
    assert not hc.is_trading_day(date(2027, 1, 26))
    hc.get_holiday_calendar()
    assert cal.names().count("HOLIDAY_PARTIAL") == 1
    monkeypatch.setattr(hc, "_now", lambda: datetime(2027, 1, 5))
    hc.get_holiday_calendar()
    assert cal.names().count("HOLIDAY_PARTIAL") == 2


def _payload(year, n=9, extra=None):
    rows = [{"tradingDate": f"{d:02d}-Mar-{year}", "description": f"H{d}"} for d in range(1, n + 1)]
    return json.dumps({"FO": rows + (extra or [])}).encode()


def test_refresh_write_unchanged_and_divergent(cal, monkeypatch):
    monkeypatch.setattr(hc, "_http_get", lambda url, t: _payload(2027))
    assert hc.refresh_from_nse(2027) == "written"
    assert hc.refresh_from_nse(2027) == "unchanged"
    cal.write(2027, {"2027-01-26": "R"}, special_sessions={"2027-10-29": {"name": "M", "window": "w"}})
    assert hc.refresh_from_nse(2027) == "written"
    assert (cal.dir / "holidays_2027.json.bak").exists()
    saved = json.loads((cal.dir / "holidays_2027.json").read_text(encoding="utf-8"))
    assert saved["_source"] in hc.REFRESH_SOURCES and "2027-10-29" in saved["special_sessions"]


@pytest.mark.parametrize("response", [
    OSError("HTTP 404"), b"<html>", _payload(2026), _payload(2027, n=2),
    _payload(2027, extra=[{"tradingDate": "01-Jan-2028", "description": "x"}]),
])
def test_refresh_never_writes_bad_data(cal, monkeypatch, response):
    path = cal.write(2027, {"2027-01-26": "R"})
    before = path.read_bytes()

    def fake(url, timeout):
        if isinstance(response, Exception):
            raise response
        return response

    monkeypatch.setattr(hc, "_http_get", fake)
    assert hc.refresh_from_nse(2027) == "skipped"
    assert path.read_bytes() == before and "HOLIDAY_REFRESH_SKIPPED" in cal.names()


def test_refresh_guards(cal, monkeypatch):
    calls = []
    monkeypatch.setattr(hc, "refresh_from_nse", lambda y, timeout=8.0: calls.append(y))
    monkeypatch.delenv("SUTRANA_HOLIDAY_AUTOREFRESH", raising=False)
    hc.refresh_if_enabled([])
    monkeypatch.setenv("SUTRANA_HOLIDAY_AUTOREFRESH", "1")
    for flag in ("--test", "--dry-run", "--force-now"):
        hc.refresh_if_enabled([flag])
    assert calls == []
    hc.refresh_if_enabled([])
    monkeypatch.setattr(hc, "_now", lambda: datetime(2027, 12, 1))
    hc.refresh_if_enabled([])
    assert calls == [2027, 2027, 2028]


# ------------------------------------------------------------------ shipped files and consumers
def test_shipped_2027_matches_circular():
    data = json.loads((REPO / "holidays_2027.json").read_text(encoding="utf-8"))
    days = [date.fromisoformat(d) for d in data["holidays"]]
    assert len(days) == 19 and sum(d.weekday() < 5 for d in days) == 10
    assert "_partial" not in data


def test_consumers_agree_on_2027():
    import health_watchdog
    import mobile_desktop_runner as mdr
    import portfolio_manager as pm
    from trading_automation_engine import MarketStatus, WebSearchMarketDataProvider
    for d in (date(2027, 1, 26), date(2027, 10, 29), date(2026, 12, 25)):
        assert mdr.evaluate_market_calendar(datetime(d.year, d.month, d.day, 10))[0] is False
        assert health_watchdog._is_trading_day_ist(d) is False
        assert d.isoformat() in pm._get_holidays_set(d.year)
        assert WebSearchMarketDataProvider().check_market_status(d)[0] == MarketStatus.CLOSED_HOLIDAY
    assert "2026-01-26" in mdr.NSE_HOLIDAYS_2026


def test_trading_day_count_crosses_new_year():
    from portfolio_manager import count_trading_days
    # 24 Dec 2026 to 4 Jan 2027: 24, 28, 29, 30, 31, 1, 4 (25-Dec is a holiday)
    assert count_trading_days(date(2026, 12, 24), date(2027, 1, 4)) == 7


def test_republic_day_2027_expiry_is_consistent():
    from kite_mcp_server import _kite_expiry_token
    from portfolio_manager import get_dynamic_expiry_date
    from exchange_specs import is_valid_expiry
    assert get_dynamic_expiry_date(date(2027, 1, 20), underlying="NIFTY") == "2027-01-25"
    assert get_dynamic_expiry_date(date(2026, 12, 30), underlying="BANKNIFTY") == "2027-01-25"
    assert is_valid_expiry("NIFTY", "2027-01-25", hc.holidays_around("2027-01-25"))
    assert _kite_expiry_token(date(2027, 1, 25)) == "27JAN"
