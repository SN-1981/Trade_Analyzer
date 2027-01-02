#!/usr/bin/env python3
"""
========================================================================================
INTER-INTERVAL ADAPTIVE FEEDBACK & LEARNING LOOP (PHASE F / CONTINUOUS ADAPTATION)
========================================================================================
Connects each discrete 15-minute operational interval into an adaptive, learning sequence.
1. Ingests prior interval baseline (t-1) from current_interval.json or desk_journal.
2. Computes inter-interval delta:
   - Spot price momentum (Nifty & Bank Nifty points and % drift).
   - Theta decay velocity: audits whether decay hits the 4.0% - 5.0% target band.
   - P&L drift across Options Book and Equity Swings.
   - Floor probation changes & risk state shifts.
3. Formulates retrospective feedback summary passed into:
   - Canonical 6-Section markdown and HTML reports.
   - Google Gemini & OpenRouter LLM prompt for calibrated multi-interval analysis.
4. Appends to daily feedback journal (logs/YYYY/MM/YYYYMMDD/feedback_journal_YYYYMMDD.json).
========================================================================================
"""

import os
import json
import logging
from state_io import atomic_write_json
from typing import Dict, Any, List, Optional, Tuple
from ist_clock import now_ist

# SA-12 (15-Dec-2026): ONE option-harvest decay threshold for the whole book.
# Before: execution harvested at >=50% decay (runner symmetric harvest +
# paper-book HARVEST_50_DECAY) while the operator-facing feedback directives
# fired at >=75% decay (tier 1) and >=30% decay (tier 2, identical text) --
# the report could promise a harvest the engine would not book (or vice
# versa). All three now read OPTION_HARVEST_DECAY_PCT; the value is the
# execution rule that actually books (50%), chosen by the operator.
OPTION_HARVEST_DECAY_PCT = 50.0
# Distinct action, distinct threshold: asymmetric single-wing roll-up/down
# while the opposite wing is pressured (directive-only; executed via
# roll_profitable_put_wing). Kept separate from the symmetric harvest rule.
OPTION_ASYMMETRIC_ROLL_DECAY_PCT = 70.0


class InterIntervalFeedbackLoop:
    """
    Manages state persistence, delta calculation, and adaptive learning feedback
    between sequential interval audits.
    """

    @staticmethod
    def get_prior_interval_state(root_dir: Optional[str] = None) -> Optional[Dict[str, Any]]:
        """Reads current_interval.json representing the most recent completed interval (t-1)."""
        base = root_dir or os.path.dirname(os.path.abspath(__file__))
        path = os.path.join(base, "current_interval.json")
        try:
            if os.path.exists(path):
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, dict) and "nifty_spot" in data:
                    return data
        except (OSError, json.JSONDecodeError, ValueError) as _e:
            import logging as _logging
            _logging.getLogger("sutrana").debug("get_prior_interval_state notice: %s", _e)
        return None

    @staticmethod
    def synthesize_composite_directional_regime(
        strike_oi_matrix: Optional[Dict[str, Any]] = None,
        futures_buildup: Optional[Dict[str, Any]] = None,
        heavyweights_confluence: Optional[Dict[str, Any]] = None,
        tech_bias: str = "NEUTRAL",
        macro_regime: Optional[Dict[str, Any]] = None,
        orderbook_imbalance: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        """
        Synthesizes the Directional Confluence Matrix:
        1. Strike-Wise Options OI Flow Matrix (Weight: 35%)
        2. Futures 4-Quadrant Buildup & Basis Momentum (Weight: 25%)
        3. Index Heavyweights Flow Confluence (Weight: 25%)
        4. Technical Directional Bias (Weight: 15%)
        5. Macro Volatility & Market Breadth Modulators (India VIX & A/D ratio)
        6. Microstructure Orderbook Depth Imbalance
        Outputs normalized score in [-100, +100] and directional regime.
        """
        s_oi = float((strike_oi_matrix or {}).get("strike_flow_score", 0.0))

        fut_quadrant = (futures_buildup or {}).get("quadrant", "CONSOLIDATION_NEUTRAL")
        if fut_quadrant == "LONG_BUILDUP":
            s_fut = 100.0
        elif fut_quadrant == "SHORT_COVERING":
            s_fut = 50.0
        elif fut_quadrant == "LONG_UNWINDING":
            s_fut = -50.0
        elif fut_quadrant == "SHORT_BUILDUP":
            s_fut = -100.0
        else:
            s_fut = 0.0

        s_hvy = float((heavyweights_confluence or {}).get("confluence_score", 0.0))

        tech_str = str(tech_bias).upper()
        if "STRONG_BULLISH" in tech_str:
            s_tech = 100.0
        elif "BULLISH" in tech_str:
            s_tech = 50.0
        elif "STRONG_BEARISH" in tech_str:
            s_tech = -100.0
        elif "BEARISH" in tech_str:
            s_tech = -50.0
        else:
            s_tech = 0.0

        # Microstructure Depth Imbalance contribution (if available, modulates composite)
        s_depth = float((orderbook_imbalance or {}).get("depth_score", 0.0))
        depth_mod = 0.05 * s_depth if s_depth != 0.0 else 0.0

        composite_score = round(
            0.35 * s_oi + 0.25 * s_fut + 0.25 * s_hvy + 0.15 * s_tech + depth_mod,
            2
        )
        composite_score = max(-100.0, min(100.0, composite_score))

        # Check macro volatility & breadth modifiers
        is_vega_exp = (macro_regime or {}).get("is_vega_expansion", False)
        is_breadth_div = (macro_regime or {}).get("is_breadth_divergence", False)
        strangle_w_mult = float((macro_regime or {}).get("strangle_width_multiplier", 1.0))

        if composite_score >= 50.0:
            regime = "STRONG_BULLISH_EXPANSION"
            action_guidance = "PROACTIVE_SHORT_CALL_DEFENSE_AND_PUT_ROLL_UP"
        elif composite_score >= 20.0:
            regime = "MILD_BULLISH_BIAS"
            action_guidance = "UPWARD_DRIFT_SURVEILLANCE_PREPARE_CALL_ROLL"
        elif composite_score <= -50.0:
            regime = "STRONG_BEARISH_EXPANSION"
            action_guidance = "PROACTIVE_SHORT_PUT_DEFENSE_AND_CALL_ROLL_DOWN"
        elif composite_score <= -20.0:
            regime = "MILD_BEARISH_DRAG"
            action_guidance = "DOWNWARD_DRIFT_SURVEILLANCE_PREPARE_PUT_ROLL"
        else:
            regime = "RANGEBOUND_BALANCED"
            action_guidance = "HOLD_SYMMETRIC_STRANGLE_HARVEST_THETA"

        if is_vega_exp:
            action_guidance += f" | VEGA_EXPANSION_ALERT (Widen corridors {strangle_w_mult:.2f}x; trigger roll if |Delta| >= 0.25)"
        if is_breadth_div and composite_score > 0:
            action_guidance += " | BREADTH_DIVERGENCE_WARNING (Heavyweight-concentrated rally; narrow breadth)"

        return {
            "composite_score": composite_score,
            "regime": regime,
            "action_guidance": action_guidance,
            "components": {
                "strike_oi_score": s_oi,
                "futures_buildup_score": s_fut,
                "futures_quadrant": fut_quadrant,
                "heavyweights_score": s_hvy,
                "heavyweights_regime": (heavyweights_confluence or {}).get("regime", "BALANCED_INDEX_ANCHOR"),
                "technical_score": s_tech,
                "orderbook_depth_score": s_depth,
                "is_vega_expansion": is_vega_exp,
                "is_breadth_divergence": is_breadth_div,
                "strangle_width_multiplier": strangle_w_mult,
                "call_unwinding": (strike_oi_matrix or {}).get("call_unwinding", False),
                "put_support_building": (strike_oi_matrix or {}).get("put_support_building", False),
                "call_wall": (strike_oi_matrix or {}).get("call_wall", 0.0),
                "put_wall": (strike_oi_matrix or {}).get("put_wall", 0.0)
            }
        }

    @staticmethod
    def compute_pring_special_k(close_series: Optional[List[float]]) -> Optional[Dict[str, Any]]:
        """
        Phase 3 (Pring Special K): Multi-day positional regime oscillator using weighted
        Rate-of-Change (ROC) across long/intermediate/short horizons (252, 126, 63, 21 bars).
        Used purely as an additive multi-day regime context in the feedback loop — does NOT
        alter or dilute intraday VWAP, RSI(14), Bollinger Bands, or Options Derivatives weights.
        """
        if not close_series or len(close_series) < 5:
            return None

        vals = [float(x) for x in close_series if x is not None and float(x) > 0]
        n = len(vals)
        if n < 5:
            return None

        curr = vals[-1]
        horizons = [(252, 0.40), (126, 0.30), (63, 0.20), (21, 0.10)]
        weighted_sum = 0.0
        total_w = 0.0
        roc_breakdown: Dict[str, float] = {}
        is_partial = n <= 252

        for period, weight in horizons:
            lookback = min(period, n - 1)
            if lookback <= 0:
                continue
            prev = vals[-1 - lookback]
            roc_pct = ((curr - prev) / prev) * 100.0 if prev > 0 else 0.0
            roc_breakdown[f"roc_{period}d"] = round(roc_pct, 2)
            weighted_sum += roc_pct * weight
            total_w += weight

        special_k = round(weighted_sum / total_w, 2) if total_w > 0 else 0.0
        if special_k > 1.5:
            regime = "BULLISH_EXPANSION"
        elif special_k < -1.5:
            regime = "BEARISH_CONTRACTION"
        else:
            regime = "NEUTRAL_CONSOLIDATION"

        return {
            "special_k": special_k,
            "regime": regime,
            "bars_used": n,
            "is_partial_window": is_partial,
            "roc_breakdown": roc_breakdown,
        }

    @staticmethod
    def _compute_decay_velocity(options_legs: list) -> tuple:
        """V-28: Computes average interval theta decay and velocity verdict."""
        decay_sum, active_legs = 0.0, 0
        for leg in options_legs:
            prev_p = leg.get("prev_prem", 0.0)
            curr_p = leg.get("curr_prem", 0.0)
            if prev_p > 0:
                decay_sum += ((prev_p - curr_p) / prev_p) * 100.0
                active_legs += 1
        avg_decay = round(decay_sum / active_legs, 2) if active_legs > 0 else 0.0
        if active_legs == 0:
            # No measurable leg (no prev_prem) is MISSING evidence, not adverse
            # evidence (2026-12-11 decay split, ENH-16 §7.4): previously this
            # fell through to PREMIUM_EXPANSION and fed the width streak.
            return avg_decay, "NO_DECAY_DATA", "No leg with measurable prev->curr premium this slice; decay unmeasured."
        if avg_decay >= 5.0:
            return avg_decay, "ACCELERATED_DECAY", f"Premium melting rapidly ({avg_decay:+.2f}% vs [4.0%-5.0%] target band). Gamma risk contained."
        if avg_decay >= 4.0:
            return avg_decay, "TARGET_VELOCITY_MET", f"Premium decay exactly on institutional schedule ({avg_decay:+.2f}% per slice)."
        if avg_decay > 0.0:
            return avg_decay, "SLOWER_DECAY", f"Sub-target theta velocity ({avg_decay:+.2f}%). Volatility absorption underway."
        if avg_decay == 0.0:
            # Measured flat (premiums unchanged this slice) is its own verdict:
            # it must reset the expansion streak, not increment it (2026-12-11).
            return avg_decay, "FLAT_NO_PREMIUM_CHANGE", "Premiums unchanged this slice (+0.00%); measured flat, no expansion evidence."
        return avg_decay, "PREMIUM_EXPANSION", f"Premiums expanding ({avg_decay:+.2f}%). Gamma pressure or directional drift observed."

    @staticmethod
    def _evaluate_leg_risk_directives(
        options_legs: list,
        curr_nifty: float,
        curr_bnifty: float,
        options_greeks: Optional[Dict[str, Any]],
    ) -> tuple:
        """V-28: Evaluates leg-level ITM breach, harvest rolls, and Greeks gamma alerts."""
        directives = []
        for leg in options_legs:
            name = leg.get("name", "Option Leg")
            underlying = str(leg.get("underlying", "NIFTY")).upper()
            spot = curr_bnifty if "BANK" in underlying or "Bank" in name else curr_nifty
            strike = float(leg.get("strike_price", 0.0))
            opt_type = str(leg.get("option_type", "CE" if "CE" in name else "PE")).upper()
            entry_p = float(leg.get("entry_prem", 0.0))
            curr_p = float(leg.get("curr_prem", 0.0))
            if strike <= 0 or entry_p <= 0:
                continue
            step = 100 if "BANK" in underlying else 50
            if opt_type == "CE" and spot >= strike:
                buffer = 700 if "BANK" in underlying else 250
                target_strike = round((spot + buffer) / step) * step
                directives.append({
                    "leg": name, "type": "CUT_LOSS_AND_ROLL_UP", "severity": "CRITICAL",
                    "reason": f"Strike breached ITM by +{round(spot - strike, 2):,.2f} pts. Current premium (₹{curr_p:.2f}) expanded {(curr_p/entry_p):.1f}x vs entry (₹{entry_p:.2f}).",
                    "recommendation": f"CUT LOSS on {name} immediately. Stop unhedged gamma blowout. Re-establish short Call at new OTM strike {underlying} {target_strike:,.0f} CE.",
                })
            elif opt_type == "PE" and spot <= strike:
                buffer = 700 if "BANK" in underlying else 250
                target_strike = round((spot - buffer) / step) * step
                directives.append({
                    "leg": name, "type": "CUT_LOSS_AND_ROLL_DOWN", "severity": "CRITICAL",
                    "reason": f"Strike breached ITM by -{round(strike - spot, 2):,.2f} pts. Current premium (₹{curr_p:.2f}) expanded {(curr_p/entry_p):.1f}x vs entry (₹{entry_p:.2f}).",
                    "recommendation": f"CUT LOSS on {name} immediately. Stop unhedged delta blowout. Re-establish short Put at new OTM strike {underlying} {target_strike:,.0f} PE.",
                })
            elif curr_p <= entry_p * (1.0 - OPTION_HARVEST_DECAY_PCT / 100.0):
                # SA-12: single harvest tier at the shared execution threshold
                # (was two identical blocks at >=75% and >=30% decay, neither
                # matching the >=50% rule that actually books the harvest).
                decay_pct = round(((entry_p - curr_p) / entry_p) * 100.0, 1)
                buffer = 400 if "BANK" in underlying else 150
                target_strike = round((spot - buffer) / step) * step if opt_type == "PE" else round((spot + buffer) / step) * step
                directives.append({
                    "leg": name, "type": "HARVEST_PROFIT_AND_ROLL", "severity": "OPPORTUNITY",
                    "reason": f"Harvest threshold met ({decay_pct}% decay captured, >= {OPTION_HARVEST_DECAY_PCT:.0f}% rule). Current premium (₹{curr_p:.2f}) leaves minimal juice vs margin risk.",
                    "recommendation": f"BOOK REALIZED PROFIT on {name}. Roll wing closer to spot ({underlying} {target_strike:,.0f} {opt_type}) to collect fresh extrinsic decay.",
                })

        greeks_summary_str = ""
        if options_greeks:
            exp_theta_15m = options_greeks.get("total_theta_15m_inr", 0.0)
            exp_theta_daily = options_greeks.get("total_theta_daily_inr", 0.0)
            net_delta = options_greeks.get("net_delta", 0.0)
            gamma_badge = options_greeks.get("gamma_badge", "")
            greeks_summary_str = (
                f"Net Delta: {net_delta:+.1f} equiv shares | Expected Daily Theta: +₹{exp_theta_daily:,.2f} "
                f"(~+₹{exp_theta_15m:,.2f} / slice) | Gamma Curvature: {gamma_badge}"
            )
            for gl in options_greeks.get("legs", []):
                if gl.get("gamma_risk") == "EXTREME_GAMMA":
                    directives.append({
                        "leg": gl["name"], "type": "GAMMA_ACCELERATION_BREACH", "severity": "CRITICAL",
                        "reason": f"Extreme Gamma curvature ({gl['contract_gamma']:.6f}) with Delta at {gl['contract_delta']:+.3f}. Exponential loss acceleration risk.",
                        "recommendation": f"Roll {gl['name']} immediately further OTM. Theta cannot harvest against ATM gamma spike.",
                    })
                elif gl.get("gamma_risk") == "ELEVATED_GAMMA":
                    directives.append({
                        "leg": gl["name"], "type": "ELEVATED_GAMMA_WATCH", "severity": "WARNING",
                        "reason": f"Elevated Gamma ({gl['contract_gamma']:.6f}) and Delta approaching ATM ({gl['contract_delta']:+.3f}).",
                        "recommendation": f"Surveillance alert on {gl['name']}; prepare strike roll if spot moves another 0.5%.",
                    })
        return directives, greeks_summary_str

    @staticmethod
    def _evaluate_regime_directives(
        comp_regime: Optional[Dict[str, Any]],
        options_legs: list,
        curr_nifty: float,
        curr_bnifty: float,
    ) -> list:
        """V-28: Evaluates directional confluence proactive strangle defense directives."""
        if not comp_regime:
            return []
        directives = []
        regime_name = comp_regime.get("regime", "RANGEBOUND_BALANCED")
        comp_score = comp_regime.get("composite_score", 0.0)
        comps = comp_regime.get("components", {})
        call_unwinding = comps.get("call_unwinding", False)
        put_support = comps.get("put_support_building", False)

        for leg in options_legs:
            name = leg.get("name", "Option Leg")
            underlying = str(leg.get("underlying", "NIFTY")).upper()
            spot = curr_bnifty if "BANK" in underlying or "Bank" in name else curr_nifty
            strike = float(leg.get("strike_price", 0.0))
            opt_type = str(leg.get("option_type", "CE" if "CE" in name else "PE")).upper()
            entry_p = float(leg.get("entry_prem", 0.0))
            curr_p = float(leg.get("curr_prem", 0.0))
            prox_threshold = 200.0 if "BANK" in underlying else 75.0
            step = 100 if "BANK" in underlying else 50

            if regime_name in ("STRONG_BULLISH_EXPANSION", "MILD_BULLISH_BIAS"):
                if opt_type == "CE" and strike > 0:
                    is_close = spot >= strike - prox_threshold
                    if is_close or call_unwinding or regime_name == "STRONG_BULLISH_EXPANSION":
                        buffer = 700 if "BANK" in underlying else 250
                        target_strike = round((spot + buffer) / step) * step
                        directives.append({
                            "leg": name, "type": "PROACTIVE_CALL_DEFENSE",
                            "severity": "CRITICAL" if (is_close or call_unwinding) else "WARNING",
                            "reason": f"Institutional Bullish Expansion (Score: {comp_score:+.1f} | Call Unwinding: {call_unwinding} | Spot {spot:,.1f} within {strike - spot:.1f} pts of strike).",
                            "recommendation": f"PROACTIVE DEFENSE: Cut/roll short Call {name} to {underlying} {target_strike:,.0f} CE. Do NOT wait for ITM breach.",
                        })
                elif opt_type == "PE" and entry_p > 0 and curr_p <= entry_p * (1.0 - OPTION_ASYMMETRIC_ROLL_DECAY_PCT / 100.0):
                    decay_pct = round(((entry_p - curr_p) / entry_p) * 100.0, 1)
                    buffer = 400 if "BANK" in underlying else 175
                    target_strike = round((spot - buffer) / step) * step
                    directives.append({
                        "leg": name, "type": "ASYMMETRIC_PUT_ROLL_UP", "severity": "OPPORTUNITY",
                        "reason": f"Put premium decayed {decay_pct}% to ₹{curr_p:.2f}. Juice exhausted while Call is pressured.",
                        "recommendation": f"ROLL UP PUT WING to {underlying} {target_strike:,.0f} PE to harvest fresh extrinsic decay and bolster cushion.",
                    })
            elif regime_name in ("STRONG_BEARISH_EXPANSION", "MILD_BEARISH_DRAG"):
                if opt_type == "PE" and strike > 0:
                    is_close = spot <= strike + prox_threshold
                    if is_close or put_support is False or regime_name == "STRONG_BEARISH_EXPANSION":
                        buffer = 700 if "BANK" in underlying else 250
                        target_strike = round((spot - buffer) / step) * step
                        directives.append({
                            "leg": name, "type": "PROACTIVE_PUT_DEFENSE",
                            "severity": "CRITICAL" if is_close else "WARNING",
                            "reason": f"Institutional Bearish Expansion (Score: {comp_score:+.1f} | Spot {spot:,.1f} within {spot - strike:.1f} pts of strike).",
                            "recommendation": f"PROACTIVE DEFENSE: Cut/roll short Put {name} to {underlying} {target_strike:,.0f} PE. Do NOT wait for ITM breach.",
                        })
                elif opt_type == "CE" and entry_p > 0 and curr_p <= entry_p * (1.0 - OPTION_ASYMMETRIC_ROLL_DECAY_PCT / 100.0):
                    decay_pct = round(((entry_p - curr_p) / entry_p) * 100.0, 1)
                    buffer = 400 if "BANK" in underlying else 175
                    target_strike = round((spot + buffer) / step) * step
                    directives.append({
                        "leg": name, "type": "ASYMMETRIC_CALL_ROLL_DOWN", "severity": "OPPORTUNITY",
                        "reason": f"Call premium decayed {decay_pct}% to ₹{curr_p:.2f}. Juice exhausted while Put is pressured.",
                        "recommendation": f"ROLL DOWN CALL WING to {underlying} {target_strike:,.0f} CE to harvest fresh extrinsic decay and bolster cushion.",
                    })
        return directives

    @classmethod
    def compute_feedback(
        cls,
        curr_timestamp: str,
        curr_nifty: float,
        curr_bnifty: float,
        curr_opt_net: float,
        curr_swings_net: float,
        options_legs: list,
        heavyweights: list,
        swing_assets: list,
        prior_state: Optional[Dict[str, Any]] = None,
        technical_indicators: Optional[Dict[str, Any]] = None,
        options_greeks: Optional[Dict[str, Any]] = None,
        derivatives_data: Optional[Dict[str, Any]] = None,
        close_series: Optional[List[float]] = None
    ) -> Dict[str, Any]:
        """
        Calculates inter-interval deltas and derives adaptive feedback insights.
        """
        pring_k = cls.compute_pring_special_k(
            close_series if close_series is not None else (derivatives_data or {}).get("close_series")
        )
        if not prior_state:
            comp_regime = None
            if derivatives_data:
                comp_regime = cls.synthesize_composite_directional_regime(
                    strike_oi_matrix=derivatives_data.get("strike_oi_matrix"),
                    futures_buildup=derivatives_data.get("futures_buildup"),
                    heavyweights_confluence=derivatives_data.get("heavyweights_confluence"),
                    tech_bias=derivatives_data.get("tech_bias", "NEUTRAL")
                )
            return {
                "has_prior": False,
                "composite_regime": comp_regime,
                "pring_special_k": pring_k,
                "note": "Initial baseline interval. Learning feedback loop initialized.",
                "summary": "Baseline slice established; inter-interval deltas will track from the next slice."
            }

        prev_time = prior_state.get("timestamp", "Previous Slice")
        prev_nifty = float(prior_state.get("nifty_spot", curr_nifty))
        prev_bnifty = float(prior_state.get("banknifty_spot", curr_bnifty))
        prev_opt_net = float(prior_state.get("options_net", curr_opt_net))
        prev_swings_net = float(prior_state.get("swings_net", curr_swings_net))

        # 1. Spot Deltas
        delta_nifty = round(curr_nifty - prev_nifty, 2)
        delta_nifty_pct = round((delta_nifty / prev_nifty) * 100.0, 2) if prev_nifty > 0 else 0.0

        delta_bn = round(curr_bnifty - prev_bnifty, 2)
        delta_bn_pct = round((delta_bn / prev_bnifty) * 100.0, 2) if prev_bnifty > 0 else 0.0

        # 2. Options P&L & Decay Velocity
        delta_opt_net = round(curr_opt_net - prev_opt_net, 2)
        avg_decay, decay_verdict, decay_note = cls._compute_decay_velocity(options_legs)

        # 3-4. Leg-by-Leg Risk & Option Greeks Surveillance
        directives, greeks_summary_str = cls._evaluate_leg_risk_directives(
            options_legs, curr_nifty, curr_bnifty, options_greeks,
        )

        # 5. Swings Delta
        delta_swings_net = round(curr_swings_net - prev_swings_net, 2)

        # 6. Technical Consensus & Directional Shifts (RSI, Bollinger Bands, Heikin-Ashi, VWAP)
        tech_signals = []
        if technical_indicators:
            for label, key in (("Nifty 50", "nifty"), ("Bank Nifty", "banknifty")):
                t_d = technical_indicators.get(key, {})
                if not t_d:
                    continue
                if t_d.get("regime") == "NO_DATA" or t_d.get("rsi") is None:
                    tech_signals.append(f"{label}: NO_DATA (feed stale/unavailable) | Skew: `{t_d.get('strangle_skew', 'NO_DATA')}`")
                else:
                    t_badge = t_d.get("bias_badge", "NEUTRAL")
                    t_rsi = float(t_d.get("rsi", 50.0))
                    t_vwap_d = float((t_d.get("vwap") or {}).get("diff_pct") or 0.0)
                    t_ha = (t_d.get("heikin_ashi") or {}).get("signal", "NEUTRAL")
                    t_skew = t_d.get("strangle_skew", "SYMMETRIC_STRANGLE")
                    tech_signals.append(f"{label}: {t_badge} (RSI {t_rsi:.1f}, VWAP Spread {t_vwap_d:+.2f}%, HA `{t_ha}`) | Skew: `{t_skew}`")

        # 7. Directional Confluence & Proactive Strangle Defense (Phase U - TODO-U4)
        comp_regime = None
        if derivatives_data:
            tech_b = "NEUTRAL"
            if technical_indicators and technical_indicators.get("nifty"):
                tech_b = technical_indicators["nifty"].get("bias_badge", "NEUTRAL")
            comp_regime = cls.synthesize_composite_directional_regime(
                strike_oi_matrix=derivatives_data.get("strike_oi_matrix"),
                futures_buildup=derivatives_data.get("futures_buildup"),
                heavyweights_confluence=derivatives_data.get("heavyweights_confluence"),
                tech_bias=tech_b,
                macro_regime=derivatives_data.get("macro_regime"),
                orderbook_imbalance=derivatives_data.get("orderbook_imbalance")
            )
        directives.extend(cls._evaluate_regime_directives(comp_regime, options_legs, curr_nifty, curr_bnifty))

        # 8. Synthesize Learning Summary with Directives & Technical Direction
        direction = "upward drift" if delta_nifty > 0 else ("pullback" if delta_nifty < 0 else "consolidation")
        summary = (
            f"Since {prev_time}: Nifty {direction} ({delta_nifty:+.2f} pts, {delta_nifty_pct:+.2f}%). "
            f"Theta velocity: {avg_decay:+.2f}% ({decay_verdict}). "
            f"Options Net shift: {delta_opt_net:+,f} | Swings Net shift: {delta_swings_net:+,f}."
        )
        if comp_regime:
            summary += f" Regime: {comp_regime['regime']} (Score: {comp_regime['composite_score']:+.1f})."
        if greeks_summary_str:
            summary += f" Greeks: {greeks_summary_str}."
        if tech_signals:
            summary += f" Technical Direction: {tech_signals[0]}."
        critical_alerts = [d for d in directives if d["severity"] == "CRITICAL"]
        if critical_alerts:
            summary += f" ⚠️ ACTION REQUIRED: {len(critical_alerts)} option wing(s) require proactive defense/rotation."

        return {
            "has_prior": True,
            "prev_timestamp": prev_time,
            "delta_nifty": delta_nifty,
            "delta_nifty_pct": delta_nifty_pct,
            "delta_bnifty": delta_bn,
            "delta_bnifty_pct": delta_bn_pct,
            "avg_interval_decay_pct": avg_decay,
            "decay_verdict": decay_verdict,
            "decay_note": decay_note,
            "delta_opt_net": delta_opt_net,
            "delta_swings_net": delta_swings_net,
            "options_directives": directives,
            "technical_signals": tech_signals,
            "greeks_summary": greeks_summary_str,
            "composite_regime": comp_regime,
            "pring_special_k": pring_k,
            "summary": summary
        }

    @staticmethod
    def render_markdown_section(feedback: Dict[str, Any]) -> str:
        """Renders standardized markdown module for inclusion in reports."""
        sector_md = ""
        sector_line = (feedback.get("sector_breadth") or {}).get("line")
        if sector_line:
            sector_md = f"\n* **Sector Breadth:** {sector_line}"
            if feedback.get("sector_breadth_divergence"):
                sector_md += " | **Narrow move:** sectors do not confirm the composite score"
        if not feedback.get("has_prior"):
            base_md = (
                "### ADAPTIVE DESK FEEDBACK & INTER-INTERVAL LEARNING\n"
                "* **Status:** `BASELINE_ESTABLISHED` — First interval of session. Sequential learning loop active.\n"
            )
            comp_regime = feedback.get("composite_regime")
            if comp_regime:
                c_score = comp_regime.get("composite_score", 0.0)
                c_reg = comp_regime.get("regime", "RANGEBOUND_BALANCED")
                c_act = comp_regime.get("action_guidance", "HOLD_SYMMETRIC_STRANGLE")
                comps = comp_regime.get("components", {})
                s_oi = comps.get("strike_oi_score", 0.0)
                f_quad = comps.get("futures_quadrant", "NEUTRAL")
                s_fut = comps.get("futures_buildup_score", 0.0)
                h_reg = comps.get("heavyweights_regime", "BALANCED")
                s_hvy = comps.get("heavyweights_score", 0.0)
                s_tech = comps.get("technical_score", 0.0)
                base_md += (
                    f"* **Institutional Derivatives Confluence Matrix:**\n"
                    f"  * **Composite Directional Score:** **{c_score:+.1f} / 100** | Regime: `{c_reg}` | Guidance: `{c_act}`\n"
                    f"  * **Flow Confluence Breakdown:** Strike OI Matrix: `{s_oi:+.1f}` | Futures Buildup: `{f_quad}` ({s_fut:+.1f}) | Heavyweights Flow: `{h_reg}` ({s_hvy:+.1f}) | Technical Bias: `{s_tech:+.1f}`\n"
                )
            if sector_md:
                base_md = base_md.rstrip("\n") + sector_md + "\n"
            return base_md

        prev_t = feedback.get("prev_timestamp", "Previous")
        d_nifty = feedback.get("delta_nifty", 0.0)
        d_nifty_pct = feedback.get("delta_nifty_pct", 0.0)
        d_bn = feedback.get("delta_bnifty", 0.0)
        d_bn_pct = feedback.get("delta_bnifty_pct", 0.0)
        decay_val = feedback.get("avg_interval_decay_pct", 0.0)
        decay_verdict = feedback.get("decay_verdict", "IN_BAND")
        decay_note = feedback.get("decay_note", "")
        d_opt = feedback.get("delta_opt_net", 0.0)
        d_sw = feedback.get("delta_swings_net", 0.0)
        summary = feedback.get("summary", "")
        directives = feedback.get("options_directives", [])

        opt_sign = f"+₹{d_opt:,.2f}" if d_opt >= 0 else f"-₹{abs(d_opt):,.2f}"
        sw_sign = f"+₹{d_sw:,.2f}" if d_sw >= 0 else f"-₹{abs(d_sw):,.2f}"

        directive_lines = []
        if directives:
            directive_lines.append("* **Options Risk Management & Strike Migration Directives:**")
            for d in directives:
                icon = "⚠️" if d["severity"] == "CRITICAL" else "🎯"
                directive_lines.append(f"  * {icon} **{d['leg']}** `[{d['type']}]`: {d['reason']} **Action:** {d['recommendation']}")
        else:
            directive_lines.append("* **Options Risk Management:** `CLEAR` — All active strangle wings intact within acceptable volatility bands.")

        directives_md = "\n".join(directive_lines)

        tech_lines = []
        tech_signals = feedback.get("technical_signals", [])
        if tech_signals:
            tech_lines.append("* **Quantitative Directional Signals (RSI / BB / HA / VWAP):**")
            for ts in tech_signals:
                tech_lines.append(f"  * 🧭 {ts}")
            tech_md = "\n" + "\n".join(tech_lines)
        else:
            tech_md = ""

        greeks_summary = feedback.get("greeks_summary", "")
        greeks_md = f"\n* **Option Greeks & Volatility Consensus:** {greeks_summary}" if greeks_summary else ""

        comp_regime = feedback.get("composite_regime")
        deriv_md = ""
        if comp_regime:
            c_score = comp_regime.get("composite_score", 0.0)
            c_reg = comp_regime.get("regime", "RANGEBOUND_BALANCED")
            c_act = comp_regime.get("action_guidance", "HOLD_SYMMETRIC_STRANGLE")
            comps = comp_regime.get("components", {})
            s_oi = comps.get("strike_oi_score", 0.0)
            f_quad = comps.get("futures_quadrant", "NEUTRAL")
            s_fut = comps.get("futures_buildup_score", 0.0)
            h_reg = comps.get("heavyweights_regime", "BALANCED")
            s_hvy = comps.get("heavyweights_score", 0.0)
            s_tech = comps.get("technical_score", 0.0)
            deriv_md = (
                f"\n* **Institutional Derivatives Confluence Matrix:**\n"
                f"  * **Composite Directional Score:** **{c_score:+.1f} / 100** | Regime: `{c_reg}` | Guidance: `{c_act}`\n"
                f"  * **Flow Confluence Breakdown:** Strike OI Matrix: `{s_oi:+.1f}` | Futures Buildup: `{f_quad}` ({s_fut:+.1f}) | Heavyweights Flow: `{h_reg}` ({s_hvy:+.1f}) | Technical Bias: `{s_tech:+.1f}`"
            )

        pring_k = feedback.get("pring_special_k")
        pring_md = ""
        if pring_k:
            pk_val = pring_k.get("special_k", 0.0)
            pk_reg = pring_k.get("regime", "NEUTRAL_CONSOLIDATION")
            pk_bars = pring_k.get("bars_used", 0)
            pring_md = f"\n* **Pring Special K (Multi-Day Positional Regime):** **{pk_val:+.2f}%** | Regime: `{pk_reg}` *(Window: {pk_bars} bars)*"

        sh = feedback.get("self_healing") or {}
        sh_md = ""
        if sh:
            sh_w = float(sh.get("width_scale", 1.15) or 1.15)
            sh_esc = sh.get("escalated_legs") or []
            sh_reasons = sh.get("reasons") or []
            esc_str = ", ".join(sh_esc) if sh_esc else "NONE"
            reason_suffix = f" — {'; '.join(sh_reasons)}" if sh_reasons else ""
            sh_md = f"\n* **Self-Healing Guard (`TODO-P25`):** OTM Width Scale: `{sh_w:.2f}x` | Escalation Override: `{esc_str}`{reason_suffix}"

        return f"""### ADAPTIVE DESK FEEDBACK & INTER-INTERVAL LEARNING
* **Prior Baseline Interval:** `{prev_t}`
* **Benchmark Momentum Drift:** Nifty: **{d_nifty:+.2f} pts** ({d_nifty_pct:+.2f}%) | Bank Nifty: **{d_bn:+.2f} pts** ({d_bn_pct:+.2f}%)
* **Theta Velocity Audit:** Interval Decay: **{decay_val:+.2f}%** (Target Band: 4.0% – 5.0%) | Verdict: `{decay_verdict}`
* **P&L Momentum Delta:** Options Net: **{opt_sign}** | Swings Net: **{sw_sign}**
{directives_md}{tech_md}{greeks_md}{deriv_md}{sector_md}{pring_md}{sh_md}
* **Desk Learning & Calibration:** {summary}
"""

    @staticmethod
    def evaluate_self_healing_feedback(
        prior_state: Optional[Dict[str, Any]],
        feedback: Dict[str, Any],
        options_legs: List[Dict[str, Any]],
        realized_fno_net: float = 0.0,
    ) -> Dict[str, Any]:
        """
        TODO-P25: Evaluates multi-interval persistence for autonomous self-healing:
        1) If the same option leg is flagged critical/gamma-breach in 2 consecutive intervals
           with negative decay (< -25% vs entry), escalate it (`FEEDBACK_ESCALATION_OVERRIDE`).
        2) Widen strangle OTM expected-move multiplier (`1.15 -> 1.30`) when realized F&O P&L < 0
           or PREMIUM_EXPANSION persists >= 2 intervals.
        """
        prior_fb = (prior_state or {}).get("inter_interval_feedback") or {}
        prev_sh = prior_fb.get("self_healing") or {}
        prev_dirs = prior_fb.get("options_directives") or []
        curr_dirs = feedback.get("options_directives") or []

        def _dir_key(d: Dict[str, Any]) -> Optional[str]:
            leg_s = str(d.get("leg", "")).upper()
            u = "BANKNIFTY" if "BANK" in leg_s else ("NIFTY" if "NIFTY" in leg_s else "")
            ot = "PE" if " PE" in leg_s or leg_s.endswith("PE") else ("CE" if " CE" in leg_s or leg_s.endswith("CE") else "")
            return f"{u}_{ot}" if u and ot else None

        _escalation_types = {
            "GAMMA_ACCELERATION_BREACH",
            "PROACTIVE_PUT_DEFENSE",
            "PROACTIVE_CALL_DEFENSE",
            "CUT_LOSS_AND_ROLL_UP",
            "CUT_LOSS_AND_ROLL_DOWN",
        }
        prev_flagged = {
            _dir_key(d)
            for d in prev_dirs
            if _dir_key(d) and (d.get("severity") == "CRITICAL" or d.get("type") in _escalation_types)
        }
        curr_flagged = {
            _dir_key(d)
            for d in curr_dirs
            if _dir_key(d) and (d.get("severity") == "CRITICAL" or d.get("type") in _escalation_types)
        }

        escalated_keys = []
        reasons = []
        for leg in (options_legs or []):
            u_raw = str(leg.get("underlying", "")).upper()
            u_norm = "BANKNIFTY" if "BANK" in u_raw else "NIFTY"
            ot = str(leg.get("option_type", "")).upper()
            key = f"{u_norm}_{ot}"
            ent_p = float(leg.get("entry_prem", 0.0) or 0.0)
            cur_p = float(leg.get("curr_prem", ent_p) or ent_p)
            decay_pct = ((ent_p - cur_p) / ent_p) * 100.0 if ent_p > 0 else 0.0
            if key in prev_flagged and key in curr_flagged and decay_pct < -25.0:
                if key not in escalated_keys:
                    escalated_keys.append(key)
                    reasons.append(
                        f"FEEDBACK_ESCALATION_OVERRIDE on {key}: persisted >=2 intervals with {decay_pct:+.1f}% decay."
                    )

        curr_verdict = str(feedback.get("decay_verdict", ""))
        prev_verdict = str(prior_fb.get("decay_verdict", ""))
        # Decay split (2026-12-11, ENH-16 §7.4): only GENUINE negative decay
        # (PREMIUM_EXPANSION) increments the streak. Measured-flat resets it
        # (strict-consecutive semantics: expand->flat->expand restarts at 1).
        # NO_DECAY_DATA (unmeasured slice) HOLDS the previous streak — missing
        # evidence must neither fabricate nor erase genuine prior evidence.
        # Other verdicts (positive decay) reset. Realized-loss widening below
        # is unaffected.
        if curr_verdict == "PREMIUM_EXPANSION":
            prev_streak = int(prev_sh.get("premium_expansion_streak", 1 if prev_verdict == "PREMIUM_EXPANSION" else 0) or 0)
            streak = prev_streak + 1
        elif curr_verdict == "NO_DECAY_DATA":
            streak = int(prev_sh.get("premium_expansion_streak", 1 if prev_verdict == "PREMIUM_EXPANSION" else 0) or 0)
        else:
            streak = 0

        width_scale = 1.15
        if float(realized_fno_net or 0.0) < 0.0 or streak >= 2:
            width_scale = 1.30
            why_parts = []
            if float(realized_fno_net or 0.0) < 0.0:
                why_parts.append(f"realized_fno_net=₹{float(realized_fno_net):,.2f}<0")
            if streak >= 2:
                why_parts.append(f"PREMIUM_EXPANSION streak={streak}")
            reasons.append(f"Dynamic OTM width_scale widened 1.15x -> 1.30x ({', '.join(why_parts)}).")

        return {
            "escalated_legs": sorted(escalated_keys),
            "width_scale": width_scale,
            "premium_expansion_streak": streak,
            "reasons": reasons,
        }

    @staticmethod
    def self_healing_transitions(prior_state: Optional[Dict[str, Any]], current: Dict[str, Any],
                                 today: str) -> List[str]:
        """Telemetry lines for what CHANGED in the self-healing state since the previous interval.

        A previous state from another day counts as the default, so a condition still active in the
        morning is logged once that day. ``current["reasons"]`` itself (report text) is not altered.
        """
        prior = prior_state or {}
        prev = {}
        if str(prior.get("updated_at", ""))[:10] == today:
            prev = (prior.get("inter_interval_feedback") or {}).get("self_healing") or {}
        old_w = float(prev.get("width_scale", 1.15) or 1.15)
        new_w = float(current.get("width_scale", 1.15) or 1.15)
        old_e = set(prev.get("escalated_legs") or [])
        new_e = set(current.get("escalated_legs") or [])
        reasons = current.get("reasons") or []
        lines: List[str] = []
        if old_w != new_w:
            why = next((r for r in reasons if "width_scale" in r), "")
            why = why[why.find("("):].rstrip(".") if "(" in why else ""
            lines.append(f"Dynamic OTM width_scale {old_w:.2f}x -> {new_w:.2f}x {why}".rstrip())
        for key in sorted(new_e - old_e):
            why = next((r for r in reasons if f"OVERRIDE on {key}:" in r), f"FEEDBACK_ESCALATION_OVERRIDE on {key}")
            lines.append(f"off -> on: {why}")
        for key in sorted(old_e - new_e):
            lines.append(f"on -> off: FEEDBACK_ESCALATION_OVERRIDE on {key}")
        return lines

    @staticmethod
    def evaluate_reversal_confluence(
        option_type: str,
        spot: float,
        strike: float,
        tech_dict: Optional[Dict[str, Any]] = None,
        comp_regime: Optional[Dict[str, Any]] = None,
    ) -> Tuple[bool, str]:
        """
        TODO-P27: Checks whether a still-OTM short option wing has 3-way reversal/support confluence
        (oversold/overbought RSI or %B + OI Wall + opposing institutional Composite Flow) so Tier-1
        (1.50x / |Delta|>=0.40) avoids rolling at an intraday bottom/top. Never suppresses ITM/2.00x Tier-2.
        """
        ot = str(option_type or "").upper()
        if ot not in ("CE", "PE") or spot <= 0 or strike <= 0:
            return False, ""
        dist = (strike - spot) if ot == "CE" else (spot - strike)
        if dist <= 0.0:
            return False, ""

        tech = tech_dict or {}
        if tech.get("regime") == "NO_DATA" or tech.get("rsi") is None:
            return False, ""
        rsi = float(tech.get("rsi", 50.0))
        pct_b = float((tech.get("bollinger") or {}).get("percent_b") if (tech.get("bollinger") or {}).get("percent_b") is not None else 0.5)
        comp = comp_regime or {}
        comp_score = float(comp.get("composite_score", 0.0) or 0.0)
        comps = comp.get("components") or {}
        put_wall = float(comps.get("put_wall", 0.0) or 0.0)
        call_wall = float(comps.get("call_wall", 0.0) or 0.0)

        if ot == "PE":
            oversold = (rsi <= 32.0) or (pct_b <= 0.10)
            at_put_wall = (put_wall > 0 and abs(put_wall - spot) / spot <= 0.10 and spot >= put_wall - 25.0)
            bullish_flow = (comp_score >= 25.0)
            if oversold and at_put_wall and bullish_flow:
                return True, f"REVERSAL_SUPPORT_HOLD (RSI {rsi:.1f}, %B {pct_b:.2f}, PutWall {put_wall:,.0f}, Flow {comp_score:+.1f})"
        else:
            overbought = (rsi >= 68.0) or (pct_b >= 0.90)
            at_call_wall = (call_wall > 0 and abs(call_wall - spot) / spot <= 0.10 and spot <= call_wall + 25.0)
            bearish_flow = (comp_score <= -25.0)
            if overbought and at_call_wall and bearish_flow:
                return True, f"REVERSAL_RESISTANCE_HOLD (RSI {rsi:.1f}, %B {pct_b:.2f}, CallWall {call_wall:,.0f}, Flow {comp_score:+.1f})"

        return False, ""

    @staticmethod
    def append_journal(feedback: Dict[str, Any], base_dir: Optional[str] = None):
        """Appends feedback record to the daily rolling journal."""
        now = now_ist()
        out_dir = base_dir or os.path.join(
            os.getenv("LOGS_BASE_DIR") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs"),
            now.strftime("%Y"),
            now.strftime("%m"),
            now.strftime("%Y%m%d")
        )
        os.makedirs(out_dir, exist_ok=True)
        journal_path = os.path.join(out_dir, f"feedback_journal_{now.strftime('%Y%m%d')}.json")
        try:
            records = []
            if os.path.exists(journal_path):
                with open(journal_path, "r", encoding="utf-8") as f:
                    records = json.load(f)
                if not isinstance(records, list):
                    records = []
            records.append({
                "recorded_at": now.strftime("%Y-%m-%d %H:%M:%S"),
                "feedback": feedback
            })
            atomic_write_json(journal_path, records)
        except (OSError, json.JSONDecodeError, ValueError, TypeError) as exc:
            logging.getLogger("sutrana").debug("Failed to append feedback journal %s: %s", journal_path, exc)

    @staticmethod
    def evaluate_horizon_feedback(
        paper_legs: Optional[List[Dict[str, Any]]] = None,
        active_legs: Optional[List[Dict[str, Any]]] = None,
        horizon_stats: Optional[List[Dict[str, Any]]] = None,
        vix_val: Optional[float] = None,
        composite_score: float = 0.0,
        spot_map: Optional[Dict[str, float]] = None,
    ) -> Dict[str, Any]:
        """
        ENH-14 Phase 2: Evaluates per-horizon (W0, W1, M1, M2) decay & containment
        and checks PAPER -> ACTIVE Signal/Time Promotion readiness.
        """
        spots = spot_map or {}
        stats_map = {
            (str(s.get("horizon_tag", "")).upper(), str(s.get("underlying", "")).upper()): s
            for s in (horizon_stats or [])
        }
        grouped: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
        for leg in (paper_legs or []):
            key = (str(leg.get("horizon_tag", "W1")).upper(), str(leg.get("underlying", "NIFTY")).upper())
            grouped.setdefault(key, []).append(leg)

        # V-49: Conjunctive & regime-aware volatility opportunity gate (never OR)
        vol_opp = (vix_val is not None and float(vix_val) >= 16.5 and abs(float(composite_score or 0.0)) <= 30.0)
        horizon_summaries: List[Dict[str, Any]] = []
        promotion_signals: List[Dict[str, Any]] = []

        for (h_tag, u_norm), legs in sorted(grouped.items()):
            spot_ref = float(spots.get(u_norm) or 0.0)
            ce_legs = [l for l in legs if str(l.get("option_type", "")).upper() == "CE"]
            pe_legs = [l for l in legs if str(l.get("option_type", "")).upper() == "PE"]
            ce_k = min((float(l["strike_price"]) for l in ce_legs), default=0.0)
            pe_k = max((float(l["strike_price"]) for l in pe_legs), default=0.0)
            contained = True
            if spot_ref > 0 and ce_k > 0 and pe_k > 0:
                contained = (pe_k < spot_ref < ce_k)

            decays = []
            for l in legs:
                ep = float(l.get("entry_prem") or 0.0)
                cp = float(l.get("curr_prem") or ep)
                if ep > 0:
                    decays.append(((ep - cp) / ep) * 100.0)
            avg_decay = round(sum(decays) / len(decays), 2) if decays else 0.0

            st = stats_map.get((h_tag, u_norm), {})
            n_samples = int(st.get("sample_count", 0))
            win_rate = float(st.get("containment_win_rate", 0.0))
            wilson_low = float(st.get("wilson_low_pct", 0.0))
            expectancy_inr = float(st.get("expectancy_inr", 0.0))
            stats_ready = bool(st.get("promotion_ready", 0))
            promo_ready = (n_samples >= 30 and stats_ready and expectancy_inr > 0 and vol_opp and contained)

            reason = (
                f"SIGNAL_PROMOTION_READY ({h_tag} {u_norm}: WilsonLow {wilson_low:.1f}% over {n_samples} closed trades, Expectancy ₹{expectancy_inr:+,.0f})"
                if promo_ready
                else f"Tracking {h_tag} {u_norm} (Closed={n_samples}/30, Contained={contained}, MTM Decay={avg_decay:+.1f}%)"
            )
            horizon_summaries.append({
                "horizon_tag": h_tag,
                "underlying": u_norm,
                "contained": contained,
                "decay_pct": avg_decay,
                "promotion_ready": promo_ready,
                "reason": reason,
            })
            if promo_ready:
                promotion_signals.append({
                    "horizon_tag": h_tag,
                    "underlying": u_norm,
                    "trigger": "SIGNAL_PROMOTION",
                    "reason": reason,
                })

        return {
            "horizon_summaries": horizon_summaries,
            "promotion_signals": promotion_signals,
            "vol_opportunity": vol_opp,
        }

    @staticmethod
    def compare_horizon_vs_baseline(
        horizon_stats: List[Dict[str, Any]],
        baseline_expectancy_inr: float = 0.0,
    ) -> List[Dict[str, Any]]:
        """ENH-16 WP-G: Compares each horizon's closed-trade expectancy against a fixed-0.20Δ baseline strangle."""
        out = []
        base_exp = float(baseline_expectancy_inr or 0.0)
        for hs in (horizon_stats or []):
            h_exp = float(hs.get("expectancy_inr") or 0.0)
            excess = round(h_exp - base_exp, 2)
            out.append({
                "horizon_tag": hs.get("horizon_tag", ""),
                "underlying": hs.get("underlying", "NIFTY"),
                "sample_count": int(hs.get("sample_count") or 0),
                "horizon_expectancy_inr": round(h_exp, 2),
                "baseline_expectancy_inr": round(base_exp, 2),
                "excess_expectancy_inr": excess,
                "beats_baseline": excess > 0.0 and int(hs.get("sample_count") or 0) >= 30,
            })
        return out


feedback_loop = InterIntervalFeedbackLoop()
