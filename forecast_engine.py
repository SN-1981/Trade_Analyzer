#!/usr/bin/env python3
"""
========================================================================================
CLOSED-LOOP FORECASTING & ADAPTIVE VERIFICATION ENGINE (PHASE 2)
========================================================================================
Features:
1. 08:45 PM Overnight Gap Prediction Engine:
   Predicts domestic opening gap points (Delta S_gap) and expected opening band.
2. 09:02 AM / 09:15 AM Morning Realization Reconciliation:
   Audits actual opening spot vs 08:45 PM forecast.
3. Dual Accuracy Verification Metrics:
   - Directional Hit Rate (Sign Match 1/0)
   - Amplitude Accuracy % (Bounded error relative to historical benchmark volatility)
   - Composite Success Score (CSS %)
4. Continuous Closed-Loop Learning:
   - Computes prediction error epsilon = Realized - Predicted.
   - Updates exponentially smoothed bias offset: mu_err(t+1) = (1 - alpha)*mu_err(t) + alpha*epsilon.
   - Adjusts prediction bounds based on rolling 7-day CSS %.
5. Renders Forecast Accuracy & Self-Correction Audit Tables.
========================================================================================
"""

import math
from datetime import datetime, timedelta, timezone
from typing import Dict, Any, List, Optional, Tuple
from ist_clock import now_ist  # sweep: single IST clock

IST_OFFSET = timezone(timedelta(hours=5, minutes=30))


GANN_DEFAULT_REFERENCE = 18800.0
GANN_DEFAULT_RINGS = 3
GANN_TOLERANCE_PCT = 0.5


class GannSquare9:
    """
    Deterministic Gann Square of 9 geometric support/resistance & strangle strike anchor.
    Operates purely on sqrt-price spirals anchored to a structural reference price,
    providing bounded proximity damping without diluting core VWAP/OI/Macro factors.
    """

    ANGLE_STEP = 0.25  # 45-degree ordinal/cardinal increment on the Gann wheel (2.0 = full 360 deg ring)

    @classmethod
    def nearest_gann_levels(
        cls,
        spot: float,
        ref_price: float = GANN_DEFAULT_REFERENCE,
        rings_out: int = GANN_DEFAULT_RINGS
    ) -> Dict[str, Any]:
        """
        Finds the nearest Gann support (<= spot) and resistance (>= spot) on the continuous
        wheel anchored to `ref_price`, centered around `spot` so arbitrary index levels work.
        """
        safe_spot = max(1.0, float(spot))
        safe_ref = max(1.0, float(ref_price))
        sqrt_ref = math.sqrt(safe_ref)
        sqrt_spot = math.sqrt(safe_spot)

        # Center the ring window on the step nearest to current spot on the ref_price wheel
        center_k = round((sqrt_spot - sqrt_ref) / cls.ANGLE_STEP)
        half_span = max(8, int(rings_out) * 4)

        candidates: List[Dict[str, Any]] = []
        for k in range(center_k - half_span, center_k + half_span + 1):
            root_val = sqrt_ref + (k * cls.ANGLE_STEP)
            if root_val <= 0:
                continue
            px = round(root_val * root_val, 2)
            angle_deg = (k * 45) % 360
            candidates.append({
                "step": k,
                "angle_deg": angle_deg,
                "kind": "CARDINAL" if angle_deg % 90 == 0 else "ORDINAL",
                "price": px,
            })

        supports = [c for c in candidates if c["price"] <= safe_spot]
        resistances = [c for c in candidates if c["price"] >= safe_spot]

        sup = max(supports, key=lambda c: c["price"]) if supports else candidates[0]
        res = min(resistances, key=lambda c: c["price"]) if resistances else candidates[-1]

        dist_sup_pct = round(((safe_spot - sup["price"]) / safe_spot) * 100.0, 2)
        dist_res_pct = round(((res["price"] - safe_spot) / safe_spot) * 100.0, 2)

        # Nearest 50-pt strike guidance for short strangle wings
        call_strike_floor = int(math.ceil(res["price"] / 50.0) * 50)
        put_strike_ceil = int(math.floor(sup["price"] / 50.0) * 50)

        return {
            "spot": round(safe_spot, 2),
            "ref_price": safe_ref,
            "gann_support": sup["price"],
            "gann_support_angle": sup["angle_deg"],
            "gann_resistance": res["price"],
            "gann_resistance_angle": res["angle_deg"],
            "dist_to_support_pct": dist_sup_pct,
            "dist_to_resistance_pct": dist_res_pct,
            "gann_strike_guidance": f"Sell Call >= {call_strike_floor:,} | Sell Put <= {put_strike_ceil:,}",
        }

    @classmethod
    def gap_modifier_from_gann(
        cls,
        gann_state: Dict[str, Any],
        raw_predicted_gap: float,
        tolerance_pct: float = GANN_TOLERANCE_PCT,
        fld_opening_bias: str = "FLD_FADE_NEUTRAL",
        vwap_spread_pts: float = 0.0
    ) -> Tuple[float, str]:
        """
        ENH-08: Context-aware Gann proximity damping.
        Applies a strictly bounded (+-8.0 pts max) proximity damping modifier when the projected
        opening level approaches a Gann Square of 9 Support/Resistance within `tolerance_pct`.
        NEW: Suppresses resistance fade when FLD=FLD_BULLISH_GO AND vwap_spread_pts > 0 (breakout alignment).
             Suppresses support bounce when FLD=FLD_BEARISH_GO AND vwap_spread_pts < 0 (breakdown alignment).
        Preserves core VWAP / Heavyweights / Futures / PCR / Macro signals undiluted.
        """
        spot = float(gann_state.get("spot", 0.0) or 0.0)
        sup = float(gann_state.get("gann_support", 0.0) or 0.0)
        res = float(gann_state.get("gann_resistance", 0.0) or 0.0)
        if spot <= 0 or sup <= 0 or res <= 0:
            return 0.0, "CLEAR_CORRIDOR"

        projected = spot + float(raw_predicted_gap)
        tol = max(0.05, float(tolerance_pct))

        res_dist_pct = abs(res - projected) / spot * 100.0
        sup_dist_pct = abs(projected - sup) / spot * 100.0

        if raw_predicted_gap > 0 and res_dist_pct <= tol:
            # ENH-08: Suppress fade when cycle/VWAP confirm breakout
            if str(fld_opening_bias) == "FLD_BULLISH_GO" and float(vwap_spread_pts) > 0:
                return 0.0, f"BREAKOUT_ALIGNMENT_OVERRIDE (₹{res:,.0f} resistance skipped)"
            # Approaching Gann Resistance from below: mild upside fade (-5 to -8 pts)
            strength = max(0.0, 1.0 - (res_dist_pct / tol))
            mod = round(-(5.0 + 3.0 * strength), 2)
            return mod, f"NEAR_GANN_RESISTANCE (₹{res:,.0f})"
        if raw_predicted_gap < 0 and sup_dist_pct <= tol:
            # ENH-08: Suppress bounce when cycle/VWAP confirm breakdown
            if str(fld_opening_bias) == "FLD_BEARISH_GO" and float(vwap_spread_pts) < 0:
                return 0.0, f"BREAKDOWN_ALIGNMENT_OVERRIDE (₹{sup:,.0f} support skipped)"
            # Approaching Gann Support from above: mild downside cushion (+5 to +8 pts)
            strength = max(0.0, 1.0 - (sup_dist_pct / tol))
            mod = round(5.0 + 3.0 * strength, 2)
            return mod, f"NEAR_GANN_SUPPORT (₹{sup:,.0f})"

        return 0.0, "CLEAR_CORRIDOR"


class ForecastEngine:
    """
    Mathematical forecasting and self-calibrating feedback evaluation engine.
    """

    ALPHA_BIAS = 0.15          # Exponential smoothing rate for systematic prediction bias
    DEFAULT_SIGMA = 120.0      # Baseline Nifty daily gap standard deviation in points

    @classmethod
    def garch11_sigma(
        cls,
        residuals: List[float],
        alpha: float = 0.10,
        beta: float = 0.85,
        base_sigma: float = DEFAULT_SIGMA,
    ) -> float:
        """
        Deterministic GARCH(1,1) conditional volatility estimator:
        sigma_t^2 = omega + alpha * eps_{t-1}^2 + beta * sigma_{t-1}^2.
        Captures volatility clustering without external dependencies.
        """
        if not residuals:
            return round(float(base_sigma), 2)
        long_var = float(base_sigma) ** 2
        omega = max(1e-6, (1.0 - alpha - beta) * long_var)
        var_t = long_var
        for eps in residuals:
            e_val = float(eps)
            var_t = omega + alpha * (e_val * e_val) + beta * var_t
        sigma = math.sqrt(max(1.0, var_t))
        return round(max(40.0, min(450.0, sigma)), 2)

    @classmethod
    def generate_overnight_gap_forecast(
        cls,
        nifty_spot: float,
        nifty_fut: float,
        basis: float,
        gift_nifty_price: Optional[float],
        global_macro: Dict[str, float],
        iv_skew: float,
        rolling_bias_offset: float = 0.0,
        forecast_id: Optional[str] = None,
        heavyweights_confluence: Optional[Dict[str, Any]] = None,
        futures_buildup: Optional[Dict[str, Any]] = None,
        vwap_spread_pct: float = 0.0,
        pcr_oi: float = 1.05,
        gann_reference_price: float = GANN_DEFAULT_REFERENCE,
        gann_rings_out: int = GANN_DEFAULT_RINGS,
        gann_tolerance_pct: float = GANN_TOLERANCE_PCT,
        close_series: Optional[List[float]] = None,
        india_vix: Optional[float] = None,
    ) -> Dict[str, Any]:
        """
        Generates overnight gap forecast at 08:45 PM IST for next-day opening (09:02 AM / 09:15 AM).
        Multi-Factor Institutional Model:
        Predicted_Gap = 0.30*GIFT_spread + 0.15*Basis + 0.15*Macro_shift + S_Heavyweights + S_Futures + Delta_VWAP + S_PCR - IV_skew + mu_err
        """
        # 1. GIFT Nifty spread vs domestic close
        gift_source = "LIVE_GIFT" if (gift_nifty_price and float(gift_nifty_price) > 0) else "FUT_BASIS_FALLBACK"
        gift_price = float(gift_nifty_price) if gift_nifty_price and gift_nifty_price > 0 else (nifty_spot + basis)
        gift_spread = gift_price - nifty_spot

        # 2. Global Macro score points
        # US10Y up = negative gap; Brent up = negative gap; DXY up = negative gap
        macro_pts = 0.0
        us10y_chg = float(global_macro.get("us_10y_change_bp", 0.0))    # in basis points
        brent_pct = float(global_macro.get("brent_pct", 0.0))          # in %
        dxy_pct = float(global_macro.get("dxy_pct", 0.0))              # in %

        macro_pts -= us10y_chg * 2.5     # 10 bps rise in 10Y ~ -25 pts Nifty
        macro_pts -= brent_pct * 12.0     # 1% rise in Brent ~ -12 pts Nifty
        macro_pts -= dxy_pct * 15.0       # 1% rise in DXY ~ -15 pts Nifty

        # 3. Heavyweights Confluence (Top 10 Pillars controlling >60% of Nifty)
        hw_score = 0.0
        if heavyweights_confluence and isinstance(heavyweights_confluence, dict):
            hw_score = float(heavyweights_confluence.get("score", heavyweights_confluence.get("confluence_score", 0.0)))
        hw_pts = (hw_score / 100.0) * 30.0

        # 4. Futures 4-Quadrant Buildup (Institutional Positioning)
        fut_score = 0.0
        if futures_buildup and isinstance(futures_buildup, dict):
            fut_score = float(futures_buildup.get("score", 0.0))
            if fut_score == 0.0:
                regime = str(futures_buildup.get("regime", "")).upper()
                if "LONG_BUILDUP" in regime:
                    fut_score = 50.0
                elif "SHORT_COVERING" in regime:
                    fut_score = 25.0
                elif "SHORT_BUILDUP" in regime:
                    fut_score = -50.0
                elif "LONG_UNWINDING" in regime:
                    fut_score = -30.0
        fut_pts = (fut_score / 100.0) * 20.0

        # 5. VWAP Closing Deviation (Institutional late-session discount/premium)
        vwap_sp = float(vwap_spread_pct)
        vwap_pts = max(-30.0, min(30.0, vwap_sp * 25.0))

        # 6. Options PCR Open Interest Skew (Institutional Writing Floor)
        safe_pcr = float(pcr_oi) if pcr_oi and pcr_oi > 0 else 1.05
        pcr_pts = max(-12.0, min(12.0, (safe_pcr - 1.05) * 30.0))

        # 7. Model Synthesis (Core Multi-Factor Weights Preserved Undiluted)
        raw_predicted_gap = (
            (0.30 * gift_spread) + 
            (0.15 * basis) + 
            (0.15 * macro_pts) +
            hw_pts +
            fut_pts +
            vwap_pts +
            pcr_pts - 
            (iv_skew * 5.0) + 
            float(rolling_bias_offset)
        )

        # 7B+8. Cycle Regime first (needed for ENH-08 Gann context), then Gann, then band
        # 8. Band estimation (scaled by Hurst persistence regime when close_series available; gap_pts untouched)
        cycle_info: Dict[str, Any] = {}
        bw_factor = 1.0
        if close_series:
            try:
                from cycle_regime_analyzer import CycleRegimeAnalyzer
                cycle_info = CycleRegimeAnalyzer.analyze(close_series)
                bw_factor = float(cycle_info.get("band_width_factor", 1.0))
            except Exception:
                cycle_info = {}
                bw_factor = 1.0

        # 7B. Gann Square of 9 Strike Anchoring & Bounded Proximity Guard (ENH-08: context-aware)
        gann_state = GannSquare9.nearest_gann_levels(
            spot=nifty_spot,
            ref_price=gann_reference_price,
            rings_out=gann_rings_out
        )
        # ENH-08: pass FLD bias and VWAP pts so breakout alignment suppresses Gann fade
        _fld_bias_for_gann = str(cycle_info.get("fld_opening_bias", "FLD_FADE_NEUTRAL")) if cycle_info else "FLD_FADE_NEUTRAL"
        _vwap_pts_for_gann = max(-30.0, min(30.0, float(vwap_spread_pct) * 25.0))
        gann_mod_pts, gann_prox_status = GannSquare9.gap_modifier_from_gann(
            gann_state=gann_state,
            raw_predicted_gap=raw_predicted_gap,
            tolerance_pct=gann_tolerance_pct,
            fld_opening_bias=_fld_bias_for_gann,
            vwap_spread_pts=_vwap_pts_for_gann
        )
        predicted_gap = round(raw_predicted_gap + gann_mod_pts, 2)

        # E-05: Factor attribution diff — individual factor contributions and top-3 by |delta|
        factor_contribs = [
            {"factor": "GIFT_spread", "delta_pts": round(0.30 * float(gift_spread), 2)},
            {"factor": "Basis", "delta_pts": round(0.15 * float(basis), 2)},
            {"factor": "Macro", "delta_pts": round(0.15 * float(macro_pts), 2)},
            {"factor": "Heavyweights", "delta_pts": round(float(hw_pts), 2)},
            {"factor": "Futures", "delta_pts": round(float(fut_pts), 2)},
            {"factor": "VWAP", "delta_pts": round(float(vwap_pts), 2)},
            {"factor": "PCR", "delta_pts": round(float(pcr_pts), 2)},
            {"factor": "Gann_Modifier", "delta_pts": round(float(gann_mod_pts), 2)},
        ]
        factor_attribution = sorted(factor_contribs, key=lambda c: abs(c["delta_pts"]), reverse=True)[:3]
        top_factor_delta_pts = round(sum(c["delta_pts"] for c in factor_attribution), 2)

        effective_sigma = cls.DEFAULT_SIGMA
        _vix_used = None
        if india_vix is not None:
            try:
                _v = float(india_vix)
                if _v > 0:
                    _v_clamped = max(8.0, min(60.0, _v))
                    _vix_sigma_pts = float(nifty_spot) * (_v_clamped / 100.0) / math.sqrt(252.0)
                    effective_sigma = round(0.65 * cls.DEFAULT_SIGMA + 0.35 * _vix_sigma_pts, 2)
                    _vix_used = round(_v, 2)
            except (TypeError, ValueError):
                pass
        half_band = 0.50 * effective_sigma * bw_factor
        band_low = round(nifty_spot + predicted_gap - half_band, 2)
        band_high = round(nifty_spot + predicted_gap + half_band, 2)

        if predicted_gap > 35.0:
            bias = "BULLISH_GAP_UP"
            conf = min(88.0, round(60.0 + (abs(predicted_gap) * 0.15), 1))
        elif predicted_gap < -35.0:
            bias = "BEARISH_GAP_DOWN"
            conf = min(88.0, round(60.0 + (abs(predicted_gap) * 0.15), 1))
        else:
            bias = "FLAT_EQUILIBRIUM"
            conf = 65.0

        return {
            "forecast_id": forecast_id or f"FCST_{int(nifty_spot)}",
            "forecast_type": "OVERNIGHT_GAP",
            "predicted_gap_pts": predicted_gap,
            "predicted_band_low": band_low,
            "predicted_band_high": band_high,
            "directional_bias": bias,
            "confidence_score": conf,
            "bias_offset_applied": round(rolling_bias_offset, 2),
            "gift_source": gift_source,
            "gift_spread": round(gift_spread, 2),
            "basis_points": round(float(basis), 2),          # ENH-23: stored so learning sees every model term
            "iv_skew_points": round(-(iv_skew * 5.0), 2),    # ENH-23: signed contribution to the gap
            "macro_points": round(macro_pts, 2),
            "heavyweights_points": round(hw_pts, 2),
            "futures_buildup_points": round(fut_pts, 2),
            "vwap_spread_points": round(vwap_pts, 2),
            "pcr_points": round(pcr_pts, 2),
            "gann_support": gann_state["gann_support"],
            "gann_resistance": gann_state["gann_resistance"],
            "gann_support_angle": gann_state["gann_support_angle"],
            "gann_resistance_angle": gann_state["gann_resistance_angle"],
            "gann_gap_modifier_pts": gann_mod_pts,
            "gann_proximity_status": gann_prox_status,
            "gann_strike_guidance": gann_state["gann_strike_guidance"],
            "factor_attribution": factor_attribution,
            "top_factor_delta_pts": top_factor_delta_pts,
            "hurst_exponent": cycle_info.get("hurst_exponent"),
            "hurst_regime": cycle_info.get("hurst_regime"),
            "band_width_factor": bw_factor,
            "fld_value": cycle_info.get("fld_value"),
            "fld_opening_bias": cycle_info.get("fld_opening_bias"),
            "vix_used": _vix_used,
            "effective_sigma_pts": effective_sigma,
            "status": "PENDING"
        }

    @classmethod
    def quantile_bands(cls, error_history: List[float]) -> Dict[str, float]:
        """
        E-04: Empirical quantile bands around recent forecast errors.

        Returns a dict with keys ``low`` and ``high`` (in pts) representing the
        normal-approximation band (mean ± 1.645 * SE) used for conformal band
        calibration.  Falls back to a zero band when there is no usable history.
        """
        clean = []
        for e in (error_history or []):
            try:
                v = float(e)
            except (TypeError, ValueError):
                continue  # non-numeric entries are not usable history
            if abs(v) <= 250.0:
                clean.append(v)
        n = len(clean)
        if n < 2:
            return {"low": 0.0, "high": 0.0}
        c = sum(clean) / n
        var_e = sum((x - c) ** 2 for x in clean) / max(1, n - 1)
        se = math.sqrt(max(0.0, var_e / n))
        if se > 0.0:
            low = round(c - 1.645 * se, 2)
            high = round(c + 1.645 * se, 2)
        else:
            low = round(c, 2)
            high = round(c, 2)
        return {"low": low, "high": high}

    @classmethod
    def compute_gated_bias_offset(
        cls,
        error_history: List[float],
        prior_bias: float = 0.0,
    ) -> Dict[str, Any]:
        """
        V-21: Significance-gated bias offset update.
        Applies learned bias offset only when clean sample size n >= 30 and |mean error| > 2 * SE;
        otherwise returns offset = 0.0. Always clamps to [-25, +25].
        """
        clean = [float(e) for e in (error_history or []) if abs(float(e)) <= 250.0]
        n = len(clean)
        if n < 30:
            return {"offset": 0.0, "significant": False, "n": n, "mean_error": None, "se": None}
        mean_e = sum(clean) / n
        var_e = sum((x - mean_e) ** 2 for x in clean) / max(1, n - 1)
        se_e = math.sqrt(max(0.0, var_e) / n)
        if se_e > 0.0 and abs(mean_e) > 2.0 * se_e:
            raw = ((1.0 - cls.ALPHA_BIAS) * float(prior_bias)) + (cls.ALPHA_BIAS * mean_e)
            return {
                "offset": round(max(-25.0, min(25.0, raw)), 2),
                "significant": True,
                "n": n,
                "mean_error": round(mean_e, 3),
                "se": round(se_e, 3),
            }
        if se_e == 0.0 and abs(mean_e) > 0.0:
            raw = ((1.0 - cls.ALPHA_BIAS) * float(prior_bias)) + (cls.ALPHA_BIAS * mean_e)
            return {
                "offset": round(max(-25.0, min(25.0, raw)), 2),
                "significant": True,
                "n": n,
                "mean_error": round(mean_e, 3),
                "se": 0.0,
            }
        return {"offset": 0.0, "significant": False, "n": n, "mean_error": round(mean_e, 3), "se": round(se_e, 3)}

    @classmethod
    def evaluate_realized_forecast(
        cls,
        forecast: Dict[str, Any],
        realized_spot: float,
        previous_close: float,
        benchmark_sigma: float = DEFAULT_SIGMA,
        recent_errors: Optional[List[float]] = None,
    ) -> Dict[str, Any]:
        """
        Reconciles the realized opening spot at 09:02 AM / 09:15 AM against prior forecast.
        Computes Directional Hit, Amplitude Accuracy %, Composite Success Score, and next Bias Offset.
        """
        realized_gap = round(float(realized_spot) - float(previous_close), 2)
        predicted_gap = float(forecast.get("predicted_gap_pts", 0.0))
        fcst_id = forecast.get("forecast_id", "FCST_UNKNOWN")

        # 1. Error calculation
        error_pts = round(realized_gap - predicted_gap, 2)
        abs_error = round(abs(error_pts), 2)

        # 2. V-51: Directional Accuracy (Sign Match strictly on non-flat days |realized_gap| > 30 pts)
        is_flat_day = abs(realized_gap) <= 30.0
        if (not is_flat_day) and ((realized_gap > 0 and predicted_gap > 0) or (realized_gap < 0 and predicted_gap < 0)):
            directional_hit = 1
        else:
            directional_hit = 0

        # 3. Amplitude Accuracy % (Bounded Relative Precision)
        # Error == 0 -> 100%; Error >= 2*sigma -> 0%
        amp_acc = max(0.0, round((1.0 - (abs_error / (2.0 * benchmark_sigma))) * 100.0, 2))

        # 4. Composite Success Score (CSS %)
        css = round((0.50 * (directional_hit * 100.0)) + (0.50 * amp_acc), 2)

        # 5. Significance-Gated Bias Update (V-21: outage >250 pts holds prior; otherwise requires n >= 30 & |mean| > 2*SE; clamped [-25, +25])
        prior_bias = float(forecast.get("bias_offset_applied", 0.0))
        outage_gated = abs(error_pts) > 250.0
        if outage_gated:
            bias_gated = True
            new_bias = round(max(-25.0, min(25.0, prior_bias)), 2)
        else:
            err_hist = list(recent_errors if recent_errors is not None else (forecast.get("recent_errors") or [])) + [error_pts]
            gate_res = cls.compute_gated_bias_offset(err_hist, prior_bias=prior_bias)
            new_bias = gate_res["offset"]
            bias_gated = not gate_res["significant"]

        notes = f"Realized Gap: {realized_gap:+.2f} pts vs Pred: {predicted_gap:+.2f} pts | Error: {error_pts:+.2f} pts"

        return {
            "forecast_id": fcst_id,
            "realized_spot": round(float(realized_spot), 2),
            "realized_gap_pts": realized_gap,
            "is_flat_day": 1 if is_flat_day else 0,
            "is_up_day": 1 if realized_gap > 0 else 0,
            "absolute_error_pts": abs_error,
            "directional_hit": directional_hit,
            "amplitude_accuracy_pct": amp_acc,
            "composite_success_score": css,
            "new_bias_offset": new_bias,
            "bias_gated": bias_gated,
            "notes": notes
        }

    @classmethod
    def calculate_rolling_metrics(
        cls,
        recent_evaluations: List[Dict[str, Any]],
        current_bias_offset: float = 0.0
    ) -> Dict[str, Any]:
        """Calculates rolling 7-day and 30-day forecast accuracy metrics."""
        if not recent_evaluations:
            return {
                "total_forecasts": 0,
                "directional_accuracy_7d": None,
                "amplitude_accuracy_7d": None,
                "composite_success_7d": None,
                "directional_accuracy_30d": None,
                "composite_success_30d": None,
                "all_time_hit_rate": None,
                "directional_accuracy_nonflat_pct": None,
                "flat_day_rate_pct": None,
                "base_rate_up_pct": None,
                "current_bias_offset": round(current_bias_offset, 2),
                "ci_95_low": None,
                "ci_95_high": None,
                "naive_zero_mae": None,
                "model_mae": None,
                "skill_score": None,
                "brier_score": None,
                "pinball_loss": None,
                "interval_coverage_pct": None,
            }

        evals_7d = recent_evaluations[:7]
        evals_30d = recent_evaluations[:30]

        dir_7d = round((sum(e["directional_hit"] for e in evals_7d) / len(evals_7d)) * 100.0, 2)
        amp_7d = round(sum(e["amplitude_accuracy_pct"] for e in evals_7d) / len(evals_7d), 2)
        css_7d = round(sum(e["composite_success_score"] for e in evals_7d) / len(evals_7d), 2)

        dir_30d = round((sum(e["directional_hit"] for e in evals_30d) / len(evals_30d)) * 100.0, 2)
        css_30d = round(sum(e["composite_success_score"] for e in evals_30d) / len(evals_30d), 2)

        n_tot = len(recent_evaluations)
        hits_tot = sum(int(e.get("directional_hit", 0) or 0) for e in recent_evaluations)
        all_dir = round((hits_tot / n_tot) * 100.0, 2)
        flat_days = sum(1 for e in recent_evaluations if abs(float(e.get("realized_gap_pts", 0.0) or 0.0)) <= 30.0)
        flat_day_rate_pct = round((flat_days / n_tot) * 100.0, 2)
        nonflat_evals = [e for e in recent_evaluations if abs(float(e.get("realized_gap_pts", 0.0) or 0.0)) > 30.0]
        dir_nonflat_pct = (
            round((sum(int(e.get("directional_hit", 0) or 0) for e in nonflat_evals) / len(nonflat_evals)) * 100.0, 2)
            if nonflat_evals else None
        )
        up_days = sum(1 for e in recent_evaluations if float(e.get("realized_gap_pts", 0.0) or 0.0) > 0.0)
        base_rate_up_pct = round((up_days / n_tot) * 100.0, 2)
        # V-20: Wilson 95% score interval
        p_hat = hits_tot / n_tot
        z = 1.96
        denom = 1.0 + (z * z) / n_tot
        center = (p_hat + (z * z) / (2.0 * n_tot)) / denom
        half = (z * math.sqrt((p_hat * (1.0 - p_hat) + (z * z) / (4.0 * n_tot)) / n_tot)) / denom
        ci_low = round(max(0.0, (center - half) * 100.0), 1)
        ci_high = round(min(100.0, (center + half) * 100.0), 1)

        abs_errs = [abs(float(e.get("absolute_error_pts", 0.0) or 0.0)) for e in recent_evaluations]
        real_gaps = [abs(float(e.get("realized_gap_pts", 0.0) or 0.0)) for e in recent_evaluations]
        model_mae = round(sum(abs_errs) / n_tot, 2) if n_tot > 0 else None
        naive_mae = round(sum(real_gaps) / n_tot, 2) if n_tot > 0 else None
        skill_score = round(1.0 - (model_mae / naive_mae), 4) if (naive_mae and naive_mae > 0 and model_mae is not None) else None

        # Proper Brier score for directional probability (p=0.5 if confidence absent)
        brier_terms = []
        pinball_terms = []
        covered_hits = 0
        for e in recent_evaluations:
            conf = float(e.get("confidence_score", 50.0) or 50.0) / 100.0
            conf = max(0.05, min(0.95, conf))
            y = 1.0 if int(e.get("directional_hit", 0) or 0) == 1 else 0.0
            brier_terms.append((conf - y) ** 2)

            # V-22: Pinball loss across q in {0.10, 0.50, 0.90} + interval coverage
            real_g = float(e.get("realized_gap_pts", 0.0) or 0.0)
            pred_g = float(e.get("predicted_gap_pts", real_g - float(e.get("absolute_error_pts", 0.0) or 0.0)) or 0.0)
            sig = max(25.0, float(e.get("expected_sigma_pts", 100.0) or 100.0))
            lo_b = float(e.get("lower_band_pts", pred_g - 1.645 * sig))
            hi_b = float(e.get("upper_band_pts", pred_g + 1.645 * sig))
            if lo_b <= real_g <= hi_b:
                covered_hits += 1
            for q_lvl, q_hat in ((0.10, lo_b), (0.50, pred_g), (0.90, hi_b)):
                diff_q = real_g - q_hat
                pinball_terms.append(max(q_lvl * diff_q, (q_lvl - 1.0) * diff_q))

        brier_score = round(sum(brier_terms) / len(brier_terms), 4) if brier_terms else None
        pinball_loss = round(sum(pinball_terms) / len(pinball_terms), 2) if pinball_terms else None
        interval_coverage_pct = round((covered_hits / n_tot) * 100.0, 2) if n_tot > 0 else None

        return {
            "total_forecasts": n_tot,
            "directional_accuracy_7d": dir_7d,
            "amplitude_accuracy_7d": amp_7d,
            "composite_success_7d": css_7d,
            "directional_accuracy_30d": dir_30d,
            "composite_success_30d": css_30d,
            "all_time_hit_rate": all_dir,
            "directional_accuracy_nonflat_pct": dir_nonflat_pct,
            "flat_day_rate_pct": flat_day_rate_pct,
            "base_rate_up_pct": base_rate_up_pct,
            "current_bias_offset": round(current_bias_offset, 2),
            "ci_95_low": ci_low,
            "ci_95_high": ci_high,
            "naive_zero_mae": naive_mae,
            "model_mae": model_mae,
            "skill_score": skill_score,
            "brier_score": brier_score,
            "pinball_loss": pinball_loss,
            "interval_coverage_pct": interval_coverage_pct,
        }

    @classmethod
    def evaluate_pre_market_lock_convergence(
        cls,
        indicative_spot_0902: float,
        locked_spot_0910: float,
        gift_nifty_price: Optional[float] = None,
        prev_decisions_0902: Optional[List[Dict[str, Any]]] = None,
        current_decisions_0910: Optional[List[Dict[str, Any]]] = None
    ) -> Dict[str, Any]:
        """
        Audits 09:10 AM locked pre-market equilibrium against 09:02 AM indicative discovery.
        Detects order matching convergence velocity, GIFT anticipation spread,
        and stock action directive migrations before 09:15:00 AM market open.
        """
        delta_pts = locked_spot_0910 - indicative_spot_0902 if indicative_spot_0902 > 0 else 0.0
        velocity_pct = (delta_pts / indicative_spot_0902 * 100.0) if indicative_spot_0902 > 0 else 0.0
        anticipation_spread = (gift_nifty_price - locked_spot_0910) if gift_nifty_price and gift_nifty_price > 0 else 0.0

        flips = []
        upgrades = []
        downgrades = []

        if prev_decisions_0902 and current_decisions_0910:
            prev_map = {d.get("ticker"): d for d in prev_decisions_0902 if d.get("ticker")}
            action_rank = {
                "EXIT": 0, "FULL_SETTLE": 0, "PARTIALLY_EXIT": 1,
                "HOLD": 2, "PARTIALLY_ACCUMULATE": 3, "ENTRY": 4
            }
            for curr in current_decisions_0910:
                ticker = curr.get("ticker")
                if not ticker or ticker not in prev_map:
                    continue
                prev = prev_map[ticker]
                prev_action = prev.get("action_directive") or prev.get("action")
                curr_action = curr.get("action_directive") or curr.get("action")
                
                if prev_action != curr_action:
                    r_prev = action_rank.get(prev_action, 2)
                    r_curr = action_rank.get(curr_action, 2)
                    flip_info = {
                        "ticker": ticker,
                        "from_action": prev_action,
                        "to_action": curr_action,
                        "from_score": prev.get("composite_score", 0.0),
                        "to_score": curr.get("composite_score", 0.0),
                        "cushion_pct": curr.get("cushion_pct", 0.0)
                    }
                    flips.append(flip_info)
                    if r_curr > r_prev:
                        upgrades.append(flip_info)
                    else:
                        downgrades.append(flip_info)

        if upgrades and not downgrades:
            badge = f"{len(upgrades)} UPGRADE{'S' if len(upgrades) > 1 else ''}: {', '.join(u['ticker'] for u in upgrades)}"
        elif downgrades and not upgrades:
            badge = f"{len(downgrades)} RISK TRIM{'S' if len(downgrades) > 1 else ''}: {', '.join(d['ticker'] for d in downgrades)}"
        elif upgrades and downgrades:
            badge = f"{len(upgrades)} Upgrades, {len(downgrades)} Trims"
        else:
            badge = "DIRECTIVES STABLE"

        return {
            "indicative_spot_0902": round(indicative_spot_0902, 2),
            "locked_spot_0910": round(locked_spot_0910, 2),
            "delta_pts": round(delta_pts, 2),
            "velocity_pct": round(velocity_pct, 3),
            "anticipation_spread": round(anticipation_spread, 2),
            "flips": flips,
            "flip_count": len(flips),
            "upgrades": upgrades,
            "downgrades": downgrades,
            "summary_badge": badge
        }

    # ENH-23: guarded walk-forward regression ------------------------------------------------------------
    OLS_FEATURES = ("gift_spread", "macro_pts", "hw_pts", "fut_pts", "vwap_pts", "pcr_pts")
    OLS_MIN_PAIRS = 30            # below this a 6-feature fit is noise
    OLS_HOLDOUT_FRAC = 0.30       # newest 30% of pairs are never used for fitting
    OLS_RIDGE_PER_SAMPLE = 0.25   # shrinkage strength (lambda = this * n_train, on standardised features)
    OLS_MIN_IMPROVEMENT = 0.05    # must beat the engine's own prediction by >= 5% MAE out of sample
    OLS_MIN_HOLDOUT = 8

    @staticmethod
    def _solve_linear_system(a: List[List[float]], b: List[float]) -> Optional[List[float]]:
        """Gaussian elimination with partial pivoting; None if singular."""
        n = len(b)
        m = [row[:] + [b[i]] for i, row in enumerate(a)]
        for col in range(n):
            piv = max(range(col, n), key=lambda r: abs(m[r][col]))
            if abs(m[piv][col]) < 1e-12:
                return None
            m[col], m[piv] = m[piv], m[col]
            for r in range(col + 1, n):
                f = m[r][col] / m[col][col]
                for c in range(col, n + 1):
                    m[r][c] -= f * m[col][c]
        x = [0.0] * n
        for i in range(n - 1, -1, -1):
            x[i] = (m[i][n] - sum(m[i][j] * x[j] for j in range(i + 1, n))) / m[i][i]
        return x

    @classmethod
    def _ridge_fit(cls, rows: List[List[float]], y: List[float], lam_per_sample: float):
        """Ridge regression on standardised features. Returns (intercept, raw-scale betas) or None."""
        n, k = len(rows), len(rows[0])
        means = [sum(r[j] for r in rows) / n for j in range(k)]
        sds = [math.sqrt(sum((r[j] - means[j]) ** 2 for r in rows) / n) for j in range(k)]
        z = [[(r[j] - means[j]) / sds[j] for j in range(k)] for r in rows]
        ybar = sum(y) / n
        lam = lam_per_sample * n
        xtx = [[sum(z[i][a] * z[i][b] for i in range(n)) + (lam if a == b else 0.0) for b in range(k)] for a in range(k)]
        xty = [sum(z[i][a] * (y[i] - ybar) for i in range(n)) for a in range(k)]
        coef = cls._solve_linear_system(xtx, xty)
        if coef is None:
            return None
        betas = [coef[j] / sds[j] for j in range(k)]
        intercept = ybar - sum(betas[j] * means[j] for j in range(k))
        return intercept, betas

    @classmethod
    def estimate_coefficients_guarded(
        cls,
        eval_pairs: List[Dict[str, Any]],
        min_pairs: Optional[int] = None,
    ) -> Dict[str, Any]:
        """ENH-23: safe version of the ENH-09 regression. ALWAYS returns a dict (never None, never raises).

        Differences from ``estimate_coefficients_from_history`` (kept unchanged for its existing contract):
          * needs ``OLS_MIN_PAIRS`` (30) usable pairs, not 5;
          * drops features with no variance instead of failing on a singular matrix;
          * ridge-shrinks on standardised features;
          * is accepted (``ols_active`` True) only if, on the newest ``OLS_HOLDOUT_FRAC`` of pairs that were NOT
            used for fitting, it beats the engine's own ``predicted_gap_pts`` (or a zero forecast when absent)
            by at least ``OLS_MIN_IMPROVEMENT``.
        Result is SHADOW only: nothing in the prediction path applies it. ``status`` explains the outcome:
        INSUFFICIENT_DATA | NO_VARIABLE_FEATURES | FIT_FAILED | NOT_BETTER_OUT_OF_SAMPLE | ACCEPTED_SHADOW.
        """
        need = int(min_pairs if min_pairs is not None else cls.OLS_MIN_PAIRS)
        base: Dict[str, Any] = {"ols_active": False, "mode": "SHADOW", "n_pairs": 0, "min_pairs": need}
        try:
            usable = []
            for p in eval_pairs or []:
                try:
                    usable.append(({f: float(p[f]) for f in cls.OLS_FEATURES}, float(p["realized_gap_pts"]),
                                   float(p["predicted_gap_pts"]) if p.get("predicted_gap_pts") is not None else 0.0))
                except (KeyError, TypeError, ValueError):
                    continue
            usable.reverse()  # callers pass newest first; fit/holdout need oldest first
            n = len(usable)
            base["n_pairs"] = n
            if n < need:
                return {**base, "status": "INSUFFICIENT_DATA"}
            varying = [f for f in cls.OLS_FEATURES
                       if max(u[0][f] for u in usable) - min(u[0][f] for u in usable) > 1e-9]
            if not varying:
                return {**base, "status": "NO_VARIABLE_FEATURES"}
            split = n - max(cls.OLS_MIN_HOLDOUT, int(round(n * cls.OLS_HOLDOUT_FRAC)))
            train, test = usable[:split], usable[split:]
            if len(train) < max(10, len(varying) + 2) or len(test) < cls.OLS_MIN_HOLDOUT:
                return {**base, "status": "INSUFFICIENT_DATA"}
            fit_cols = [f for f in varying
                        if max(u[0][f] for u in train) - min(u[0][f] for u in train) > 1e-9]
            if not fit_cols:
                return {**base, "status": "NO_VARIABLE_FEATURES"}
            res = cls._ridge_fit([[u[0][f] for f in fit_cols] for u in train], [u[1] for u in train],
                                 cls.OLS_RIDGE_PER_SAMPLE)
            if res is None:
                return {**base, "status": "FIT_FAILED"}
            icpt, betas = res
            mae_ols = sum(abs(u[1] - (icpt + sum(b * u[0][f] for b, f in zip(betas, fit_cols)))) for u in test) / len(test)
            mae_engine = sum(abs(u[1] - u[2]) for u in test) / len(test)
            holdout = {"holdout_n": len(test), "holdout_mae_ols": round(mae_ols, 2),
                       "holdout_mae_engine": round(mae_engine, 2)}
            if not mae_ols <= (1.0 - cls.OLS_MIN_IMPROVEMENT) * mae_engine:
                return {**base, **holdout, "status": "NOT_BETTER_OUT_OF_SAMPLE"}
            res_all = cls._ridge_fit([[u[0][f] for f in fit_cols] for u in usable], [u[1] for u in usable],
                                     cls.OLS_RIDGE_PER_SAMPLE)
            if res_all is None:
                return {**base, **holdout, "status": "FIT_FAILED"}
            icpt_a, betas_a = res_all
            ybar = sum(u[1] for u in usable) / n
            ss_tot = sum((u[1] - ybar) ** 2 for u in usable)
            ss_res = sum((u[1] - (icpt_a + sum(b * u[0][f] for b, f in zip(betas_a, fit_cols)))) ** 2 for u in usable)
            weights = {f: 0.0 for f in cls.OLS_FEATURES}
            weights.update({f: round(b, 4) for f, b in zip(fit_cols, betas_a)})
            return {**base, **holdout, "ols_active": True, "status": "ACCEPTED_SHADOW",
                    "learned_weights": weights, "intercept": round(icpt_a, 3),
                    "r_squared": round(1.0 - ss_res / ss_tot, 4) if ss_tot > 0 else 0.0}
        except Exception as exc:  # noqa: BLE001 - a diagnostic must never break the forecast phase
            return {**base, "status": "FIT_FAILED", "error": str(exc)}

    @classmethod
    def estimate_coefficients_from_history(
        cls,
        eval_pairs: List[Dict[str, Any]]
    ) -> Optional[Dict[str, Any]]:
        """
        ENH-09: Walk-Forward OLS Regression.
        Given a list of evaluation records (each containing factor breakdown and realized_gap_pts),
        performs Ordinary Least Squares regression to learn additive weight correction deltas.
        Only activates once 5+ clean eval pairs exist (guard prevents premature fitting).
        Returns None when insufficient data; never replaces core factor weights — provides deltas only.

        Each eval_pair dict expected keys:
            gift_spread, macro_pts, hw_pts, fut_pts, vwap_pts, pcr_pts, realized_gap_pts
        """
        if not eval_pairs or len(eval_pairs) < 5:
            return None

        try:
            # Build X (features) and y (target) matrices
            features = ["gift_spread", "macro_pts", "hw_pts", "fut_pts", "vwap_pts", "pcr_pts"]
            X_rows: List[List[float]] = []
            y_vals: List[float] = []
            for ep in eval_pairs:
                row = []
                valid = True
                for f in features:
                    v = ep.get(f)
                    if v is None:
                        valid = False
                        break
                    row.append(float(v))
                rg = ep.get("realized_gap_pts")
                if not valid or rg is None:
                    continue
                X_rows.append(row)
                y_vals.append(float(rg))

            n = len(X_rows)
            if n < 5:
                return None

            k = len(features)
            # Add intercept column
            X_aug = [[1.0] + row for row in X_rows]  # shape n x (k+1)

            # Normal equations: beta = (X^T X)^{-1} X^T y  (pure-Python, no numpy needed)
            # X^T X — (k+1) x (k+1) matrix
            XT_X = [[sum(X_aug[r][i] * X_aug[r][j] for r in range(n)) for j in range(k + 1)] for i in range(k + 1)]
            XT_y = [sum(X_aug[r][i] * y_vals[r] for r in range(n)) for i in range(k + 1)]

            # Gaussian elimination with partial pivoting to solve XT_X @ beta = XT_y
            m = k + 1
            aug = [XT_X[i][:] + [XT_y[i]] for i in range(m)]
            for col in range(m):
                pivot = max(range(col, m), key=lambda r: abs(aug[r][col]))
                aug[col], aug[pivot] = aug[pivot], aug[col]
                if abs(aug[col][col]) < 1e-12:
                    return None  # Singular / degenerate
                for row in range(m):
                    if row == col:
                        continue
                    factor = aug[row][col] / aug[col][col]
                    aug[row] = [aug[row][j] - factor * aug[col][j] for j in range(m + 1)]
            beta = [aug[i][m] / aug[i][i] for i in range(m)]

            # Compute OLS predictions and R²
            y_mean = sum(y_vals) / n
            ss_tot = sum((y - y_mean) ** 2 for y in y_vals)
            y_pred = [sum(beta[j] * X_aug[i][j] for j in range(m)) for i in range(n)]
            ss_res = sum((y_vals[i] - y_pred[i]) ** 2 for i in range(n))
            r_squared = max(0.0, round(1.0 - ss_res / ss_tot, 4)) if ss_tot > 1e-10 else 0.0

            learned = {features[i]: round(beta[i + 1], 4) for i in range(k)}
            learned["intercept"] = round(beta[0], 4)

            return {
                "ols_active": True,
                "n_pairs": n,
                "r_squared": r_squared,
                "learned_weights": learned,
                "note": "Additive correction deltas only — core weights unchanged"
            }
        except Exception:
            return None

    @staticmethod
    def render_markdown_forecast_audit(
        latest_forecast: Optional[Dict[str, Any]],
        latest_eval: Optional[Dict[str, Any]],
        rolling_metrics: Optional[Dict[str, Any]]
    ) -> str:
        """Renders comprehensive Forecast Accuracy, Adjustments, and Continuous Learning Table."""
        md = [
            "| Audit Metric / Stage | Historical & Target Value | Realized Outcome | Real-Time Calibration / Adjustment Applied |",
            "| :--- | :---: | :---: | :--- |"
        ]

        if latest_eval:
            hit_badge = "✅ CORRECT SIGN" if latest_eval.get("directional_hit", 0) == 1 else "❌ SIGN MISS"
            md.append(
                f"| **Last Forecast Realization** | Pred: `{latest_eval.get('realized_gap_pts', 0.0) - latest_eval.get('absolute_error_pts', 0.0):+.2f} pts` | "
                f"Realized: **{latest_eval.get('realized_gap_pts', 0.0):+.2f} pts** | "
                f"{hit_badge} (Score: **{latest_eval.get('composite_success_score', 0.0):.1f}%** | Error: {latest_eval.get('absolute_error_pts', 0.0):.2f} pts) |"
            )

        if rolling_metrics:
            def _fmt_pct(v: Any) -> str:
                return "n/a (n=0)" if v is None else f"**{float(v):.1f}%**"
            d7 = _fmt_pct(rolling_metrics.get("directional_accuracy_7d"))
            d30 = _fmt_pct(rolling_metrics.get("directional_accuracy_30d"))
            dall = _fmt_pct(rolling_metrics.get("all_time_hit_rate"))
            d_nf = _fmt_pct(rolling_metrics.get("directional_accuracy_nonflat_pct"))
            base_up = _fmt_pct(rolling_metrics.get("base_rate_up_pct"))
            flat_r = _fmt_pct(rolling_metrics.get("flat_day_rate_pct"))
            c7 = "n/a (n=0)" if rolling_metrics.get("composite_success_7d") is None else f"{float(rolling_metrics['composite_success_7d']):.1f}%"
            md.append(
                f"| **Rolling Accuracy Spectrum** | 7-Day Hit Rate: {d7} | "
                f"30-Day Hit Rate: {d30} | "
                f"All-Time Hit Rate: {dall} (Non-Flat: {d_nf} | Base Rate Up: {base_up} | Flat-Day Rate: {flat_r} | 7d CSS: {c7}) |"
            )

        if latest_forecast and (latest_forecast.get("withheld") or latest_forecast.get("status") == "WITHHELD_STALE_DATA"):
            reason = latest_forecast.get("reason", "Live feed is stale or missing; cached prices are never used for gap predictions.")
            md.append(
                f"| **Current Forecast** | Status: `WITHHELD` | Feed Stale / Missing | {reason} |"
            )
        elif latest_forecast:
            bias_offset = latest_forecast.get("bias_offset_applied", 0.0)
            offset_str = f"{bias_offset:+.2f} pts offset" if bias_offset != 0 else "0.00 pts (Balanced)"
            hw_p = latest_forecast.get("heavyweights_points")
            fut_p = latest_forecast.get("futures_buildup_points")
            vw_p = latest_forecast.get("vwap_spread_points")
            pcr_p = latest_forecast.get("pcr_points")
            decomp = []
            if hw_p is not None:
                decomp.append(f"HW: {hw_p:+.1f}p")
            if fut_p is not None:
                decomp.append(f"Fut: {fut_p:+.1f}p")
            if vw_p is not None:
                decomp.append(f"VWAP: {vw_p:+.1f}p")
            if pcr_p is not None:
                decomp.append(f"PCR: {pcr_p:+.1f}p")
            decomp_str = f"<br>*(Confluence: {' | '.join(decomp)})*" if decomp else ""
            md.append(
                f"| **Current Forecast Active** | Target: `{latest_forecast.get('directional_bias', 'FLAT')}` | "
                f"Expected Gap: **{latest_forecast.get('predicted_gap_pts', 0.0):+.2f} pts** | "
                f"Band: ₹{latest_forecast.get('predicted_band_low', 0.0):,.0f}–{latest_forecast.get('predicted_band_high', 0.0):,.0f} | **Bias Adjusted**: `{offset_str}`{decomp_str} |"
            )
            if latest_forecast.get("gann_support") and latest_forecast.get("gann_resistance"):
                g_sup = float(latest_forecast["gann_support"])
                g_res = float(latest_forecast["gann_resistance"])
                g_mod = float(latest_forecast.get("gann_gap_modifier_pts", 0.0))
                g_prox = latest_forecast.get("gann_proximity_status", "CLEAR_CORRIDOR")
                g_guid = latest_forecast.get("gann_strike_guidance", "")
                md.append(
                    f"| **Gann Square of 9 Anchors** | Support: **₹{g_sup:,.2f}** (`{latest_forecast.get('gann_support_angle', 0)}°`) | "
                    f"Resistance: **₹{g_res:,.2f}** (`{latest_forecast.get('gann_resistance_angle', 0)}°`) | "
                    f"Proximity: `{g_prox}` (`{g_mod:+.1f}p`) &bull; Strangle Guidance: **{g_guid}** |"
                )
            if latest_forecast.get("hurst_exponent") is not None:
                h_val = float(latest_forecast["hurst_exponent"])
                h_reg = latest_forecast.get("hurst_regime", "RANDOM_WALK")
                bw_f = float(latest_forecast.get("band_width_factor", 1.0))
                fld_b = latest_forecast.get("fld_opening_bias", "FLD_FADE_NEUTRAL")
                fld_v = latest_forecast.get("fld_value", 0.0)
                md.append(
                    f"| **Cycle Regime (Hurst / FLD)** | Hurst $H$: **{h_val:.3f}** (`{h_reg}`) | "
                    f"FLD: **₹{float(fld_v):,.2f}** (`{fld_b}`) | "
                    f"Band Width Multiplier: `{bw_f:.2f}x` *(Non-dilutive overlay)* |"
                )
            ols_cal = latest_forecast.get("ols_calibration")
            if isinstance(ols_cal, dict) and ols_cal.get("ols_active"):
                lw = ols_cal.get("learned_weights", {})
                md.append(
                    f"| **Walk-Forward OLS Calibration** | Pairs: **{ols_cal.get('n_pairs', 0)}** | "
                    f"$R^2$: **{ols_cal.get('r_squared', 0.0):.3f}** | "
                    f"GIFT $\\beta$: `{lw.get('gift_spread', 0.0):+.3f}`, VWAP $\\beta$: `{lw.get('vwap_pts', 0.0):+.3f}`, PCR $\\beta$: `{lw.get('pcr_pts', 0.0):+.3f}` *(Additive delta audit)* |"
                )
            else:
                md.append(
                    f"| **Walk-Forward OLS Calibration** | Status: `STANDBY` "
                    f"(`{(ols_cal or {}).get('status', 'INSUFFICIENT_DATA') if isinstance(ols_cal, dict) else 'INSUFFICIENT_DATA'}`) | "
                    f"Pairs: `{(ols_cal or {}).get('n_pairs', 0) if isinstance(ols_cal, dict) else 0}/{ForecastEngine.OLS_MIN_PAIRS}` | "
                    "Shadow mode: needs 30+ clean overnight pairs and must beat the engine out of sample; it is never applied to the forecast. |"
                )

        next_calib = 0.0
        if latest_eval and latest_eval.get("new_bias_offset") is not None:
            next_calib = float(latest_eval.get("new_bias_offset", 0.0))
        elif rolling_metrics and rolling_metrics.get("current_bias_offset") is not None:
            next_calib = float(rolling_metrics.get("current_bias_offset", 0.0))
        md.append(
            f"| **Next Execution Queue** | Queued Bias: `{next_calib:+.2f} pts` | Calibration Engine: Active | "
            f"Dynamic adjustment queued for next operational milestone based on feedback loop. |"
        )

        return "\n".join(md)

    @staticmethod
    def build_forward_horizon_analysis(
        spot_price: float,
        horizons_data: Dict[str, Any],
        hurst_h: float = 0.5,
        daily_sigma: float = 0.008,
        safety_multiplier: float = 1.0,
        india_vix: float = 15.0,
        underlying: str = "NIFTY",
    ) -> Dict[str, Any]:
        """
        Builds strictly factual multi-horizon strike forecasts (WK1_NEXT, WK2_MID, M1_MONTHLY)
        and 2-3M institutional OI wall summaries (M2_FAR, M3_FAR) from live Kite Option Chain quotes.
        Zero assumed/synthetic callouts: horizons without live chain quotes are omitted.
        """
        if not spot_price or spot_price <= 0 or not horizons_data:
            return {"strike_forecasts": [], "far_walls": [], "available": False}

        try:
            from options_greeks import OptionGreeksEngine
        except ImportError:
            OptionGreeksEngine = None

        sigma = max(0.003, min(0.035, float(daily_sigma or 0.008)))
        h_exp = max(0.35, min(0.75, float(hurst_h or 0.5)))
        mult = max(0.85, min(1.30, float(safety_multiplier or 1.0)))
        _has_live_vix = india_vix is not None and float(india_vix or 0.0) > 0
        vix_iv = max(0.08, min(0.45, float(india_vix or 15.0) / 100.0))
        if _has_live_vix:
            vix_daily_sigma = max(0.003, min(0.035, vix_iv / math.sqrt(252.0)))
            effective_sigma = 0.65 * sigma + 0.35 * vix_daily_sigma
        else:
            effective_sigma = sigma

        strike_forecasts: List[Dict[str, Any]] = []
        far_walls: List[Dict[str, Any]] = []

        for label in ("WK1_NEXT", "WK2_MID", "M1_MONTHLY", "M2_FAR", "M3_FAR"):
            h_obj = horizons_data.get(label)
            if not isinstance(h_obj, dict) or not h_obj.get("chain"):
                continue
            chain = [r for r in h_obj["chain"] if float(r.get("ltp") or 0) > 0 and float(r.get("oi") or 0) > 0]
            if not chain:
                continue
            exp_s = str(h_obj.get("expiry", ""))[:10]
            dte = max(1, int(h_obj.get("dte", 7)))

            ce_rows = [r for r in chain if str(r.get("option_type", "")).upper() == "CE"]
            pe_rows = [r for r in chain if str(r.get("option_type", "")).upper() == "PE"]
            if not ce_rows or not pe_rows:
                continue

            tot_ce_oi = sum(float(r["oi"]) for r in ce_rows)
            tot_pe_oi = sum(float(r["oi"]) for r in pe_rows)
            pcr_oi = round(tot_pe_oi / tot_ce_oi, 2) if tot_ce_oi > 0 else 0.0
            call_wall = max(ce_rows, key=lambda r: float(r["oi"]))
            put_wall = max(pe_rows, key=lambda r: float(r["oi"]))

            if label in ("M2_FAR", "M3_FAR"):
                far_walls.append({
                    "horizon_label": label,
                    "expiry": exp_s,
                    "dte": dte,
                    "call_wall_strike": float(call_wall["strike"]),
                    "call_wall_oi": float(call_wall["oi"]),
                    "call_wall_ltp": float(call_wall["ltp"]),
                    "put_wall_strike": float(put_wall["strike"]),
                    "put_wall_oi": float(put_wall["oi"]),
                    "put_wall_ltp": float(put_wall["ltp"]),
                    "pcr_oi": pcr_oi,
                })
                # M3_FAR stays MONITOR_ONLY; M2_FAR also proceeds to strike selection for PAPER tracking
                if label == "M3_FAR":
                    continue

            # Hurst-scaled + VIX-blended expected range for WK1 / WK2 / M1
            expected_move = float(spot_price) * effective_sigma * (dte ** h_exp) * 1.45 * mult
            target_ce = float(spot_price) + expected_move
            target_pe = float(spot_price) - expected_move

            otm_ces = [r for r in ce_rows if float(r["strike"]) > float(spot_price)] or ce_rows
            otm_pes = [r for r in pe_rows if float(r["strike"]) < float(spot_price)] or pe_rows

            best_ce = min(otm_ces, key=lambda r: abs(float(r["strike"]) - target_ce))
            best_pe = min(otm_pes, key=lambda r: abs(float(r["strike"]) - target_pe))

            ce_theta = 0.0
            pe_theta = 0.0
            ce_delta = 0.0
            pe_delta = 0.0
            if OptionGreeksEngine is not None:
                from exchange_specs import current_lot_size
                _u_lot = current_lot_size("BANKNIFTY" if "BANK" in str(underlying).upper() else "NIFTY")
                g_ce = OptionGreeksEngine.calculate_leg_greeks(
                    spot_price, float(best_ce["strike"]), dte, "CE", float(best_ce["ltp"]), lot_qty=_u_lot, default_vix=india_vix
                )
                g_pe = OptionGreeksEngine.calculate_leg_greeks(
                    spot_price, float(best_pe["strike"]), dte, "PE", float(best_pe["ltp"]), lot_qty=_u_lot, default_vix=india_vix
                )
                ce_theta = abs(float(g_ce.get("contract_theta_daily", 0.0)))
                pe_theta = abs(float(g_pe.get("contract_theta_daily", 0.0)))
                ce_delta = abs(float(g_ce.get("contract_delta", 0.0)))
                pe_delta = abs(float(g_pe.get("contract_delta", 0.0)))

            total_credit = round(float(best_ce["ltp"]) + float(best_pe["ltp"]), 2)
            daily_decay_pts = round(total_credit / dte, 2)
            strike_forecasts.append({
                "horizon_label": label,
                "target_expiry": exp_s,
                "dte": dte,
                "spot_at_forecast": round(float(spot_price), 2),
                "hurst_h": round(h_exp, 3),
                "daily_sigma": round(effective_sigma, 5),
                "vix_iv": round(vix_iv, 4),
                "safety_multiplier": round(mult, 2),
                "ce_strike": float(best_ce["strike"]),
                "pe_strike": float(best_pe["strike"]),
                "ce_instrument": str(best_ce.get("instrument") or ""),
                "pe_instrument": str(best_pe.get("instrument") or ""),
                "ce_entry_prem": round(float(best_ce["ltp"]), 2),
                "pe_entry_prem": round(float(best_pe["ltp"]), 2),
                "total_credit_pts": total_credit,
                "daily_decay_pts": daily_decay_pts,
                "ce_theta_day": round(ce_theta, 2),
                "pe_theta_day": round(pe_theta, 2),
                "ce_delta": round(ce_delta, 2),
                "pe_delta": round(pe_delta, 2),
                "call_wall_strike": float(call_wall["strike"]),
                "put_wall_strike": float(put_wall["strike"]),
                "pcr_oi": pcr_oi,
            })

        return {
            "available": bool(strike_forecasts or far_walls),
            "strike_forecasts": strike_forecasts,
            "far_walls": far_walls,
        }

    @staticmethod
    def render_markdown_forward_strikes(
        fwd_analysis: Optional[Dict[str, Any]],
        learning_stats: Optional[Dict[str, Any]] = None,
        options_legs: Optional[List[Dict[str, Any]]] = None,
        realized_trades: Optional[List[Dict[str, Any]]] = None,
        feedback: Optional[Dict[str, Any]] = None,
        as_of: Optional[str] = None,
    ) -> str:
        """Renders factual multi-horizon strike forecast, breakevens, entry dates, & 2-3M institutional OI walls."""
        lines = ["\n#### 📅 FORWARD MULTI-HORIZON STRIKE FORECAST & 2–3M INSTITUTIONAL WALLS"]
        stats = learning_stats or {}
        n_eval = int(stats.get("total_evaluated", 0) or 0)
        pending_n = int(stats.get("pending_count", 0) or 0)
        mult = float(stats.get("safety_multiplier", 1.0) or 1.0)
        if n_eval > 0:
            lines.append(
                f"> 🧠 **Forward Strike Learning Loop:** Evaluated: **{n_eval}** | "
                f"Containment Win Rate: **{stats.get('win_rate_pct', 0.0):.1f}%** | "
                f"Avg Net Credit: **{stats.get('avg_net_pts', 0.0):+.1f} pts** | "
                f"Adaptive Width Multiplier: `{mult:.2f}x` *(Pending: {pending_n})*\n"
            )
        else:
            lines.append(
                f"> 🧠 **Forward Strike Learning Loop:** Evaluated: `0` *(Collecting forward expiries — Pending: {pending_n})* | "
                f"Width Multiplier: `{mult:.2f}x` *(Fact-only mode: zero assumed strikes)*\n"
            )

        if not fwd_analysis or not fwd_analysis.get("available"):
            lines.append("*Live forward Kite option chain quotes unavailable for this run — no assumed strike callouts generated.*\n")
            return "\n".join(lines)

        legs_by_exp: Dict[str, List[Dict[str, Any]]] = {}
        for l in (options_legs or []):
            ek = str(l.get("expiry_date") or "")[:10]
            if ek:
                legs_by_exp.setdefault(ek, []).append(l)
        real_by_exp: Dict[str, List[Dict[str, Any]]] = {}
        for t in (realized_trades or []):
            ek = str(t.get("expiry_date") or "")[:10]
            if ek:
                real_by_exp.setdefault(ek, []).append(t)

        fb = feedback or {}
        fb_dirs = {str(d.get("leg", "")).upper(): d for d in (fb.get("options_directives") or []) if d.get("leg")}
        fb_esc = set((fb.get("self_healing") or {}).get("escalated_legs") or [])
        as_of_lbl = str(fwd_analysis.get("as_of") or as_of or now_ist().strftime("%Y-%m-%d %H:%M"))

        def _desk_overlay(exp_key: str, created_hint: str = "") -> Tuple[str, str]:
            a_legs = legs_by_exp.get(exp_key, [])
            c_legs = real_by_exp.get(exp_key, [])
            if a_legs:
                ents = [str(l.get("entered_at") or "")[:16] for l in a_legs if l.get("entered_at")]
                entry_col = f"`🟢 Entered {ents[-1]}`" if ents else f"`🟢 Active ({as_of_lbl[:16]})`"
            elif c_legs:
                cls = [str(t.get("closed_at") or "")[:16] for t in c_legs if t.get("closed_at")]
                entry_col = f"`🔄 Closed {cls[-1]}`" if cls else f"`{created_hint or as_of_lbl}`"
            else:
                entry_col = f"`📋 {created_hint or as_of_lbl} (Enter ≥09:20)`"

            if not a_legs and not c_legs:
                return entry_col, "`📋 WATCHLIST (Enter ≥09:20)`"

            parts = []
            if a_legs:
                d15 = []
                dtr = []
                has_crit = has_harv = has_watch = False
                for l in a_legs:
                    ep = float(l.get("entry_prem", 0.0) or 0.0)
                    cp = float(l.get("curr_prem", ep) or ep)
                    pp = float(l.get("prev_prem", cp) or cp)
                    if pp > 0:
                        d15.append(((pp - cp) / pp) * 100.0)
                    if ep > 0:
                        td = ((ep - cp) / ep) * 100.0
                        dtr.append(td)
                        if td >= 60.0:
                            has_harv = True
                        elif td < 0.0:
                            has_watch = True
                    u_n = "BANKNIFTY" if "BANK" in str(l.get("underlying", l.get("name", ""))).upper() else "NIFTY"
                    ot = str(l.get("option_type", "PE" if "PE" in str(l.get("name", "")) else "CE")).upper()
                    if f"{u_n}_{ot}" in fb_esc:
                        has_crit = True
                    dm = fb_dirs.get(str(l.get("name", "")).upper())
                    if dm:
                        if str(dm.get("severity", "")).upper() == "CRITICAL":
                            has_crit = True
                        elif "HARVEST" in str(dm.get("type", "")).upper() or str(dm.get("severity", "")).upper() == "OPPORTUNITY":
                            has_harv = True
                        elif str(dm.get("severity", "")).upper() == "WARNING":
                            has_watch = True
                d15_s = f"{sum(d15)/len(d15):+.1f}%" if d15 else "0.0%"
                dtr_s = f"{sum(dtr)/len(dtr):+.1f}%" if dtr else "0.0%"
                tag = "⚠️ CRITICAL" if has_crit else ("🟠 HARVEST" if has_harv else ("🟡 WATCH" if has_watch else "🟢 ON_TRACK"))
                parts.append(f"`{tag}` {len(a_legs)}A (15m {d15_s} / Trd {dtr_s})")
            if c_legs:
                day_net = sum(float(t.get("net_pnl", 0.0) or 0.0) for t in c_legs)
                parts.append(f"🔄 {len(c_legs)}X ({'+' if day_net >= 0 else '-'}₹{abs(day_net):,.0f})")
            return entry_col, " / ".join(parts)

        sf = fwd_analysis.get("strike_forecasts") or []
        if sf:
            lines.append("| Horizon | Expiry (DTE) | Forecast / Entry Date | Forecast PE / CE Strikes | Live Credit (PE + CE) | Breakeven Band | Avg Decay / Day | Est. Δ (PE / CE) | Live OI Walls (Put / Call) | PCR | Desk Match & Feedback Callout |")
            lines.append("| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :--- |")
            for r in sf:
                exp_k = str(r.get("target_expiry") or "")[:10]
                entry_col, desk_col = _desk_overlay(exp_k, str(r.get("created_at") or ""))
                pe_be = int(round(float(r["pe_strike"]) - float(r["total_credit_pts"])))
                ce_be = int(round(float(r["ce_strike"]) + float(r["total_credit_pts"])))
                lines.append(
                    f"| **{r['horizon_label']}** | {r['target_expiry']} ({r['dte']}d) | {entry_col} | "
                    f"**{int(r['pe_strike']):,} PE** / **{int(r['ce_strike']):,} CE** | "
                    f"₹{r['total_credit_pts']:.1f} (₹{r['pe_entry_prem']:.1f} + ₹{r['ce_entry_prem']:.1f}) | "
                    f"{pe_be:,} – {ce_be:,} | "
                    f"**₹{r['daily_decay_pts']:.2f}/d** | {r['pe_delta']:.2f} / {r['ce_delta']:.2f} | "
                    f"{int(r['put_wall_strike']):,} / {int(r['call_wall_strike']):,} | {r['pcr_oi']:.2f} | {desk_col} |"
                )
            lines.append("")

        fw = fwd_analysis.get("far_walls") or []
        if fw:
            lines.append("**2–3 Month Institutional Contracts (Live Kite OI Walls — Facts Only):**\n")
            lines.append("| Horizon | Contract Expiry (DTE) | Put Wall Strike (OI / LTP) | Call Wall Strike (OI / LTP) | Term PCR | Desk Match |")
            lines.append("| :--- | :---: | :---: | :---: | :---: | :---: |")
            for w in fw:
                _, w_desk = _desk_overlay(str(w.get("expiry") or "")[:10])
                lines.append(
                    f"| **{w['horizon_label']}** | {w['expiry']} ({w['dte']}d) | "
                    f"**{int(w['put_wall_strike']):,} PE** ({int(w['put_wall_oi']):,} OI / ₹{w['put_wall_ltp']:.1f}) | "
                    f"**{int(w['call_wall_strike']):,} CE** ({int(w['call_wall_oi']):,} OI / ₹{w['call_wall_ltp']:.1f}) | "
                    f"**{w['pcr_oi']:.2f}** | {w_desk} |"
                )
            lines.append("")

        return "\n".join(lines)

    # -------------------------------------------------------------------------
    # ENH-16 WP-C: DISTRIBUTION FORECASTING, SHADOW MODELS & CHAMPION-CHALLENGER
    # -------------------------------------------------------------------------
    @staticmethod
    def _quantile_set(center_pts: float, sigma_pts: float) -> Dict[str, float]:
        """Returns (5, 25, 50, 75, 95) Normal quantiles for a move in points."""
        s = max(1.0, float(sigma_pts))
        c = float(center_pts)
        return {
            "q05": round(c - 1.64485 * s, 2),
            "q25": round(c - 0.67449 * s, 2),
            "q50": round(c, 2),
            "q75": round(c + 0.67449 * s, 2),
            "q95": round(c + 1.64485 * s, 2),
        }

    @classmethod
    def forecast_move_quantiles(
        cls,
        spot_price: float,
        india_vix: Optional[float],
        close_series: List[float],
        horizon_days: int = 1,
        gap_challenger_pts: float = 0.0,
    ) -> Dict[str, Dict[str, float]]:
        """
        ENH-16 WP-C: Computes (q05, q25, q50, q75, q95) move quantiles in points for all 6 shadow models:
        vix_implied (baseline), ewma, har_rv, garch_11, blend_iv_rv, and gap_challenger.
        """
        spot = max(1.0, float(spot_price or 1.0))
        h_sqrt = math.sqrt(max(1, int(horizon_days)))
        rets = []
        for i in range(1, len(close_series or [])):
            c0, c1 = float(close_series[i - 1] or 0.0), float(close_series[i] or 0.0)
            if c0 > 0 and c1 > 0:
                rets.append(math.log(c1 / c0))

        # 1. VIX-implied daily sigma (baseline)
        vix_pct = float(india_vix) if (india_vix is not None and float(india_vix) > 0) else 15.0
        sig_vix = (vix_pct / 100.0) / math.sqrt(252.0)

        # 2. EWMA (lambda=0.94)
        ewma_var = (rets[0] ** 2) if rets else (sig_vix ** 2)
        for r in rets[-60:]:
            ewma_var = 0.94 * ewma_var + 0.06 * (r * r)
        sig_ewma = math.sqrt(max(1e-8, ewma_var))

        # 3. HAR-RV (1d, 5d, 22d realized vol blend)
        if len(rets) >= 22:
            rv1 = abs(rets[-1])
            rv5 = math.sqrt(sum(r * r for r in rets[-5:]) / 5.0)
            rv22 = math.sqrt(sum(r * r for r in rets[-22:]) / 22.0)
            sig_har = max(1e-4, 0.35 * rv1 + 0.35 * rv5 + 0.30 * rv22)
        else:
            sig_har = sig_ewma

        # 4. GARCH(1,1) (reuse existing helper)
        sig_garch = cls.garch11_sigma(rets[-90:]) if len(rets) >= 15 else sig_ewma

        # 5. Blend IV & RV
        sig_blend = 0.5 * sig_vix + 0.5 * sig_har

        return {
            "vix_implied": cls._quantile_set(0.0, spot * sig_vix * h_sqrt),
            "ewma": cls._quantile_set(0.0, spot * sig_ewma * h_sqrt),
            "har_rv": cls._quantile_set(0.0, spot * sig_har * h_sqrt),
            "garch_11": cls._quantile_set(0.0, spot * sig_garch * h_sqrt),
            "blend_iv_rv": cls._quantile_set(0.0, spot * sig_blend * h_sqrt),
            "gap_challenger": cls._quantile_set(float(gap_challenger_pts or 0.0), spot * sig_garch * h_sqrt),
        }

    @classmethod
    def run_distribution_walkforward(
        cls,
        closes: List[float],
        vix_series: Optional[List[float]] = None,
        min_train: int = 90,
    ) -> Dict[str, Any]:
        """E4 (catalog, 2026-12-11): minimal real-data expanding-window
        walk-forward over daily closes. At each step t>=min_train, issues
        1-step quantile forecasts from ``forecast_move_quantiles`` (VIX-
        implied baseline vs EWMA/HAR-RV/GARCH/blend) and scores pinball loss
        across q05..q95 plus 90% interval coverage. Champion rule (WP-C/H):
        requires n_oos>=250, loss-differential CI excluding 0 vs baseline,
        and coverage within +/-3pts of nominal 90% — otherwise
        NO_MODEL_BEATS_BASELINE is the honest result (learning stays off).
        """
        pair_levels = (("q05", 0.05), ("q25", 0.25), ("q50", 0.50), ("q75", 0.75), ("q95", 0.95))
        models = ("vix_implied", "ewma", "har_rv", "garch_11", "blend_iv_rv")
        clean = [float(c) for c in (closes or []) if c is not None and float(c) > 0]
        n = len(clean)
        result: Dict[str, Any] = {
            "n_rows": n,
            "n_oos": 0,
            "per_model": {},
            "champion": None,
            "headline_allowed": False,
            "outcome": "INSUFFICIENT_DATA",
            "reliability_statement": "n/a",
        }
        if n < int(min_train) + 30:
            result["reliability_statement"] = (
                f"insufficient data: {n} rows (<{int(min_train) + 30} needed for a walk-forward)"
            )
            return result

        vix_all = list(vix_series or [])
        loss_sum = {m: 0.0 for m in models}
        loss_diffs = {m: [] for m in models}  # per-step (model - baseline) pinball
        covered = {m: 0 for m in models}
        n_oos = 0
        for t in range(int(min_train), n):
            hist = clean[:t]
            realized = clean[t] - clean[t - 1]
            vix_t = None
            if t < len(vix_all) and vix_all[t] is not None:
                try:
                    vix_t = float(vix_all[t])
                except (TypeError, ValueError):
                    vix_t = None
            forecasts = cls.forecast_move_quantiles(clean[t - 1], vix_t, hist, horizon_days=1)
            step_losses = {}
            for m in models:
                qs = forecasts.get(m) or {}
                tot = 0.0
                used = 0
                for qk, lvl in pair_levels:
                    if qk not in qs:
                        continue
                    diff = realized - float(qs[qk])
                    tot += max(lvl * diff, (lvl - 1.0) * diff)
                    used += 1
                if used:
                    step_losses[m] = tot / used
                    loss_sum[m] += step_losses[m]
                if "q05" in qs and "q95" in qs and float(qs["q05"]) <= realized <= float(qs["q95"]):
                    covered[m] += 1
            base = step_losses.get("vix_implied")
            if base is not None:
                for m in models:
                    if m in step_losses:
                        loss_diffs[m].append(step_losses[m] - base)
            n_oos += 1

        if n_oos == 0:
            return result

        def _ci95(diffs):
            k = len(diffs)
            if k < 2:
                return (0.0, 0.0)
            mean_d = sum(diffs) / k
            var_d = sum((d - mean_d) ** 2 for d in diffs) / (k - 1)
            se = math.sqrt(var_d / k) if var_d > 0 else 0.0
            return (round(mean_d - 1.96 * se, 4), round(mean_d + 1.96 * se, 4))

        per_model = {}
        champion = None
        best_key = None
        for m in models:
            ci = _ci95(loss_diffs[m]) if m != "vix_implied" else (0.0, 0.0)
            cov = round(covered[m] / n_oos * 100.0, 2) if n_oos else None
            per_model[m] = {
                "pinball_loss": round(loss_sum[m] / n_oos, 4) if n_oos else None,
                "coverage_90_pct": cov,
                "loss_diff_vs_baseline": round(sum(loss_diffs[m]) / len(loss_diffs[m]), 4) if loss_diffs[m] else None,
                "loss_diff_ci95": ci,
            }
            # WP-C champion rule: enough OOS, CI excludes 0 (upper < 0), coverage ~90±3.
            if (m != "vix_implied" and n_oos >= 250 and ci[1] < 0.0
                    and cov is not None and abs(cov - 90.0) <= 3.0):
                if best_key is None or per_model[m]["pinball_loss"] < per_model[best_key]["pinball_loss"]:
                    best_key = m
        result["n_oos"] = n_oos
        result["per_model"] = per_model
        if best_key is not None:
            champion = best_key
            result["champion"] = champion
            result["headline_allowed"] = True
            result["outcome"] = f"CHAMPION:{champion}"
            result["reliability_statement"] = (
                f"champion {champion}: pinball {per_model[champion]['pinball_loss']} vs baseline "
                f"{per_model['vix_implied']['pinball_loss']} over {n_oos} OOS days (CI excludes 0)"
            )
        else:
            result["outcome"] = "NO_MODEL_BEATS_BASELINE"
            result["reliability_statement"] = (
                f"no model beats VIX-implied baseline under WP-C gates over {n_oos} OOS days "
                f"({n} rows; champion needs >=250 OOS + CI<0 + coverage 90±3)"
            )
        return result

    @staticmethod
    def build_governance_scorecard(
        dist_backtest: Optional[Dict[str, Any]] = None,
        horizon_stats: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        """
        ENH-16 WP-H: Computes evidence-gated governance scorecard.
        learning_enabled stays False unless WP-C (n>=250, CI<0, coverage +/-3%) or WP-G (promotion_ready) thresholds are met.
        """
        db = dist_backtest or {}
        n_oos = int(db.get("n_oos") or 0)
        dist_enabled = bool(db.get("headline_allowed")) and n_oos >= 250

        h_rows = horizon_stats or []
        prom_horizons = [
            f"{r.get('underlying', 'NIFTY')}:{r.get('horizon_tag', '')}"
            for r in h_rows if bool(r.get("promotion_ready"))
        ]
        horizon_enabled = len(prom_horizons) > 0

        return {
            "distribution_forecast": {
                "n_oos": n_oos,
                "outcome": db.get("outcome", "NO_MODEL_BEATS_BASELINE"),
                "champion": db.get("champion"),
                "reliability": db.get("reliability_statement", "n/a"),
                "learning_enabled": dist_enabled,
            },
            "horizon_book": {
                "evaluated_horizons": len(h_rows),
                "promotion_ready_horizons": prom_horizons,
                "learning_enabled": horizon_enabled,
            },
            "overall_learning_enabled": dist_enabled or horizon_enabled,
        }

    @staticmethod
    def check_multi_horizon_coherence(
        latest_forecast: Optional[Dict[str, Any]],
        fwd_strikes_analysis: Optional[Dict[str, Any]],
    ) -> Dict[str, Any]:
        """
        E-07: Compare the latest (W0/overnight) directional bias against the
        per-horizon strike forecasts (W1/M1/M2). Emits a WARN when horizons
        contradict the latest bias.
        """
        result: Dict[str, Any] = {
            "coherent": True,
            "conflicts": [],
            "warning": None,
        }
        if not latest_forecast or not latest_forecast.get("directional_bias"):
            return result
        base_bias = str(latest_forecast.get("directional_bias", "")).upper()
        if "BULLISH" in base_bias:
            base_dir = "BULLISH"
        elif "BEARISH" in base_bias:
            base_dir = "BEARISH"
        else:
            base_dir = "NEUTRAL"
        if base_dir == "NEUTRAL":
            return result
        strike_forecasts = (fwd_strikes_analysis or {}).get("strike_forecasts") or []
        conflicts: List[str] = []
        for sf in strike_forecasts:
            label = str(sf.get("horizon_label", "UNKNOWN"))
            try:
                pcr = float(sf.get("pcr_oi", 1.05) or 1.05)
            except (TypeError, ValueError):
                continue
            # PCR > 1 implies bearish skew; PCR < 1 implies bullish skew
            h_dir = "BEARISH" if pcr > 1.0 else "BULLISH"
            if h_dir != base_dir:
                conflicts.append(label)
        if conflicts:
            result["coherent"] = False
            result["conflicts"] = conflicts
            result["warning"] = f"MULTI_HORIZON_CONFLICT: {', '.join(conflicts)} contradict latest {base_dir}."
        return result


# Singleton instance
forecast_engine = ForecastEngine()
