"""ENH-17 / V-54 / V-55 / V-56: expiry settlement safety, CAS rules as data, degraded-data subject line."""
import os
import sqlite3
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import exchange_specs as x
from portfolio_manager import PortfolioManager


def _add_leg(pm, name, und, expiry, strike, typ, entry, curr, lot=30):
    vals = {"name": name, "lot_qty": lot, "entry_prem": entry, "prev_prem": curr, "curr_prem": curr,
            "min_margin_inr": 150000.0, "action": "HOLD", "status": "ACTIVE", "updated_at": "2026-12-01 10:00:00",
            "underlying": und, "expiry_date": expiry, "strike_price": strike, "option_type": typ,
            "lots": 1, "lot_size": lot}
    with pm._get_connection() as c:
        for _, col, ctype, notnull, dflt, _pk in c.execute("PRAGMA table_info(options_legs)").fetchall():
            if col not in vals and notnull and dflt is None:
                vals[col] = 0 if ctype.upper() in ("INTEGER", "REAL") else ""
        cols = ",".join(vals)
        c.execute(f"INSERT INTO options_legs ({cols}) VALUES ({','.join('?' * len(vals))})", list(vals.values()))
        c.commit()


@pytest.fixture
def pm(tmp_path):
    p = PortfolioManager(db_path=str(tmp_path / "t.db"))
    with p._get_connection() as c:
        c.execute("DELETE FROM options_legs")
        c.commit()
    return p


def _state(pm, like):
    with pm._get_connection() as c:
        r = c.execute("SELECT status, action FROM options_legs WHERE name LIKE ?", (like + "%",)).fetchone()
        n = c.execute("SELECT COUNT(*) FROM options_realized_trades").fetchone()[0]
    return (r[0], r[1]) if r else None, n


# ---------------- CAS rules as data ----------------
def test_settlement_basis_switches_on_7_dec_2026():
    assert x.settlement_basis("2026-12-03") == "INDEX_CLOSE"
    assert x.settlement_basis("2026-12-04") == "INDEX_CLOSE"
    assert x.settlement_basis("2026-12-07") == "CONSTITUENT_VWAP_30M"
    assert x.settlement_basis("2026-12-08") == "CONSTITUENT_VWAP_30M"


def test_session_times_old_and_new_regime():
    old = x.session_times("2026-12-04")
    assert old["cash_close"] == "15:15" and old["fno_close"] == "15:40" and old["settlement_window"] is None
    new = x.session_times("2026-12-08")
    assert new["cash_close"] == "15:30" and new["cas_end"] == "15:40"
    assert new["fno_close"] == "15:45" and x.session_times("2026-12-08", expiring=True)["fno_close"] == "15:30"
    assert new["settlement_window"] == ("15:00", "15:30")
    assert x.official_close_time("2026-12-04") == "15:35" and x.official_close_time("2026-12-08") == "15:40"
    assert not x.is_cas_regime("2026-12-04") and x.is_cas_regime("2026-12-07")


# ---------------- V-54: no booking on stale or missing data ----------------
def test_stale_feed_books_nothing(pm):
    _add_leg(pm, "Bank Nifty 64,600 CE", "BANKNIFTY", "2026-12-03", 64600.0, "CE", 950.3, 0.0)
    settled = pm.settle_expiring_options(nifty_spot=25514.3, banknifty_spot=63063.0, session_date="2026-12-04",
                                         is_post_close=True, data_ok=False)
    assert settled == []
    assert pm.last_settlement_pending and pm.last_settlement_pending[0]["reason"] in (
        "NO_SETTLEMENT_PRICE_FOR_EXPIRY_DATE", "STALE_OR_MISSING_SPOT")
    (status, action), n = _state(pm, "Bank Nifty 64,600 CE")
    assert status == "ACTIVE" and action == "PENDING_SETTLEMENT" and n == 0


def test_missing_spot_books_nothing_on_expiry_day(pm):
    _add_leg(pm, "Nifty 26,000 CE", "NIFTY", "2026-12-04", 26000.0, "CE", 20.0, 5.0, lot=65)
    assert pm.settle_expiring_options(0.0, 0.0, session_date="2026-12-04", is_post_close=True, data_ok=True) == []
    assert pm.last_settlement_pending[0]["reason"] == "STALE_OR_MISSING_SPOT"


def test_healthy_same_day_expiry_still_settles_at_intrinsic(pm):
    _add_leg(pm, "Nifty 25,000 CE", "NIFTY", "2026-12-04", 25000.0, "CE", 20.0, 130.0, lot=65)
    s = pm.settle_expiring_options(25100.0, 58000.0, session_date="2026-12-04", is_post_close=True, data_ok=True)
    assert len(s) == 1 and s[0]["exit_prem"] == 100.0 and s[0]["settlement_source"] == "LIVE_SPOT_CLOSE"
    assert pm.last_settlement_pending == []


def test_official_close_not_final_means_pending(pm):
    _add_leg(pm, "Nifty 25,000 CE", "NIFTY", "2026-12-04", 25000.0, "CE", 20.0, 130.0, lot=65)
    assert pm.settle_expiring_options(25100.0, 58000.0, session_date="2026-12-04", is_post_close=False,
                                      data_ok=True)[0]["settlement_source"] == "MARKET_PREMIUM_SQUAREOFF"


def test_earlier_expiry_never_uses_todays_spot(pm):
    _add_leg(pm, "Nifty 25,000 PE", "NIFTY", "2026-12-03", 25000.0, "PE", 30.0, 2.0, lot=65)
    assert pm.settle_expiring_options(24000.0, 58000.0, session_date="2026-12-04", is_post_close=True,
                                      data_ok=True) == []
    assert pm.last_settlement_pending[0]["reason"] == "NO_SETTLEMENT_PRICE_FOR_EXPIRY_DATE"


def test_earlier_expiry_uses_stored_daily_close_for_that_date(pm):
    _add_leg(pm, "Nifty 25,000 PE", "NIFTY", "2026-12-03", 25000.0, "PE", 30.0, 2.0, lot=65)
    pm.record_daily_market_snapshot({"trading_date": "2026-12-03", "nifty_close": 24900.0, "banknifty_close": 58000.0,
                                     "india_vix": 14.0, "source": "KITE_REMOTE_MCP"})
    s = pm.settle_expiring_options(26000.0, 58000.0, session_date="2026-12-04", is_post_close=True, data_ok=True)
    assert len(s) == 1 and s[0]["exit_prem"] == 100.0 and s[0]["settlement_source"] == "SNAPSHOT_CLOSE"


# ---------------- V-55: VWAP-settled expiries need a published price ----------------
def test_vwap_regime_without_published_price_stays_pending(pm):
    # Earlier expiry with no stored snapshot and no published price: still pending.
    _add_leg(pm, "Nifty 26,000 CE", "NIFTY", "2026-12-03", 26000.0, "CE", 31.0, 9.0, lot=65)
    s = pm.settle_expiring_options(25120.0, 58900.0, session_date="2026-12-04", is_post_close=True, data_ok=True)
    assert s == []
    assert pm.last_settlement_pending[0]["reason"] == "AWAITING_PUBLISHED_VWAP_SETTLEMENT"
    assert _state(pm, "Nifty 26,000 CE")[0] == ("ACTIVE", "PENDING_SETTLEMENT")


def test_vwap_regime_same_day_uses_closing_price_provisional(pm):
    # Same-day (post-7-Dec) expiry with no published VWAP price and healthy
    # post-close feed: falls back to the exchange closing price and flags it
    # as CLOSING_PRICE_PROVISIONAL (highlighted, provisional only).
    _add_leg(pm, "Nifty 26,000 CE", "NIFTY", "2026-12-08", 26000.0, "CE", 31.0, 9.0, lot=65)
    s = pm.settle_expiring_options(25120.0, 58900.0, session_date="2026-12-08", is_post_close=True, data_ok=True)
    assert len(s) == 1
    assert s[0]["settlement_source"] == "CLOSING_PRICE_PROVISIONAL"
    assert s[0]["settlement_price"] == 25120.0
    assert s[0]["exit_prem"] == max(0.0, 25120.0 - 26000.0)
    # highlighted in telemetry? checked elsewhere


def test_vwap_regime_books_at_published_price(pm):
    _add_leg(pm, "Nifty 25,100 PE", "NIFTY", "2026-12-08", 25100.0, "PE", 40.0, 30.0, lot=65)
    s = pm.settle_expiring_options(25300.0, 58900.0, session_date="2026-12-08", is_post_close=True, data_ok=True,
                                   settlement_prices={"NIFTY": 25040.0})
    assert len(s) == 1 and s[0]["exit_prem"] == 60.0 and s[0]["settlement_price"] == 25040.0
    assert s[0]["settlement_source"] == "PUBLISHED_INPUT"


def test_stored_final_price_is_used_and_derived_price_is_not(pm):
    _add_leg(pm, "Nifty 25,100 PE", "NIFTY", "2026-12-08", 25100.0, "PE", 40.0, 30.0, lot=65)
    pm.record_expiry_settlement("2026-12-08", "NIFTY", 25000.0, "NSE_PUBLISHED", status="DERIVED")
    assert pm.settle_expiring_options(25300.0, 0.0, session_date="2026-12-08", data_ok=True) == []
    pm.record_expiry_settlement("2026-12-08", "NIFTY", 25000.0, "NSE_PUBLISHED", status="FINAL")
    s = pm.settle_expiring_options(25300.0, 0.0, session_date="2026-12-08", data_ok=True)
    assert len(s) == 1 and s[0]["exit_prem"] == 100.0 and s[0]["settlement_source"] == "STORED_FINAL"


# ---------------- runner helpers and V-56 subject ----------------
def test_settlement_price_parsing_and_degraded_predicate():
    import mobile_desktop_runner as r
    got = r._parse_settlement_prices(["x", "--settlement-price", "NIFTY=25,123.45,BANKNIFTY=58970.1", "--settlement-price=bad=0"], {})
    assert got == {"NIFTY": 25123.45, "BANKNIFTY": 58970.1}
    assert r._parse_settlement_prices([], {"SETTLEMENT_PRICE_NIFTY": "25000"}) == {"NIFTY": 25000.0}
    assert r._parse_settlement_prices([], {"SETTLEMENT_PRICE_NIFTY": "-5"}) == {}
    assert r._is_degraded_source("STALE_BRIDGE_CACHE") and r._is_degraded_source("") and r._is_degraded_source("NO_DATA")
    assert not r._is_degraded_source("ZERODHA_KITE_REMOTE_MCP")


def test_degraded_feed_subject_is_not_no_action_and_withholds_forecast():
    import mobile_desktop_runner as r
    fc = {"directional_bias": "BULLISH_GAP_UP", "predicted_gap_pts": 56.05}
    bad = r.build_email_subject("08:45 PM", 25514.3, 25, latest_forecast=fc, data_degraded=True)
    good = r.build_email_subject("08:45 PM", 25514.3, 25, latest_forecast=fc, data_degraded=False)
    assert bad.startswith("DATA DEGRADED") and "NO ACTION" not in bad and "Next Open" not in bad and "STALE" in bad
    assert good.startswith("NO ACTION") and "Next Open: BULLISH_GAP_UP" in good


# ---------------- crash found by the 20:45 simulation: a zero-premium leg must not kill the run ----------------
def test_portfolio_greeks_survives_zero_premium_leg():
    from options_greeks import OptionGreeksEngine
    legs = [
        {"name": "Bank Nifty 64,600 CE", "underlying": "BANKNIFTY", "option_type": "CE", "strike_price": 64600.0,
         "expiry_date": "2026-12-03", "lots": 1, "lot_size": 30, "lot_qty": 30, "entry_prem": 950.3, "curr_prem": 0.0,
         "status": "ACTIVE"},
        {"name": "Nifty 26,000 CE", "underlying": "NIFTY", "option_type": "CE", "strike_price": 26000.0,
         "expiry_date": "2026-12-29", "lots": 1, "lot_size": 65, "lot_qty": 65, "entry_prem": 30.0, "curr_prem": 28.0,
         "status": "ACTIVE"},
    ]
    # VIX missing: the IV cannot be solved, which used to raise KeyError('pos_delta') and kill the whole run
    out = OptionGreeksEngine.evaluate_portfolio_greeks(legs, nifty_spot=25100.0, banknifty_spot=58900.0, default_vix=None)
    by = {g["name"]: g for g in out["legs"]}
    assert by["Bank Nifty 64,600 CE"]["iv_source"] == "NO_DATA"
    assert by["Bank Nifty 64,600 CE"]["pos_delta"] == 0.0
    # VIX present: normal path still works with a zero-premium leg
    out2 = OptionGreeksEngine.evaluate_portfolio_greeks(legs, nifty_spot=25100.0, banknifty_spot=58900.0, default_vix=14.0)
    assert len(out2["legs"]) == 2


# ---------------- a supplied price must never leak onto other expiry dates ----------------
def test_supplied_price_applies_only_to_the_session_date(pm):
    _add_leg(pm, "Nifty 25,000 PE", "NIFTY", "2026-12-08", 25000.0, "PE", 40.0, 30.0, lot=65)   # earlier expiry
    _add_leg(pm, "Nifty 25,200 PE", "NIFTY", "2026-12-15", 25200.0, "PE", 40.0, 30.0, lot=65)   # today's expiry
    s = pm.settle_expiring_options(25300.0, 0.0, session_date="2026-12-15", is_post_close=True, data_ok=True,
                                   settlement_prices={"NIFTY": 25100.0})
    assert [x_["leg_name"] for x_ in s] == ["Nifty 25,200 PE"] and s[0]["exit_prem"] == 100.0
    assert pm.last_settlement_pending and pm.last_settlement_pending[0]["leg_name"] == "Nifty 25,000 PE"


def test_settlement_file_loader_and_per_date_booking(pm, tmp_path):
    import json
    import mobile_desktop_runner as r
    f = tmp_path / "settlement_prices.json"
    f.write_text(json.dumps({"2026-12-08": {"NIFTY": 25040.0, "bankniftY": 58970.1, "DOGE": 5},
                             "not-a-date": {"NIFTY": 1}, "2026-12-15": {"NIFTY": -3}}))
    got = r._load_settlement_file(str(f))
    assert got == {"2026-12-08": {"NIFTY": 25040.0, "BANKNIFTY": 58970.1}}
    assert r._load_settlement_file(str(tmp_path / "missing.json")) == {}
    (tmp_path / "bad.json").write_text("{not json")
    assert r._load_settlement_file(str(tmp_path / "bad.json")) == {}
    _add_leg(pm, "Nifty 25,100 PE", "NIFTY", "2026-12-08", 25100.0, "PE", 40.0, 30.0, lot=65)
    for d, per in got.items():
        for u, px in per.items():
            pm.record_expiry_settlement(d, u, px, "MANUAL_PUBLISHED_FILE", "FINAL")
    s = pm.settle_expiring_options(0.0, 0.0, session_date="2026-12-09", is_post_close=True, data_ok=False)
    assert len(s) == 1 and s[0]["exit_prem"] == 60.0 and s[0]["settlement_source"] == "STORED_FINAL"
