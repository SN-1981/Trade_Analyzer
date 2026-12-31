"""SA-34 phase module: options defense and rolls (extracted seam)."""
import os
import sys
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

import roll_decision_gate as _gate


def _is_live_session_window(now_ist=None) -> bool:
    """Protocol guard (2026-12-11 incident): book-mutating defense actions
    (rolls/harvests) are allowed only inside the live session window
    09:15-15:45 IST on the wall clock. A late/resumed slice must never roll
    the book under a stale slice label (09:02 ran at 15:15 with live rolls).
    Explicit operator overrides (--rebalance-options) bypass by design."""
    import mobile_desktop_runner as _mdr

    try:
        now = now_ist or _mdr.get_ist_now()
        mins = now.hour * 60 + now.minute
    except Exception:
        return False
    return (9 * 60 + 15) <= mins < (15 * 60 + 45)


def _set_note(directives: Any, leg: Dict[str, Any], note: str) -> None:
    for d in directives:
        if d.get("leg") == leg.get("name") and "HARVEST" not in str(d.get("type")):
            d["recommendation"] = note


def _run_phase_options_defense_and_rolls(

    options_legs: List[Dict[str, Any]],
    feedback: Dict[str, Any],
    portfolio_greeks: Dict[str, Any],
    self_healing: Dict[str, Any],
    nifty_spot: float,
    banknifty_spot: float,
    effective_width_scale: float,
    nifty_tech: Dict[str, Any],
    banknifty_tech: Dict[str, Any],
    is_trading_day: bool,
    session_desc: str,
    live_vix_val: float,
    options_greeks_engine: Any,
    feedback_loop: Any,
    mcp_data: Optional[Dict[str, Any]] = None,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any], str, List[Dict[str, Any]], bool]:
    """V-28: Proactive strangle defense, asymmetric put roll-up, symmetric harvest, and single-wing defensive rolls."""
    import mobile_desktop_runner as _mdr

    greeks_table_md = ""
    directives = feedback.get("options_directives", [])
    has_proactive_crit = any(d.get("severity") == "CRITICAL" for d in directives)
    has_put_roll_opp = any(d.get("type") == "ASYMMETRIC_PUT_ROLL_UP" for d in directives)
    _session_live = _is_live_session_window() or "--rebalance-options" in sys.argv

    # 3a. Asymmetric Put Roll-Up if Put decay >= 80% (never mutate during --test)
    if "--test" not in sys.argv and bool(options_legs) and _session_live and (is_trading_day or "--rebalance-options" in sys.argv) and (has_put_roll_opp or any(
        l.get("option_type") == "PE" and float(l.get("entry_prem", 0)) > 0 and (float(l.get("curr_prem", 0)) <= float(l.get("entry_prem", 0)) * 0.20)
        for l in options_legs
    )):
        put_roll_res = _mdr.portfolio.roll_profitable_put_wing(nifty_spot, "NIFTY")
        if put_roll_res:
            _mdr.log_telemetry("ASYMMETRIC_PUT_ROLL", f"Rolled Put wing: {put_roll_res['old_strike']} -> {put_roll_res['new_strike']} | Harvested Net: +₹{put_roll_res['harvested_net']:,.2f}")
            options_legs = _mdr.portfolio.get_options_legs()


    # 3a-bis. Symmetric Profit-Harvest & Re-Center (TODO-P31; SA-12: shared
    # OPTION_HARVEST_DECAY_PCT -- the execution threshold the feedback
    # directives also use, so report text and booking can no longer diverge)
    from interval_feedback_loop import OPTION_HARVEST_DECAY_PCT as _OPT_HARVEST_DECAY_PCT
    if "--test" not in sys.argv and bool(options_legs) and _session_live and is_trading_day and not "--rebalance-options" in sys.argv:
        for _h_leg in list(options_legs):
            _hu = "BANKNIFTY" if "BANK" in str(_h_leg.get("underlying", "")).upper() else "NIFTY"
            _hot = str(_h_leg.get("option_type", "")).upper()
            _hep = float(_h_leg.get("entry_prem", 0.0) or 0.0)
            _hcp = float(_h_leg.get("curr_prem", _hep) or _hep)
            if _hot in ("CE", "PE") and _hep > 0 and _hcp <= _hep * (1.0 - _OPT_HARVEST_DECAY_PCT / 100.0):
                if str(_h_leg.get("expiry_date") or "")[:10] == _mdr.get_ist_now().strftime("%Y-%m-%d"):
                    # Expiry day: book the profit without a replacement; the roll cap does not apply.
                    # Very cheap legs are left to expire, since buying back costs more than it saves.
                    if _hcp >= float(os.getenv("SUTRANA_HARVEST_MIN_BUYBACK", "2")):
                        if _mdr.portfolio.exit_option_leg(_h_leg.get("name"), "HARVEST_PROFIT_EXPIRY"):
                            _mdr.log_telemetry("EXPIRY_HARVEST", f"Booked {_h_leg.get('name')} (₹{_hep:.2f} -> ₹{_hcp:.2f}).")
                            options_legs = _mdr.portfolio.get_options_legs()
                    continue
                _h_ok, _h_why = _mdr.portfolio.can_roll_wing(_hu, _hot, hard_stop_breached=False)
                if not _h_ok:
                    _mdr.log_telemetry("ANTI_CHURN_HOLD", f"Profit harvest skipped for {_hu} {_hot}: {_h_why}.", level="INFO")
                if _h_ok:
                    _h_decay = ((_hep - _hcp) / _hep) * 100.0
                    _h_spot = banknifty_spot if _hu == "BANKNIFTY" else nifty_spot
                    _mdr.log_telemetry("SYMMETRIC_PROFIT_HARVEST", f"Booking {_h_decay:.1f}% decay on {_hu} {_hot} (₹{_hep:.2f} -> ₹{_hcp:.2f}) & re-centering around ₹{_h_spot:,.2f}.")
                    options_legs = _mdr.portfolio.rebalance_or_roll_strangle(
                        nifty_spot,
                        banknifty_spot,
                        underlying=_hu,
                        option_types=[_hot],
                        width_scale=effective_width_scale,
                    )


    # 3b. Anti-Churn Single-Wing Defensive Roll (Delta >= 0.35, >=50% OTM buffer consumed, or >=2.0x credit hard stop)
    # Enforces 45-min cooldown and max 1 roll/day/leg (bypassed only on >=2.0x hard stop).
    if "--test" not in sys.argv and bool(options_legs) and not "--rebalance-options" in sys.argv:
        _greek_map = {}
        for gl in (portfolio_greeks or {}).get("legs", []):
            _gl_u = str(gl.get("underlying", "")).upper()
            _gl_norm = "BANKNIFTY" if "BANK" in _gl_u else "NIFTY"
            _gl_ot = str(gl.get("option_type") or gl.get("opt_type") or "").upper().strip()
            if _gl_ot:
                _d_val = abs(float(gl.get("contract_delta", 0.0)))
                _greek_map[(_gl_u, _gl_ot)] = _d_val
                _greek_map[(_gl_norm, _gl_ot)] = _d_val
        _rolled_any = False
        for leg in list(options_legs):
            _u_raw = str(leg.get("underlying", "")).upper()
            _u_norm = "BANKNIFTY" if "BANK" in _u_raw else "NIFTY"
            _ot = str(leg.get("option_type", "")).upper()
            _k = float(leg.get("strike_price", 0.0))
            if _k <= 0 or _ot not in ("CE", "PE"):
                continue
            _spot = banknifty_spot if _u_norm == "BANKNIFTY" else nifty_spot
            _buf_limit = 350.0 if _u_norm == "BANKNIFTY" else 125.0
            _dist = (_k - _spot) if _ot == "CE" else (_spot - _k)
            _delta = _greek_map.get((_u_raw, _ot), _greek_map.get((_u_norm, _ot), 0.0))
            _ent_p = float(leg.get("entry_prem", 0.0))
            _cur_p = float(leg.get("curr_prem", _ent_p))
            _is_escalated = f"{_u_norm}_{_ot}" in (self_healing.get("escalated_legs") or [])
            _tier2_unconditional = (_ent_p > 0 and _cur_p >= _ent_p * 2.00) or (_dist <= 0.0)
            _tier1_hard_stop = (_ent_p > 0 and _cur_p >= _ent_p * 1.50) or (_delta >= 0.40) or _is_escalated
            _hard_stop = _tier2_unconditional or _tier1_hard_stop
            _tested = (_delta >= 0.35) or (_dist <= _buf_limit) or _hard_stop
            if not _tested:
                continue
            if not _tier2_unconditional:
                _leg_tech = banknifty_tech if _u_norm == "BANKNIFTY" else nifty_tech
                _rev_hold, _rev_reason = feedback_loop.evaluate_reversal_confluence(
                    option_type=_ot,
                    spot=_spot,
                    strike=_k,
                    tech_dict=_leg_tech,
                    comp_regime=feedback.get("composite_regime"),
                )
                if _rev_hold:
                    _mdr.log_telemetry("REVERSAL_SUPPORT_HOLD", f"Held {_u_norm} {_ot} ({_rev_reason}) — skipping Tier-1 roll at intraday extreme.", level="INFO")
                    continue
            if not is_trading_day or not _session_live:
                _mdr.log_telemetry("PROACTIVE_DEFENSE_STANDBY", f"Proactive roll threshold reached on {_u_norm} {_ot}, but live session window is closed ({session_desc}; wall-clock guard 09:15-15:45 IST).", level="INFO")
                continue

            # Derivative-data gate: decides HOLD / EXIT / ROLL from the live chain.
            _decision = None
            if _gate.enabled():
                _key = "banknifty_option_chain" if _u_norm == "BANKNIFTY" else "option_chain"
                _md = mcp_data or {}
                if not (_md.get(_key) and _md.get("section_timestamps")):
                    # The spot fetch can come back without the chain; the bridge file holds it.
                    from kite_mcp_server import read_mcp_bridge_data
                    _md = read_mcp_bridge_data() or {}
                try:
                    _exp_d = datetime.strptime(str(leg.get("expiry_date") or "")[:10], "%Y-%m-%d").date()
                    _dte = float(max(0, (_exp_d - _mdr.get_ist_now().date()).days))
                except ValueError:
                    _dte = 0.0
                _iv_floor = (float(live_vix_val or 0.0) / 100.0) or (0.18 if _u_norm == "BANKNIFTY" else 0.14)
                _decision = _gate.decide(
                    leg, _spot, _md.get(_key) or [], (_md.get("section_timestamps") or {}).get(_key),
                    _dte, _delta if (_u_raw, _ot) in _greek_map or (_u_norm, _ot) in _greek_map else None,
                    _tier2_unconditional, _iv_floor, f"{_u_norm}_{_ot}_{_k:.0f}_{str(leg.get('expiry_date'))[:10]}",
                )
                _gate.record(_decision)
                _act = _decision["action"]
                _lvl, _starved = _gate.note_outcome(_decision)
                _mdr.log_telemetry("ROLL_GATE", f"{_u_norm} {_ot} {_k:.0f}: {_act} - {_decision['reason']}", level=_lvl)
                if _starved:
                    _mdr.log_telemetry("ROLL_GATE_STARVED", _starved, level="WARN")
                if _act != "LEGACY":
                    _set_note(directives, leg, f"{_act} {leg.get('name')}: {_decision['reason']}.")
                if _act == "HOLD":
                    continue
                if _act == "EXIT":
                    if _mdr.portfolio.exit_option_leg(leg.get("name")):
                        options_legs = _mdr.portfolio.get_options_legs()
                        _rolled_any = True
                    continue

            _allowed, _reason = _mdr.portfolio.can_roll_wing(_u_norm, _ot, hard_stop_breached=_hard_stop)
            if not _allowed and _decision and _decision["action"] == "ROLL":
                # The gate found the leg needs action, so do not leave it open: close it.
                if _mdr.portfolio.exit_option_leg(leg.get("name")):
                    options_legs = _mdr.portfolio.get_options_legs()
                    _rolled_any = True
                    _note = f"EXIT {leg.get('name')}: roll blocked by {_reason}, so the leg was closed."
                else:
                    _note = f"NOT DONE {leg.get('name')}: roll blocked by {_reason} and no price to close it."
                _mdr.log_telemetry("ROLL_GATE", _note, level="WARN")
                _set_note(directives, leg, _note)
                continue
            if _allowed:
                _esc_tag = " [FEEDBACK_ESCALATION_OVERRIDE]" if _is_escalated else ""
                _cal_target_exp = None
                _cal_htag = None
                _cal_close_reason = None
                if os.getenv("ENABLE_CALENDAR_ROLL_W0_TO_W1", "false").lower() in ("true", "1", "yes"):
                    _leg_exp = str(leg.get("expiry_date") or "")[:10]
                    try:
                        _leg_dte = (datetime.strptime(_leg_exp, "%Y-%m-%d").date() - _mdr.get_ist_now().date()).days
                    except ValueError:
                        _leg_dte = 5
                    if _leg_dte <= 1 or _delta >= 0.40:
                        _cal_target_exp = _mdr.portfolio.get_next_horizon_expiry(_u_norm, _leg_exp)
                        _cal_htag = "W1" if _u_norm == "NIFTY" else "M2"
                        _cal_close_reason = f"ROLLED_CALENDAR_{_cal_htag}"
                _override = None
                if _decision and _decision["action"] == "ROLL" and not _cal_target_exp:
                    _override = {(_u_norm, _ot): _decision["new_strike"]}
                    _cal_target_exp = str(leg.get("expiry_date") or "")[:10]  # same expiry the gate priced
                _roll_desc = f" -> Calendar {_cal_htag} ({_cal_target_exp})" if _cal_htag else ""
                _mdr.log_telemetry("PROACTIVE_STRANGLE_ROLL", f"Single-wing defense ({_reason}{_esc_tag}): rolling ONLY {_u_norm} {_ot} around spot ₹{_spot:,.2f}{_roll_desc}...")
                options_legs = _mdr.portfolio.rebalance_or_roll_strangle(
                    nifty_spot,
                    banknifty_spot,
                    underlying=_u_norm,
                    option_types=[_ot],
                    width_scale=effective_width_scale,
                    target_expiry=_cal_target_exp,
                    horizon_tag=_cal_htag,
                    close_reason_override=_cal_close_reason,
                    strike_override=_override,
                )
                _rolled_any = True
                if _override:
                    # Report what the book shows, not what was intended.
                    _same = [l for l in options_legs if str(l.get("option_type", "")).upper() == _ot
                             and ("BANKNIFTY" if "BANK" in str(l.get("underlying", "")).upper() else "NIFTY") == _u_norm]
                    if not _same:
                        _set_note(directives, leg, f"EXIT {leg.get('name')}: closed, no replacement leg was allowed.")
                    elif any(l.get("name") == leg.get("name") for l in _same):
                        _set_note(directives, leg, f"NOT DONE {leg.get('name')}: the roll did not execute.")
            else:
                _mdr.log_telemetry("ANTI_CHURN_HOLD", f"Skipped rolling {_u_norm} {_ot}: {_reason} (Delta {_delta:.2f}, Dist {_dist:+.0f} pts).", level="INFO")

        if _rolled_any:
            try:
                portfolio_greeks = options_greeks_engine.evaluate_portfolio_greeks(
                    options_legs=options_legs,
                    nifty_spot=nifty_spot,
                    banknifty_spot=banknifty_spot,
                    default_vix=live_vix_val
                )
                greeks_table_md = options_greeks_engine.render_markdown_greeks_table(portfolio_greeks)
            except (ValueError, KeyError, TypeError, ZeroDivisionError):
                pass

    return options_legs, portfolio_greeks, greeks_table_md, directives, has_proactive_crit

