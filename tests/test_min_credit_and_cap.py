"""Minimum credit for new legs, and a gate roll blocked by the daily cap."""
import os
import sys
from datetime import timedelta
from unittest.mock import MagicMock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import kite_mcp_server as kms
from ist_clock import now_ist
from portfolio_manager import PortfolioManager

EXP = (now_ist().date() + timedelta(days=2)).isoformat()


def _roll(tmp_path, monkeypatch, quote, **kw):
    pm = PortfolioManager(db_path=str(tmp_path / "p.db"))
    monkeypatch.setattr(kms, "query_kite_remote_mcp", lambda ids, **k: {i: 40.0 for i in ids})
    pm.rebalance_or_roll_strangle(25300.0, 63000.0, underlying="NIFTY", option_types=["CE"], target_expiry=EXP)
    before = [l for l in pm.get_options_legs() if l["underlying"] == "NIFTY" and l["option_type"] == "CE"]
    monkeypatch.setattr(kms, "query_kite_remote_mcp", lambda ids, **k: {i: quote for i in ids})
    pm.rebalance_or_roll_strangle(25500.0, 63000.0, target_expiry=EXP, **kw)
    after = [l for l in pm.get_options_legs() if l["underlying"] == "NIFTY" and l["option_type"] == "CE"]
    return before, after


def test_thin_single_wing_roll_closes_without_reopening(tmp_path, monkeypatch):
    before, after = _roll(tmp_path, monkeypatch, 8.0, underlying="NIFTY", option_types=["CE"])
    assert before and not after


def test_thin_full_recentre_leaves_existing_leg(tmp_path, monkeypatch):
    before, after = _roll(tmp_path, monkeypatch, 8.0)
    assert [l["name"] for l in after] == [l["name"] for l in before]


def test_paying_roll_still_opens(tmp_path, monkeypatch):
    before, after = _roll(tmp_path, monkeypatch, 35.0, underlying="NIFTY", option_types=["CE"])
    assert len(after) == 1 and after[0]["name"] != before[0]["name"]


def test_same_day_expiry_blocked_after_calibration(monkeypatch):
    import portfolio_manager as p
    monkeypatch.setenv("SUTRANA_NO_SAME_DAY_LEGS", "true")
    late = now_ist().replace(hour=11, minute=0)
    monkeypatch.setattr(p, "now_ist", lambda: late)
    assert PortfolioManager.entry_block_reason(50.0, late.strftime("%Y-%m-%d"))
    assert PortfolioManager.entry_block_reason(50.0, EXP) is None


def test_gate_roll_blocked_by_cap_closes_the_leg(monkeypatch):
    import mobile_desktop_runner as mdr
    from mdr_phases import phase_options_defense_and_rolls as ph

    leg = {"name": "Nifty 25,100 PE", "underlying": "NIFTY", "option_type": "PE", "strike_price": 25100,
           "expiry_date": EXP, "entry_prem": 20.0, "prev_prem": 22.0, "curr_prem": 31.0}
    pm = MagicMock()
    pm.can_roll_wing.return_value = (False, "DAILY_ROLL_CAP")
    pm.get_options_legs.return_value = []
    monkeypatch.setattr(mdr, "portfolio", pm)
    monkeypatch.setattr(mdr, "log_telemetry", lambda *a, **k: None)
    monkeypatch.setattr(ph, "_is_live_session_window", lambda *a: True)
    monkeypatch.setattr(sys, "argv", ["run"])
    monkeypatch.setattr(ph._gate, "record", lambda d: None)
    monkeypatch.setattr(ph._gate, "decide", lambda *a, **k: {"action": "ROLL", "reason": "t", "new_strike": 24900})
    loop = MagicMock()
    loop.evaluate_reversal_confluence.return_value = (False, "")
    directives = [{"leg": "Nifty 25,100 PE", "type": "PROACTIVE_PUT_DEFENSE"}]
    ph._run_phase_options_defense_and_rolls(
        [leg], {"options_directives": directives}, {}, {}, 25150.0, 63000.0, 1.15, {}, {}, True, "live", 13.0,
        MagicMock(), loop, mcp_data={})
    pm.exit_option_leg.assert_called_once_with("Nifty 25,100 PE")
    pm.rebalance_or_roll_strangle.assert_not_called()
    assert directives[0]["recommendation"].startswith("EXIT")
