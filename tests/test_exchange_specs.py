"""Tests for exchange_specs (TODO-V02 lot sizes, TODO-V03 expiry rules). Pure, no DB, no network."""
import os
import sys
from datetime import date
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import exchange_specs as x


# ---- V-02: lot sizes (by contract expiry) ----
@pytest.mark.parametrize("und,exp,lot", [
    ("NIFTY", "2025-12-23", 75),      # last weekly with the old lot
    ("NIFTY", "2025-12-30", 75),      # last monthly with the old lot
    ("NIFTY", "2026-01-06", 65),      # first weekly with the new lot
    ("NIFTY", "2026-12-08", 65),
    ("BANKNIFTY", "2025-08-26", 35),
    ("BANKNIFTY", "2025-12-30", 35),
    ("BANKNIFTY", "2026-01-27", 30),
    ("BANKNIFTY", "2026-12-29", 30),
    ("Bank Nifty", "2026-12-29", 30),  # alias handling
])
def test_lot_sizes(und, exp, lot):
    assert x.lot_size(und, exp) == lot


def test_lot_size_before_supported_history_fails_loudly():
    with pytest.raises(ValueError):
        x.lot_size("NIFTY", "2024-06-27")


def test_unknown_underlying_rejected():
    with pytest.raises(ValueError):
        x.lot_size("DOGE", "2026-12-08")


# ---- V-03: expiry rules ----
def test_nifty_weekly_december_2026_are_tuesdays():
    got = x.upcoming_expiries("NIFTY", "2026-12-01", 5, "weekly")
    assert got == [date(2026, 12, 1), date(2026, 12, 8), date(2026, 12, 15),
                   date(2026, 12, 22), date(2026, 12, 29)]


def test_expiry_day_itself_counts_as_unexpired():
    assert x.next_expiry("NIFTY", "2026-12-08", "weekly") == date(2026, 12, 8)
    assert x.next_expiry("NIFTY", "2026-12-09", "weekly") == date(2026, 12, 15)


def test_thursday_is_not_a_nifty_expiry_any_more():
    # 2026-12-03 and 2026-11-26 are Thursdays (these were present in the stored legs)
    assert not x.is_valid_expiry("NIFTY", "2026-12-03")
    assert not x.is_valid_expiry("BANKNIFTY", "2026-12-03")
    assert not x.is_valid_expiry("NIFTY", "2026-11-26")


def test_valid_expiries_accepted():
    assert x.is_valid_expiry("NIFTY", "2026-12-08")
    assert x.is_valid_expiry("NIFTY", "2026-12-01")
    assert x.is_valid_expiry("BANKNIFTY", "2026-12-29")     # last Tuesday


def test_banknifty_has_no_weekly_and_only_last_tuesday_is_valid():
    with pytest.raises(ValueError):
        x.next_expiry("BANKNIFTY", "2026-12-01", "weekly")
    assert not x.is_valid_expiry("BANKNIFTY", "2026-12-08")  # a Tuesday but not the last one
    assert x.next_expiry("BANKNIFTY", "2026-12-01", "monthly") == date(2026, 12, 29)


def test_monthly_is_last_tuesday():
    assert x.monthly_expiry(2026, 11) == date(2026, 11, 24)
    assert x.monthly_expiry(2026, 12) == date(2026, 12, 29)


def test_holiday_rolls_back_to_previous_trading_day():
    assert x.monthly_expiry(2026, 12, {"2026-12-29"}) == date(2026, 12, 28)
    # weekly: holiday on Tue 2026-12-08 -> Monday 2026-12-07
    assert x.next_expiry("NIFTY", "2026-12-02", "weekly", {"2026-12-08"}) == date(2026, 12, 7)
    assert x.is_valid_expiry("NIFTY", "2026-12-07", {"2026-12-08"})


def test_pre_switch_dates_use_thursday():
    assert x.next_expiry("NIFTY", "2025-08-25", "weekly") == date(2025, 8, 28)
    assert x.next_expiry("NIFTY", "2025-09-02", "weekly") == date(2025, 9, 2)


def test_year_rollover_monthly():
    assert x.next_expiry("NIFTY", "2026-12-30", "monthly") == date(2027, 1, 26)
