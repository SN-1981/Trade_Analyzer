"""Calibration must not use up the roll cap, expiry-day harvest booking, and the stop alert."""
import os
import sys
from datetime import timedelta
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import kite_mcp_server as kms
import mobile_desktop_runner as mdr
from ist_clock import now_ist
from mdr_phases import phase_options_defense_and_rolls as ph
from portfolio_manager import PortfolioManager


def test_calibration_does_not_count_against_the_daily_roll_cap(tmp_path, monkeypatch):
    import portfolio_manager as p
    late = now_ist().replace(hour=11, minute=0)
    monkeypatch.setattr(p, "now_ist", lambda: late)  # the cap ignores closes before 09:20
    pm = PortfolioManager(db_path=str(tmp_path / "p.db"))
    exp = (now_ist().date() + timedelta(days=2)).isoformat()
    monkeypatch.setattr(kms, "query_kite_remote_mcp", lambda ids, **k: {i: 40.0 for i in ids})
    pm.rebalance_or_roll_strangle(25300.0, 63000.0, target_expiry=exp)
    pm.rebalance_or_roll_strangle(25400.0, 63300.0, target_expiry=exp)
    assert pm.can_roll_wing("NIFTY", "PE")[0] is True
    pm.rebalance_or_roll_strangle(25500.0, 63300.0, underlying="NIFTY", option_types=["PE"], target_expiry=exp)
    assert pm.can_roll_wing("NIFTY", "PE")[0] is False


@pytest.mark.parametrize("premium,books", [(9.2, True), (0.25, False)])
def test_expiry_day_harvest(monkeypatch, premium, books):
    today = mdr.get_ist_now().strftime("%Y-%m-%d")
    leg = {"name": "Bank Nifty 62,600 PE", "underlying": "BANKNIFTY", "option_type": "PE", "strike_price": 62600,
           "expiry_date": today, "entry_prem": 30.0, "curr_prem": premium}
    pm = MagicMock()
    pm.can_roll_wing.return_value = (False, "DAILY_ROLL_CAP")
    pm.get_options_legs.return_value = []
    pm.roll_profitable_put_wing.return_value = None
    monkeypatch.setattr(mdr, "portfolio", pm)
    monkeypatch.setattr(mdr, "log_telemetry", lambda *a, **k: None)
    monkeypatch.setattr(ph, "_is_live_session_window", lambda *a: True)
    monkeypatch.setattr(sys, "argv", ["run"])
    ph._run_phase_options_defense_and_rolls(
        [leg], {"options_directives": []}, {}, {}, 25200.0, 63000.0, 1.15, {}, {}, True, "live", 13.0,
        MagicMock(), MagicMock(), mcp_data={})
    assert pm.exit_option_leg.called is books


def test_stop_alert_only_in_market_hours(monkeypatch):
    import trading_automation_engine as tae
    sent = []
    monkeypatch.setattr(tae, "dispatch_native_alert", lambda text, title="": sent.append(title))
    monday = now_ist().replace(year=2027, month=1, day=4, minute=0)
    monkeypatch.setattr(mdr, "get_ist_now", lambda: monday.replace(hour=11))
    assert mdr._alert_if_stopped_in_market_hours("test") is True
    monkeypatch.setattr(mdr, "get_ist_now", lambda: monday.replace(hour=17))
    assert mdr._alert_if_stopped_in_market_hours("test") is False
    assert sent == ["SuTrAna STOPPED"]
