"""SA-34 extracted seam: phase_mark_options."""
from datetime import datetime
import os
from typing import Any, Dict, List


def _run_phase_mark_options(
    nifty_spot: float,
    banknifty_spot: float,
    mcp_data: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """V-28 (Phase 2B: Mark Options & Expiry): Marks active option legs and settles expiring contracts."""
    import mobile_desktop_runner as _mdr
    _ist_now = _mdr.get_ist_now()
    _now_hhmm = _ist_now.hour * 60 + _ist_now.minute
    mcp_options = mcp_data.get("options_data", {})
    import sqlite3 as _sqlite3
    import db_backup
    _db_path = getattr(_mdr.portfolio, "db_path", None) or os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "_mdr.portfolio.db"
    )
    try:
        from options_greeks import OptionGreeksEngine
    except ImportError:
        OptionGreeksEngine = None

    if _now_hhmm < (9 * 60 + 15):
        _mdr.log_telemetry(
            "OPTIONS_LIVE_QUOTE",
            f"Pre-open session ({_ist_now.strftime('%H:%M')} IST < 09:15). Options MTM skipped — displaying prior-session official close premiums. Live mark-to-market begins at 09:15 AM.",
            level="INFO",
        )
    else:
        try:
            with db_backup.connect(_db_path) as _conn:
                _conn.row_factory = _sqlite3.Row
                _now_str = _ist_now.strftime("%Y-%m-%d %H:%M:%S")
                active_rows = [dict(r) for r in _conn.execute("SELECT * FROM options_legs WHERE status = 'ACTIVE'").fetchall()]
                missing_legs, updated_count = [], 0
                _name_counts: Dict[str, int] = {}
                for _r in active_rows:
                    _name_counts[_r.get("name", "")] = _name_counts.get(_r.get("name", ""), 0) + 1
                for leg in active_rows:
                    l_name, l_inst = leg.get("name", ""), leg.get("instrument_id", "")
                    found_quote = _mdr._select_option_quote(mcp_options, leg, _name_counts)
                    if found_quote is not None:
                        c_prem = found_quote.get("curr_prem") if isinstance(found_quote, dict) else float(found_quote)
                        p_prem = found_quote.get("prev_prem", leg.get("curr_prem", c_prem)) if isinstance(found_quote, dict) else leg.get("curr_prem", c_prem)
                        if c_prem is not None:
                            # SA-09: a bridge quote tagged BLACK_SCHOLES_THEORETICAL is a
                            # modelled premium (secondary-index fallback) -- persist THAT
                            # tag, never dress it up as a live Kite quote.
                            _qsrc = str(found_quote.get("source") or _mdr.QUOTE_SOURCE_BRIDGE) if isinstance(found_quote, dict) else _mdr.QUOTE_SOURCE_BRIDGE
                            _conn.execute(_mdr._OPTION_QUOTE_UPDATE_SQL, (float(p_prem), float(c_prem), _now_str, _qsrc, l_name, leg.get("entered_at", "")))
                            updated_count += 1
                    else:
                        missing_legs.append(leg)

                bsm_fallback_legs = []
                if missing_legs:
                    inst_list = [leg.get("instrument_id") for leg in missing_legs if leg.get("instrument_id")]
                    direct_quotes = {}
                    if inst_list:
                        try:
                            direct_quotes = _mdr.query_kite_remote_mcp(inst_list, timeout=6)
                        except (OSError, ValueError, RuntimeError):
                            direct_quotes = {}
                    for leg in missing_legs:
                        l_name, l_inst = leg.get("name", ""), leg.get("instrument_id", "")
                        c_prem = direct_quotes.get(l_inst) if l_inst else None
                        if c_prem is not None:
                            p_prem = float(leg.get("curr_prem") or c_prem)
                            _conn.execute(_mdr._OPTION_QUOTE_UPDATE_SQL, (p_prem, float(c_prem), _now_str, _mdr.QUOTE_SOURCE_DIRECT, l_name, leg.get("entered_at", "")))
                            updated_count += 1
                        elif OptionGreeksEngine is not None:
                            u_spot = banknifty_spot if "BANK" in str(leg.get("underlying", "")).upper() else nifty_spot
                            stk, opt_t = float(leg.get("strike_price", 0.0)), str(leg.get("option_type", "CE")).upper()
                            exp_s = str(leg.get("expiry_date") or "")[:10]
                            try:
                                days = max(0.5, (datetime.strptime(exp_s, "%Y-%m-%d").date() - _ist_now.date()).days)
                            except ValueError:
                                days = 5.0
                            bs_prem = round(OptionGreeksEngine.black_scholes_price(u_spot, stk, days / 365.0, 0.07, 0.14, opt_t), 2)
                            p_prem = float(leg.get("curr_prem") or bs_prem)
                            # SA-09: theoretical premium — persist the provenance tag on
                            # the leg row itself (in addition to the WARN log below).
                            _conn.execute(_mdr._OPTION_QUOTE_UPDATE_SQL, (p_prem, float(bs_prem), _now_str, _mdr.QUOTE_SOURCE_THEORETICAL, l_name, leg.get("entered_at", "")))
                            updated_count += 1
                            bsm_fallback_legs.append(l_name)
                _conn.commit()
                if bsm_fallback_legs:
                    _mdr.log_telemetry("BSM_FALLBACK_WARNING", f"Live Kite quote failed for {len(bsm_fallback_legs)} leg(s) ({', '.join(bsm_fallback_legs)}) — using Black-Scholes-Merton (BSM) theoretical estimate.", level="WARN")
                _mdr.log_telemetry("OPTIONS_LIVE_QUOTE", f"Updated {updated_count} active option legs ({len(bsm_fallback_legs)} via BSM fallback).", level="INFO")
        except (OSError, ValueError, TypeError, _sqlite3.Error) as _oe:
            _mdr.log_telemetry("OPTIONS_LIVE_QUOTE", f"Could not update option premiums: {_oe}", level="WARN")

    options_legs = _mdr.portfolio.get_options_legs()
    _today_iso = _ist_now.strftime("%Y-%m-%d")
    from exchange_specs import (
        official_close_time as _official_close_time,
        session_times as _session_times,
        is_cas_regime as _is_cas_regime,
    )
    _exp_specs = _session_times(_today_iso, expiring=True)
    _fno_exp_close = str(_exp_specs.get("fno_close") or "15:30")
    _fno_exp_min = int(_fno_exp_close[:2]) * 60 + int(_fno_exp_close[3:5])
    _expiring_now = [l for l in options_legs if str(l.get("expiry_date") or "")[:10] < _today_iso or (str(l.get("expiry_date") or "")[:10] == _today_iso and _now_hhmm >= _fno_exp_min)]
    if _expiring_now:
        try:
            for _d, _per in _mdr._load_settlement_file().items():
                for _u, _px in _per.items():
                    _mdr.portfolio.record_expiry_settlement(_d, _u, _px, 'MANUAL_PUBLISHED_FILE', 'FINAL')
            _oc = _official_close_time(_today_iso)
            _oc_min = int(_oc[:2]) * 60 + int(_oc[3:5])
            _settled = _mdr.portfolio.settle_expiring_options(
                nifty_spot=nifty_spot, banknifty_spot=banknifty_spot, session_date=_today_iso,
                is_post_close=(_now_hhmm >= _oc_min or any(str(l.get("expiry_date") or "")[:10] < _today_iso for l in _expiring_now)),
                settlement_prices=_mdr._parse_settlement_prices(),
                data_ok=not _mdr._is_degraded_source(mcp_data.get("source")),
            )
            for _p in getattr(_mdr.portfolio, "last_settlement_pending", []) or []:
                _mdr.log_telemetry(
                    "EXPIRY_SETTLEMENT_PENDING",
                    f"{_p['leg_name']} (expiry {_p['expiry_date']}) NOT booked: {_p['reason']}. Supply the published final settlement price with --settlement-price {_p['underlying']}=<value>.",
                    level="WARN",
                )
                _mdr.dispatch_native_alert(f"Settlement pending: {_p['leg_name']} ({_p['reason']})", title="SUTRANA SETTLEMENT")
            for _s in _settled:
                if _s.get("settlement_source") == "CLOSING_PRICE_PROVISIONAL":
                    _mdr.log_telemetry("EXPIRY_SETTLEMENT_WARN", f"Provisional settlement price used for {_s['leg_name']}: {_s['settlement_price']} (closing price, not VWAP settlement), flagged CLOSING_PRICE_PROVISIONAL", level="WARN")
                else:
                    _mdr.log_telemetry("EXPIRY_SETTLEMENT", f"Settled expired leg {_s['leg_name']} | Entry: ₹{_s['entry_prem']:.2f} → Exit: ₹{_s['exit_prem']:.2f} | Net: ₹{_s['net_pnl']:+,.2f} ({_s['close_reason']})", level="SUCCESS")
            if _settled:
                options_legs = _mdr.portfolio.get_options_legs()
        except (OSError, ValueError, RuntimeError, KeyError) as _se:
            _mdr.log_telemetry("EXPIRY_SETTLEMENT", f"Expiry settlement notice: {_se}", level="WARN")
    elif (15 * 60) <= _now_hhmm < _fno_exp_min:
        _due_today = [l for l in options_legs if str(l.get("expiry_date") or "")[:10] == _today_iso]
        if _due_today:
            _sw = _exp_specs.get("settlement_window")
            _sw_str = f"{_sw[0]}–{_sw[1]}" if isinstance(_sw, (tuple, list)) and len(_sw) == 2 else f"pre-{_fno_exp_close}"
            _basis = _exp_specs.get("settlement_basis", "INDEX_CLOSE")
            _mdr.log_telemetry("EXPIRY_TREND", f"15:00 PM Expiry Watch: {len(_due_today)} leg(s) in {_sw_str} {_basis} window ({', '.join(l['name'] for l in _due_today)}).", level="INFO")
    return options_legs
