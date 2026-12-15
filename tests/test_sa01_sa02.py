"""Regression tests for SA-01 (contract identity) and SA-02 (one directive presenter). Hermetic: synthetic data only."""
import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import mobile_desktop_runner as mdr  # noqa: E402
from directive_presenter import HARVEST_TARGET_PROGRESS_PCT, present_stock_directive  # noqa: E402
from options_greeks import find_leg_greeks  # noqa: E402
from trading_automation_engine import CanonicalReportAssembler  # noqa: E402

WEEKLY = {"name": "Nifty 26,500 CE", "expiry_date": "2026-12-15", "instrument_id": "NFO:NIFTY26D1526500CE", "entered_at": "2026-12-09 09:22:00"}
MONTHLY = {"name": "Nifty 26,500 CE", "expiry_date": "2026-12-29", "instrument_id": "NFO:NIFTY26DEC26500CE", "entered_at": "2026-12-01 09:20:00"}


# ------------------------------------------------------------------ SA-01
def test_bridge_keys_stay_plain_when_unique_and_disambiguate_when_colliding():
    unique = {"A": {"name": "Nifty 25,400 PE", "expiry_date": "2026-12-15"}}
    assert mdr._option_quote_keys(unique) == {"A": "Nifty 25,400 PE"}
    keys = mdr._option_quote_keys({WEEKLY["instrument_id"]: WEEKLY, MONTHLY["instrument_id"]: MONTHLY})
    assert keys[WEEKLY["instrument_id"]] == "Nifty 26,500 CE (2026-12-15)"
    assert keys[MONTHLY["instrument_id"]] == "Nifty 26,500 CE (2026-12-29)"
    assert len(set(keys.values())) == 2  # the old name-only key made the later quote overwrite the earlier one


def test_each_contract_gets_its_own_quote_by_instrument():
    quotes = {
        "Nifty 26,500 CE (2026-12-15)": {"curr_prem": 36.0, "instrument": WEEKLY["instrument_id"]},
        "Nifty 26,500 CE (2026-12-29)": {"curr_prem": 157.0, "instrument": MONTHLY["instrument_id"]},
    }
    counts = {"Nifty 26,500 CE": 2}
    assert mdr._select_option_quote(quotes, WEEKLY, counts)["curr_prem"] == 36.0
    assert mdr._select_option_quote(quotes, MONTHLY, counts)["curr_prem"] == 157.0


def test_ambiguous_name_never_borrows_another_contracts_price():
    # legacy name-keyed quote that belongs to the MONTHLY contract
    quotes = {"Nifty 26,500 CE": {"curr_prem": 157.0, "instrument": MONTHLY["instrument_id"]}}
    assert mdr._select_option_quote(quotes, WEEKLY, {"Nifty 26,500 CE": 2}) is None
    # even when the name is unique, a quote naming a different instrument is another contract
    assert mdr._select_option_quote(quotes, WEEKLY, {"Nifty 26,500 CE": 1}) is None
    # unique name, no instrument on the quote: legacy behaviour is preserved
    assert mdr._select_option_quote({"Nifty 26,500 CE": 40.0}, WEEKLY, {"Nifty 26,500 CE": 1}) == 40.0


def test_quote_update_touches_exactly_one_row():
    con = sqlite3.connect(":memory:")
    con.execute("CREATE TABLE options_legs (name TEXT, entered_at TEXT, status TEXT, prev_prem REAL, curr_prem REAL, updated_at TEXT, curr_prem_source TEXT DEFAULT '', PRIMARY KEY (name, entered_at))")
    con.executemany("INSERT INTO options_legs (name, entered_at, status, prev_prem, curr_prem, updated_at) VALUES (?,?,?,?,?,?)", [
        (WEEKLY["name"], WEEKLY["entered_at"], "ACTIVE", 50.0, 50.0, "t0"),
        (MONTHLY["name"], MONTHLY["entered_at"], "ACTIVE", 150.0, 150.0, "t0")])
    con.execute(mdr._OPTION_QUOTE_UPDATE_SQL, (50.0, 36.0, "t1", "KITE_REMOTE_MCP", WEEKLY["name"], WEEKLY["entered_at"]))
    rows = {r[0]: r[1] for r in con.execute("SELECT entered_at, curr_prem FROM options_legs")}
    assert rows[WEEKLY["entered_at"]] == 36.0
    assert rows[MONTHLY["entered_at"]] == 150.0  # the old "WHERE name = ?" overwrote this row too


def test_find_leg_greeks_matches_contract_not_name():
    greeks = [{"name": "Nifty 26,500 CE", "expiry_date": "2026-12-15", "contract_delta": 0.10},
              {"name": "Nifty 26,500 CE", "expiry_date": "2026-12-29", "contract_delta": 0.30}]
    assert find_leg_greeks(greeks, WEEKLY)["contract_delta"] == 0.10
    assert find_leg_greeks(greeks, MONTHLY)["contract_delta"] == 0.30
    assert find_leg_greeks(greeks, {"name": "Nifty 26,500 CE"}) == {}  # ambiguous: no Greeks beats wrong Greeks
    assert find_leg_greeks(greeks[:1], {"name": "Nifty 26,500 CE"})["contract_delta"] == 0.10  # unambiguous fallback


# ------------------------------------------------------------------ SA-02
@pytest.mark.parametrize("directive,prog,label,fraction", [
    ("ENTRY", 0, "ENTER", 1.0), ("EXIT", 0, "EXIT", 1.0), ("FULL_SETTLE", 100, "EXIT", 1.0),
    ("PARTIALLY_EXIT", 73, "HARVEST 50%", 0.5), ("PARTIALLY_EXIT", 40, "PARTIAL EXIT", 0.5), ("DEFENSIVE_TRIM", 5, "TRIM", 1.0)])
def test_presenter_labels(directive, prog, label, fraction):
    p = present_stock_directive({"action_directive": directive, "target_progress_pct": prog, "cushion_pct": 1.3})
    assert p["label"] == label and p["stake_fraction"] == fraction


@pytest.mark.parametrize("directive", ["HOLD", "PARTIALLY_ACCUMULATE", "", None])
def test_presenter_ignores_non_actions(directive):
    assert present_stock_directive({"action_directive": directive}) is None


def test_harvest_boundary_is_the_single_shared_constant():
    at = present_stock_directive({"action_directive": "PARTIALLY_EXIT", "target_progress_pct": HARVEST_TARGET_PROGRESS_PCT})
    below = present_stock_directive({"action_directive": "PARTIALLY_EXIT", "target_progress_pct": HARVEST_TARGET_PROGRESS_PCT - 0.1})
    assert at["label"] == "HARVEST 50%" and below["label"] == "PARTIAL EXIT"


def _decision(ticker, directive, prog=0.0, cushion=8.0, **extra):
    d = {"ticker": ticker, "asset_type": "EQUITY", "action_directive": directive, "composite_score": 50.0, "target_progress_pct": prog,
         "cushion_pct": cushion, "current_spot": 1000.0, "rationale": "test"}
    d.update(extra)
    return d


def _report(decisions):
    return CanonicalReportAssembler.assemble_report(
        timestamp_str="11:30 AM", interval_num=10, nifty_spot=25150.0, banknifty_spot=63200.0, options_legs=[], heavyweights=[], swing_assets=[],
        macro_indicators={"india_vix": "14.2", "vix_source": "LIVE_MCP"}, stock_decisions=decisions)


def test_push_and_action_table_say_harvest_not_exit():
    md, push = _report([_decision("MARUTI", "PARTIALLY_EXIT", prog=73.0, capital_inr=100000.0)])
    assert push.startswith("ACTION: HARVEST 50% MARUTI"), push
    row = next(ln for ln in md.splitlines() if ln.startswith("| **MARUTI**") and "HARVEST 50%" in ln and "of target met" in ln)
    assert "₹50,000" in row  # half the position, not an invented ₹100,000 default
    assert "`EXIT`" not in md


def test_unknown_capital_is_shown_as_unknown_not_invented():
    md, _ = _report([_decision("MARUTI", "PARTIALLY_EXIT", prog=73.0)])
    row = next(ln for ln in md.splitlines() if ln.startswith("| **MARUTI**") and "of target met" in ln)
    assert row.rstrip().endswith("| — |") and "100,000" not in row


def test_defensive_trim_reaches_the_push_and_the_table():
    md, push = _report([_decision("BHARTIARTL", "DEFENSIVE_TRIM", cushion=1.3), _decision("TCS", "HOLD")])
    assert push.startswith("ACTION: TRIM BHARTIARTL"), push
    assert any(ln.startswith("| **BHARTIARTL**") and "`TRIM`" in ln and "+1.3% above floor" in ln for ln in md.splitlines())


def test_most_severe_action_leads_the_push():
    _, push = _report([_decision("AAA", "DEFENSIVE_TRIM", cushion=1.0), _decision("BBB", "EXIT", cushion=-1.0), _decision("CCC", "PARTIALLY_EXIT", prog=80.0)])
    assert push.startswith("ACTION: EXIT BBB"), push


def test_no_action_when_every_directive_is_a_hold():
    md, push = _report([_decision("TCS", "HOLD"), _decision("INFY", "PARTIALLY_ACCUMULATE")])
    assert push.startswith("NO ACTION") and "`NO ACTION`" in md
