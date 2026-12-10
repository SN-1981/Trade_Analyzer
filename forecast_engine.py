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
    def key_levels_from_reference(
        cls,
        ref_price: float = GANN_DEFAULT_REFERENCE,
        rings_out: int = GANN_DEFAULT_RINGS
    ) -> List[Dict[str, Any]]:
        """Generates Gann Square of 9 cardinal/ordinal levels across `rings_out` full 360-deg rings."""
        safe_ref = max(1.0, float(ref_price))
        sqrt_ref = math.sqrt(safe_ref)
        steps_each_side = max(1, int(rings_out)) * 8  # 8 x 45-deg angles per full ring
        levels: List[Dict[str, Any]] = []
        for k in range(-steps_each_side, steps_each_side + 1):
            root_val = sqrt_ref + (k * cls.ANGLE_STEP)
            if root_val <= 0:
                continue
            price = round(root_val * root_val, 2)
            angle_deg = (k * 45) % 360
            is_cardinal = (angle_deg % 90 == 0)
            levels.append({
                "step": k,
                "angle_deg": angle_deg,
                "kind": "CARDINAL" if is_cardinal else "ORDINAL",
                "price": price,
            })
        return levels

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
    def robust_ridge_huber_ols(
        cls,
        eval_pairs: List[Dict[str, Any]],
        l2_reg: float = 1.0,
        huber_delta: float = 150.0,
        irls_iters: int = 5,
    ) -> Optional[Dict[str, Any]]:
        """
        Small-N Robust Ridge + Huber IRLS regression (additive companion to estimate_coefficients_from_history).
        Dampens outlier gap shocks (e.g. >150 pts) and stabilizes collinear features via L2 penalty.
        """
        if not eval_pairs or len(eval_pairs) < 5:
            return None
        features = ["gift_spread", "macro_pts", "hw_pts", "fut_pts", "vwap_pts", "pcr_pts"]
        X_rows: List[List[float]] = []
        y_vals: List[float] = []
        for ep in eval_pairs:
            if ep.get("realized_gap_pts") is None:
                continue
            row = [ep.get(f) for f in features]
            if any(v is None for v in row):
                continue
            X_rows.append([1.0] + [float(v) for v in row])
            y_vals.append(float(ep["realized_gap_pts"]))
        n = len(X_rows)
        if n < 5:
            return None
        m = len(features) + 1
        weights = [1.0] * n
        beta = [0.0] * m
        for _ in range(max(1, irls_iters)):
            XT_W_X = [[sum(weights[r] * X_rows[r][i] * X_rows[r][j] for r in range(n)) for j in range(m)] for i in range(m)]
            for i in range(1, m):  # Do not regularize intercept
                XT_W_X[i][i] += l2_reg
            XT_W_y = [sum(weights[r] * X_rows[r][i] * y_vals[r] for r in range(n)) for i in range(m)]
            aug = [XT_W_X[i][:] + [XT_W_y[i]] for i in range(m)]
            for col in range(m):
                pivot = max(range(col, m), key=lambda r: abs(aug[r][col]))
                aug[col], aug[pivot] = aug[pivot], aug[col]
                if abs(aug[col][col]) < 1e-12:
                    return None
                for row in range(m):
                    if row == col:
                        continue
                    factor = aug[row][col] / aug[col][col]
                    aug[row] = [aug[row][j] - factor * aug[col][j] for j in range(m + 1)]
            beta = [aug[i][m] / aug[i][i] for i in range(m)]
            # Update Huber IRLS weights
            for r in range(n):
                pred_r = sum(beta[j] * X_rows[r][j] for j in range(m))
                abs_e = abs(y_vals[r] - pred_r)
                weights[r] = 1.0 if abs_e <= huber_delta else (huber_delta / abs_e)
        return {
            "intercept": round(beta[0], 4),
            "weights": {features[i]: round(beta[i + 1], 4) for i in range(len(features))},
            "n_samples": n,
            "l2_reg": l2_reg,
            "huber_delta": huber_delta,
        }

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
        clean = [float(e) for e in (error_history or []) if abs(float(e)) <= 250.0]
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
    def walkforward_backtest(cls, evaluations: List[Dict[str, Any]]) -> Dict[str, Any]:
        """V-23: Evaluates out-of-sample walk-forward forecast metrics against naive zero-gap baseline."""
        if not evaluations:
            return {"n": 0, "hit_rate_pct": None, "model_mae": None, "naive_mae": None, "skill_score": None, "brier_score": None, "pinball_loss": None, "interval_coverage_pct": None}
        res = cls.calculate_rolling_metrics(evaluations)
        return {
            "n": res["total_forecasts"],
            "hit_rate_pct": res["all_time_hit_rate"],
            "ci_95": (res["ci_95_low"], res["ci_95_high"]),
            "model_mae": res["model_mae"],
            "naive_mae": res["naive_zero_mae"],
            "skill_score": res["skill_score"],
            "brier_score": res["brier_score"],
            "pinball_loss": res["pinball_loss"],
            "interval_coverage_pct": res["interval_coverage_pct"],
        }

    @classmethod
    def run_historical_walkforward_backtest(
        cls,
        daily_bars: Optional[List[Dict[str, Any]]] = None,
        n_years: int = 3,
        seed: int = 42,
        lookback: int = 30,
        synthetic: bool = False,
        data_source: str = "",
    ) -> Dict[str, Any]:
        """
        V-23 / V-50: Multi-year strictly causal walk-forward backtest on real daily_bars.
        Refuses when daily_bars is omitted unless synthetic=True (--synthetic), in which case
        the output is explicitly labelled SYNTHETIC SMOKE TEST.
        """
        import random
        if not daily_bars:
            if not synthetic:
                raise ValueError(
                    "Real daily_bars required for walk-forward backtest; pass synthetic=True (--synthetic) only for a SYNTHETIC SMOKE TEST."
                )
            rng = random.Random(seed)
            n_days = max(lookback + 30, int(n_years) * 252)
            daily_bars = []
            prev_c = 22000.0
            sigma = 0.0085
            for d_idx in range(n_days):
                shock = rng.gauss(0.0, 1.0)
                sigma = math.sqrt(0.000004 + 0.08 * ((sigma * shock) ** 2) + 0.88 * (sigma ** 2))
                gap_pts = round(prev_c * (0.0002 + 0.55 * sigma * rng.gauss(0.0, 1.0)), 2)
                open_p = round(prev_c + gap_pts, 2)
                intra = prev_c * sigma * rng.gauss(0.0, 0.8)
                close_p = round(max(1000.0, open_p + intra), 2)
                daily_bars.append({"day": d_idx + 1, "prev_close": prev_c, "open": open_p, "close": close_p, "gap_pts": gap_pts})
                prev_c = close_p
            run_type = "SYNTHETIC_SMOKE_TEST"
            run_label = "SYNTHETIC SMOKE TEST (NOT REAL NIFTY MARKET DATA)"
            resolved_src = f"Synthetic GARCH-like random series (seed={seed}, +0.02% drift)"
            date_range = f"N/A (synthetic {len(daily_bars)} bars)"
        else:
            run_type = "REAL_HISTORICAL_BACKTEST"
            run_label = "REAL HISTORICAL WALK-FORWARD BACKTEST"
            resolved_src = data_source or "Real daily_bars (NSE Bhavcopy / provided OHLC)"
            first_d = daily_bars[0].get("date") or daily_bars[0].get("day") or 1
            last_d = daily_bars[-1].get("date") or daily_bars[-1].get("day") or len(daily_bars)
            date_range = f"{first_d} to {last_d}"

        eval_rows: List[Dict[str, Any]] = []
        prior_errors: List[float] = []
        prior_bias = 0.0
        for i in range(lookback, len(daily_bars)):
            hist_window = daily_bars[i - lookback:i]
            bar = daily_bars[i]
            gaps_w = [float(b.get("gap_pts", float(b["open"]) - float(b["prev_close"]))) for b in hist_window]
            mean_w = sum(gaps_w) / len(gaps_w)
            std_w = math.sqrt(sum((g - mean_w) ** 2 for g in gaps_w) / max(1, len(gaps_w) - 1))
            sig_pts = max(35.0, std_w)

            # Causal prediction: damped trailing mean + significance-gated bias offset
            gate = cls.compute_gated_bias_offset(prior_errors[-60:], prior_bias=prior_bias)
            prior_bias = gate["offset"]
            pred_gap = round(0.20 * mean_w + prior_bias, 2)
            real_gap = round(float(bar.get("gap_pts", float(bar["open"]) - float(bar["prev_close"]))), 2)
            err_pts = round(real_gap - pred_gap, 2)
            prior_errors.append(err_pts)

            # V-51: Do not count flat days (|real_gap| <= 30) as directional hits
            hit = 1 if (abs(real_gap) > 30.0 and (real_gap * pred_gap > 0)) else 0
            amp_acc = max(0.0, round((1.0 - (abs(err_pts) / (2.0 * sig_pts))) * 100.0, 2))
            css = round(0.5 * (hit * 100.0) + 0.5 * amp_acc, 2)

            eval_rows.append({
                "day": bar.get("day", i + 1),
                "predicted_gap_pts": pred_gap,
                "realized_gap_pts": real_gap,
                "absolute_error_pts": abs(err_pts),
                "expected_sigma_pts": round(sig_pts, 2),
                "lower_band_pts": round(pred_gap - 1.645 * sig_pts, 2),
                "upper_band_pts": round(pred_gap + 1.645 * sig_pts, 2),
                "directional_hit": hit,
                "amplitude_accuracy_pct": amp_acc,
                "composite_success_score": css,
                "confidence_score": 55.0 if abs(pred_gap) > 20.0 else 50.0,
            })

        summary = cls.calculate_rolling_metrics(eval_rows, current_bias_offset=prior_bias)
        summary["run_type"] = run_type
        summary["data_source"] = resolved_src
        summary["date_range"] = date_range
        return {
            "run_type": run_type,
            "label": run_label,
            "data_source": resolved_src,
            "date_range": date_range,
            "summary": summary,
            "rows": eval_rows,
            "seed": seed if run_type == "SYNTHETIC_SMOKE_TEST" else None,
            "n_years": n_years,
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
                    "| **Walk-Forward OLS Calibration** | Status: `STANDBY` | Pairs: `< 5 clean` | "
                    "Awaiting 5+ clean overnight evaluation pairs before activating OLS deltas. |"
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
        as_of_lbl = str(fwd_analysis.get("as_of") or as_of or datetime.now(IST_OFFSET).strftime("%Y-%m-%d %H:%M"))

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
    def run_distribution_walkforward_backtest(
        cls,
        daily_bars: Optional[List[Dict[str, Any]]] = None,
        lookback: int = 30,
        synthetic: bool = False,
        data_source: str = "",
        seed: int = 42,
        n_years: int = 3,
    ) -> Dict[str, Any]:
        """
        ENH-16 WP-C: Strictly causal walk-forward distribution backtest across 6 shadow models.
        Requires real daily_bars unless synthetic=True (labelled SYNTHETIC SMOKE TEST).
        Champion-challenger rule: n_oos >= 250, paired pinball CI < 0 vs baseline, and 90% coverage within +/-3 pts.
        """
        import random
        if not daily_bars:
            if not synthetic:
                raise ValueError(
                    "Real daily_bars required for distribution walk-forward backtest; pass synthetic=True only for a SYNTHETIC SMOKE TEST."
                )
            rng = random.Random(seed)
            n_days = max(lookback + 260, int(n_years) * 252)
            daily_bars = []
            px = 21500.0
            sig = 0.0085
            for idx in range(n_days):
                sh = rng.gauss(0.0, 1.0)
                sig = math.sqrt(0.000004 + 0.08 * ((sig * sh) ** 2) + 0.88 * (sig ** 2))
                nxt = max(1000.0, px * math.exp(sig * rng.gauss(0.0, 1.0)))
                vix = round(max(9.0, min(40.0, sig * math.sqrt(252.0) * 100.0 + rng.gauss(0.0, 0.5))), 2)
                daily_bars.append({
                    "trading_date": f"SYNTH-{idx+1:04d}",
                    "nifty_close": round(nxt, 2),
                    "india_vix": vix,
                })
                px = nxt
            run_type = "SYNTHETIC_SMOKE_TEST"
            run_label = "SYNTHETIC SMOKE TEST (NOT REAL NIFTY MARKET DATA)"
            resolved_src = f"Synthetic GARCH-like series (seed={seed})"
            date_range = f"N/A (synthetic {len(daily_bars)} bars)"
        else:
            run_type = "REAL_HISTORICAL_BACKTEST"
            run_label = "REAL HISTORICAL DISTRIBUTION WALK-FORWARD BACKTEST"
            resolved_src = data_source or "WP-A daily_market_snapshot"
            d0 = daily_bars[0].get("trading_date") or daily_bars[0].get("date") or "start"
            d1 = daily_bars[-1].get("trading_date") or daily_bars[-1].get("date") or "end"
            date_range = f"{d0} to {d1}"

        # Filter valid closes
        clean_bars = [
            b for b in daily_bars
            if (b.get("nifty_close") or b.get("close")) not in (None, "", 0, 0.0)
        ]
        if len(clean_bars) <= lookback + 5:
            raise ValueError(f"Insufficient valid daily_bars ({len(clean_bars)}) for lookback={lookback}.")

        models = ("vix_implied", "ewma", "har_rv", "garch_11", "blend_iv_rv", "gap_challenger")
        taus = ((0.05, "q05"), (0.25, "q25"), (0.50, "q50"), (0.75, "q75"), (0.95, "q95"))
        losses_by_model: Dict[str, List[float]] = {m: [] for m in models}
        cov90_by_model: Dict[str, List[int]] = {m: [] for m in models}
        closes_hist = [float(b.get("nifty_close") or b.get("close")) for b in clean_bars]

        for i in range(lookback, len(clean_bars)):
            prev_close = closes_hist[i - 1]
            realized_move = closes_hist[i] - prev_close
            vix_val = clean_bars[i - 1].get("india_vix")
            preds = cls.forecast_move_quantiles(
                spot_price=prev_close,
                india_vix=float(vix_val) if vix_val is not None else None,
                close_series=closes_hist[max(0, i - 90):i],
                horizon_days=1,
            )
            for m in models:
                qm = preds[m]
                pb = sum(
                    (tau - (1.0 if realized_move < qm[qk] else 0.0)) * (realized_move - qm[qk])
                    for tau, qk in taus
                ) / len(taus)
                losses_by_model[m].append(pb)
                cov90_by_model[m].append(1 if qm["q05"] <= realized_move <= qm["q95"] else 0)

        n_oos = len(losses_by_model["vix_implied"])
        base_losses = losses_by_model["vix_implied"]
        model_stats: Dict[str, Dict[str, Any]] = {}
        best_challenger = None
        best_diff_mean = 0.0

        for m in models:
            ml = losses_by_model[m]
            mean_pb = sum(ml) / n_oos
            cov_all = (sum(cov90_by_model[m]) / n_oos) * 100.0
            win120 = cov90_by_model[m][-120:]
            cov_120 = (sum(win120) / len(win120)) * 100.0

            diffs = [ml[j] - base_losses[j] for j in range(n_oos)]
            d_mean = sum(diffs) / n_oos
            d_se = math.sqrt(sum((d - d_mean) ** 2 for d in diffs) / max(1, n_oos - 1) / n_oos) if n_oos > 1 else 0.0
            ci_lo, ci_hi = round(d_mean - 1.96 * d_se, 4), round(d_mean + 1.96 * d_se, 4)

            beats_ci = (m != "vix_implied") and (n_oos >= 250) and (ci_hi < 0.0)
            cov_ok = abs(cov_all - 90.0) <= 3.0
            qualifies = beats_ci and cov_ok
            model_stats[m] = {
                "mean_pinball_loss": round(mean_pb, 4),
                "coverage_90_pct": round(cov_all, 1),
                "coverage_90_last120_pct": round(cov_120, 1),
                "diff_vs_baseline": round(d_mean, 4),
                "diff_ci_95": [ci_lo, ci_hi],
                "qualifies_champion": qualifies,
            }
            if qualifies and (best_challenger is None or d_mean < best_diff_mean):
                best_challenger = m
                best_diff_mean = d_mean

        base_cov120 = model_stats["vix_implied"]["coverage_90_last120_pct"]
        win_n = min(120, n_oos)
        reliability_str = f"stated 90% band covered {base_cov120:.1f}% of the last {win_n} days"

        return {
            "run_type": run_type,
            "run_label": run_label,
            "data_source": resolved_src,
            "date_range": date_range,
            "n_oos": n_oos,
            "baseline_model": "vix_implied",
            "champion": best_challenger,
            "outcome": f"CHAMPION:{best_challenger}" if best_challenger else "NO_MODEL_BEATS_BASELINE",
            "headline_allowed": best_challenger is not None,
            "reliability_statement": reliability_str,
            "models": model_stats,
        }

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
