"""Auto-exit settlement into the local holdings ledger."""
from datetime import datetime
from unittest.mock import MagicMock

import pytest

import exit_aging
import exit_settlement
from derivatives_engine import DerivativesEngine
from portfolio_manager import PortfolioManager, now_ist
from report_brief import closed_today_md

LIVE = datetime(2027, 1, 4, 11, 0)


@pytest.fixture
def pm(tmp_path, monkeypatch):
    monkeypatch.setenv("SUTRANA_SETTLE_CONFIRM_MIN_GAP_SEC", "0")
    book = PortfolioManager(db_path=str(tmp_path / "t.db"))
    with book._get_connection() as c:
        c.execute("DELETE FROM stocks")
        c.commit()
    book.add_stock("RELIANCE", "HEAVYWEIGHT", 1300, 1255, 1500, weight_pct=9.2)
    return book


def today():
    return now_ist().strftime("%Y-%m-%d")


def breach(pm, ticker="RELIANCE", price=1220):
    pm.update_spot(ticker, price)
    return pm.settle_breached_swings()


def test_pillar_books_once_on_second_breach(pm):
    assert breach(pm) == []
    [trade] = breach(pm)
    assert (trade["asset_type"], trade["exit_source"]) == ("HEAVYWEIGHT", "AUTO_STOP")
    assert pm.get_heavyweights() == []
    assert breach(pm) == []
    assert len(pm.get_realized_swing_trades(today())) == 1


def test_recovery_resets_confirmation(pm):
    breach(pm)
    pm.update_spot("RELIANCE", 1260)
    assert breach(pm) == []


def test_intervals_closer_than_gap_count_once(pm, monkeypatch):
    monkeypatch.setenv("SUTRANA_SETTLE_CONFIRM_MIN_GAP_SEC", "300")
    assert breach(pm) == [] and breach(pm) == []


def test_bad_tick_unfetched_and_old_price_not_booked(pm):
    assert breach(pm, price=100) == [] and breach(pm, price=100) == []
    pm.update_spot("RELIANCE", 1220)
    assert pm.settle_breached_swings(only_tickers=set()) == []
    with pm._get_connection() as c:
        c.execute("UPDATE stocks SET spot_updated_at = '2020-01-01 10:00:00'")
        c.commit()
    assert pm.settle_breached_swings() == [] and pm.settle_breached_swings() == []


def test_daily_cap(pm, monkeypatch):
    monkeypatch.setenv("SUTRANA_SETTLE_MAX_PER_DAY", "1")
    monkeypatch.setenv("SUTRANA_SETTLE_CONFIRM_INTERVALS", "1")
    pm.add_stock("DIXON", "SWING", 130, 120, 150)
    pm.update_spot("RELIANCE", 1220)
    pm.update_spot("DIXON", 110)
    assert len(pm.settle_breached_swings()) == 1
    assert pm.settle_breached_swings() == []


def test_manual_remove_books_once_at_fill_price(pm):
    assert pm.remove_stock("RELIANCE", exit_price=1230)
    assert pm.remove_stock("RELIANCE") is False
    [row] = pm.get_realized_swing_trades(today())
    assert (row["exit_price"], row["exit_source"], row["asset_type"]) == (1230, "MANUAL_REMOVE", "HEAVYWEIGHT")


def test_manual_remove_rolls_back_if_booking_fails(pm):
    with pm._get_connection() as c:
        c.execute("DROP TABLE swing_realized_trades")
        c.commit()
    with pytest.raises(Exception):
        pm.remove_stock("RELIANCE")
    assert [h["ticker"] for h in pm.get_heavyweights()] == ["RELIANCE"]


def test_exit_aging_cleared(pm):
    sd = [{"ticker": "RELIANCE", "action_directive": "EXIT"}]
    exit_aging.update(sd, None, today())
    pm.remove_stock("RELIANCE")
    assert exit_aging.first_seen("RELIANCE") is None
    assert pm.get_realized_swing_trades(today())[0]["directive_date"] == today()


def test_exited_pillar_stays_in_index_signal(pm):
    pm.remove_stock("RELIANCE")
    pm.update_spot("RELIANCE", 1200)
    [row] = pm.get_index_heavyweights()
    assert (row["status"], row["action"], row["current_spot"]) == ("CLOSED", "CLOSED_REMOVED", 1200)
    assert DerivativesEngine.evaluate_heavyweights_confluence([row])["top_anchor"] != "None"


def test_pillar_target_settles(pm):
    pm.update_spot("RELIANCE", 1510)
    [trade] = pm.settle_target_achieved_swings({"RELIANCE": "FULL_SETTLE"})
    assert trade["exit_source"] == "AUTO_TARGET"


@pytest.mark.parametrize("argv,trading,stale,at,allowed", [
    ([], True, False, LIVE, True),
    (["--test"], True, False, LIVE, False),
    (["--dry-run"], True, False, LIVE, False),
    ([], False, False, LIVE, False),
    ([], True, True, LIVE, False),
    ([], True, False, LIVE.replace(hour=9, minute=10), False),
    ([], True, False, LIVE.replace(hour=16), False),
])
def test_gate(argv, trading, stale, at, allowed):
    assert exit_settlement.gate(argv, trading, stale, at) is allowed


def test_kill_switch(monkeypatch):
    monkeypatch.setenv("SUTRANA_AUTO_SETTLE_EXITS", "false")
    assert exit_settlement.gate([], True, False, LIVE) is False


def test_one_push_per_booking(pm):
    pm.remove_stock("RELIANCE")
    mdr = MagicMock()
    exit_settlement.announce(mdr, pm.get_realized_swing_trades(today())[0])
    assert mdr.dispatch_native_alert.call_count == 1
    assert "Local ledger only" in mdr.dispatch_native_alert.call_args[0][0]


def test_report_rows_and_pending_line(pm):
    pm.remove_stock("RELIANCE", exit_price=1230)
    md = closed_today_md({"realized_swings": pm.get_realized_swing_trades(today()),
                          "exit_aging": {"DIXON": {"directive": "EXIT", "day": 3}}})
    assert "| RELIANCE | Pillar |" in md and "MANUAL_REMOVE" in md
    assert "remove --ticker DIXON --price" in md


def test_old_ledger_gains_columns(tmp_path):
    path = str(tmp_path / "old.db")
    book = PortfolioManager(db_path=path)
    with book._get_connection() as c:
        for col in ("asset_type", "exit_source", "directive_date"):
            c.execute(f"ALTER TABLE swing_realized_trades DROP COLUMN {col}")
        c.commit()
    book = PortfolioManager(db_path=path)
    with book._get_connection() as c:
        cols = {r[1] for r in c.execute("PRAGMA table_info(swing_realized_trades)")}
    assert {"asset_type", "exit_source", "directive_date"} <= cols
