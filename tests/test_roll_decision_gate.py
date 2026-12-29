"""Tests for the derivative-data roll gate, the exit path and the share Exit row."""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import roll_decision_gate as gate
from ist_clock import now_ist

EXP = "2099-01-27"


@pytest.fixture(autouse=True)
def _log_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("SUTRANA_ROLL_GATE_LOG_DIR", str(tmp_path))


def _chain(ce_oi_change=0, ce_ltp=20.0):
    rows = []
    for k in range(24900, 25901, 50):
        ltp = ce_ltp if k == 25450 else max(2.0, 20.0 - (k - 25450) * 0.04)
        rows.append({"strike": k, "expiry": EXP, "ce_oi": 100000, "ce_change_oi": ce_oi_change if k == 25450 else 0,
                     "ce_ltp": ltp, "pe_oi": 100000, "pe_change_oi": 0, "pe_ltp": 10.0})
    return rows


def _leg(prev=15.0):
    return {"option_type": "CE", "strike_price": 25450, "expiry_date": EXP, "prev_prem": prev}


def _run(chain, spot=25290, delta=0.2, emergency=False, stamp=None, leg=None, dte=2):
    return gate.decide(leg or _leg(), spot, chain, stamp or now_ist().isoformat(), dte, delta, emergency, 0.13, "k")


def test_missing_chain_falls_back_to_old_rules():
    assert _run([])["action"] == "LEGACY"


def test_stale_chain_falls_back():
    assert _run(_chain(), stamp="2000-01-01T10:00:00")["action"] == "LEGACY"


def test_fresh_writing_holds():
    d = _run(_chain(ce_oi_change=5000, ce_ltp=12.0))
    assert d["flow"] == "WRITING" and d["action"] == "HOLD"


def test_short_covering_needs_two_readings():
    first = _run(_chain(ce_oi_change=-5000, ce_ltp=20.0), stamp=now_ist().isoformat())
    assert first["action"] == "HOLD" and first["streak"] == 1
    gate.record(first)
    second = _run(_chain(ce_oi_change=-5000, ce_ltp=26.0), stamp=now_ist().replace(microsecond=1).isoformat())
    assert second["streak"] == 2 and second["action"] in ("ROLL", "EXIT")


def test_same_snapshot_is_not_counted_twice():
    stamp = now_ist().isoformat()
    gate.record(_run(_chain(ce_oi_change=-5000), stamp=stamp))
    again = _run(_chain(ce_oi_change=-5000), stamp=stamp)
    assert again["streak"] == 1 and again["action"] == "HOLD"


def test_emergency_rolls_to_further_low_delta_strike():
    d = _run(_chain(ce_ltp=60.0), spot=25440, delta=0.48, emergency=True)
    assert d["action"] == "ROLL" and d["new_strike"] > 25450 and d["new_prem"] >= gate.MIN_CREDIT


def test_emergency_exits_when_no_strike_pays():
    rows = _chain(ce_ltp=60.0)
    for r in rows:
        if r["strike"] != 25450:
            r["ce_ltp"] = 2.0
    assert _run(rows, spot=25440, delta=0.48, emergency=True)["action"] == "EXIT"


def test_exit_option_leg_books_and_archives(tmp_path):
    from portfolio_manager import PortfolioManager
    pm = PortfolioManager(db_path=str(tmp_path / "p.db"))
    name = "Nifty 25,450 CE"
    with pm._get_connection() as c:
        cols = {r[1]: (r[2], r[3], r[4]) for r in c.execute("PRAGMA table_info(options_legs)")}
        vals = {k: (0 if t.upper() in ("INTEGER", "REAL") else "") for k, (t, nn, d) in cols.items()
                if nn and d is None}
        vals.update(name=name, underlying="NIFTY", option_type="CE", strike_price=25450, lot_qty=65,
                    entry_prem=15.0, curr_prem=24.0, expiry_date=EXP, status="ACTIVE")
        vals = {k: v for k, v in vals.items() if k in cols}
        c.execute(f"INSERT INTO options_legs ({','.join(vals)}) VALUES ({','.join('?' * len(vals))})",
                  list(vals.values()))
        c.commit()
    assert pm.exit_option_leg(name) is True
    assert name not in [l["name"] for l in pm.get_options_legs()]
    assert pm.exit_option_leg(name) is False


def test_share_exit_call_reaches_the_action_table():
    import report_priority_layer as rpl
    holding = {"t": "RELIANCE", "g": "Pillar", "dirv": "EXIT", "led": "HOLD", "cush": -2.2, "prog": 0.0,
               "net": 0.0, "score": -20.0, "bucket": ""}
    D = {"act": [["RELIANCE", "EXIT"]], "floor": {}, "opt": [], "dirs": [], "paper": [], "vixp": 0, "vix": 0, "T": "", "theta": 0, "theta_prev": 0, "net": 0, "of": 0, "n": 0}
    queue, _ = rpl.build_actions(D, None, [holding])
    assert queue[0][1] == "Exit" and queue[0][2] == "RELIANCE"


def test_phase_hold_overrides_premium_stop_and_exit_closes(monkeypatch):
    """The live phase obeys the gate: HOLD leaves the book alone, EXIT closes without rolling."""
    from unittest.mock import MagicMock
    import mobile_desktop_runner as mdr
    from mdr_phases import phase_options_defense_and_rolls as ph

    leg = {"name": "Nifty 25,450 CE", "underlying": "NIFTY", "option_type": "CE", "strike_price": 25450,
           "expiry_date": EXP, "entry_prem": 10.0, "prev_prem": 15.0, "curr_prem": 16.0}
    pm = MagicMock()
    pm.can_roll_wing.return_value = (True, "ok")
    pm.get_options_legs.return_value = []
    monkeypatch.setattr(mdr, "portfolio", pm)
    monkeypatch.setattr(mdr, "log_telemetry", lambda *a, **k: None)
    monkeypatch.setattr(ph, "_is_live_session_window", lambda *a: True)
    monkeypatch.setattr(sys, "argv", ["run"])
    loop = MagicMock()
    loop.evaluate_reversal_confluence.return_value = (False, "")

    for action in ("HOLD", "EXIT"):
        monkeypatch.setattr(ph._gate, "decide", lambda *a, **k: {"action": action, "reason": "t", "new_strike": None})
        pm.reset_mock()
        ph._run_phase_options_defense_and_rolls(
            [dict(leg)], {"options_directives": []}, {}, {}, 25290.0, 63000.0, 1.15, {}, {}, True, "live", 13.0,
            MagicMock(), loop, mcp_data={})
        pm.rebalance_or_roll_strangle.assert_not_called()
        assert pm.exit_option_leg.called is (action == "EXIT")


def test_phase_reads_chain_from_bridge_when_spot_feed_has_none(monkeypatch):
    """A Kite spot result carries no chain; the gate must still see the bridge's chain."""
    from unittest.mock import MagicMock
    import kite_mcp_server as kms
    import mobile_desktop_runner as mdr
    from mdr_phases import phase_options_defense_and_rolls as ph

    leg = {"name": "Nifty 25,450 CE", "underlying": "NIFTY", "option_type": "CE", "strike_price": 25450,
           "expiry_date": EXP, "entry_prem": 10.0, "prev_prem": 15.0, "curr_prem": 16.0}
    from datetime import timedelta
    exp = (now_ist().date() + timedelta(days=2)).isoformat()
    leg["expiry_date"] = exp
    rows = [dict(r, expiry=exp) for r in _chain(ce_oi_change=5000, ce_ltp=12.0)]
    seen = []
    monkeypatch.setattr(kms, "read_mcp_bridge_data", lambda *a, **k: {
        "option_chain": rows,
        "section_timestamps": {"option_chain": now_ist().isoformat()}})
    monkeypatch.setattr(mdr, "portfolio", MagicMock())
    monkeypatch.setattr(mdr, "log_telemetry", lambda tag, msg, **k: seen.append((tag, msg)))
    monkeypatch.setattr(ph, "_is_live_session_window", lambda *a: True)
    monkeypatch.setattr(sys, "argv", ["run"])
    loop = MagicMock()
    loop.evaluate_reversal_confluence.return_value = (False, "")
    ph._run_phase_options_defense_and_rolls(
        [leg], {"options_directives": []}, {}, {}, 25290.0, 63000.0, 1.15, {}, {}, True, "live", 13.0,
        MagicMock(), loop, mcp_data={"nifty_50": 25290.0})
    assert any(tag == "ROLL_GATE" and "HOLD" in msg for tag, msg in seen), seen
