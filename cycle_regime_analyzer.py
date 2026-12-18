#!/usr/bin/env python3
"""
========================================================================================
CYCLE & REGIME ANALYZER (PHASE 2: HURST EXPONENT + FLD INDICATOR)
========================================================================================
Implements:
1. Hurst's Time Cycle (Rescaled Range R/S Exponent):
   - Classifies persistence regime: PERSISTENT_TREND (H > 0.55), RANDOM_WALK (0.45-0.55),
     or MEAN_REVERTING (H < 0.45).
   - Produces a bounded `band_width_factor` (0.90x to 1.10x) for forecast confidence bands.
2. FLD (Future Line of Demarcation) Indicator:
   - Projects median price forward by half the dominant fractal cycle period.
   - Classifies 09:15 AM opening bias (`FLD_BULLISH_GO`, `FLD_BEARISH_GO`, `FLD_FADE_NEUTRAL`).

Non-Dilution Guarantee:
   Used strictly as a band-width & opening-bias overlay. Never alters core VWAP, RSI(14),
   Bollinger Bands(20, 2), Options Greeks/OI/PCR, Heavyweights, or Futures Buildup weights.
========================================================================================
"""

import math
from typing import Dict, Any, List, Optional


class CycleRegimeAnalyzer:
    """Deterministic Hurst R/S Exponent and FLD Cycle Regime Analyzer."""

    @staticmethod
    def compute_hurst_exponent(close_series: Optional[List[float]]) -> Dict[str, Any]:
        """
        Computes Hurst Exponent via Rescaled Range (R/S) analysis on log-returns.
        Returns dict with hurst_exponent, regime, band_width_factor, bars_used, is_partial_window.
        """
        vals = [float(x) for x in (close_series or []) if x is not None and float(x) > 0]
        n = len(vals)
        if n < 20:
            return {
                "hurst_exponent": 0.50,
                "regime": "RANDOM_WALK",
                "band_width_factor": 1.00,
                "bars_used": n,
                "is_partial_window": True,
            }

        returns = [math.log(vals[i] / vals[i - 1]) for i in range(1, n) if vals[i - 1] > 0]
        m = len(returns)
        if m < 16:
            return {
                "hurst_exponent": 0.50,
                "regime": "RANDOM_WALK",
                "band_width_factor": 1.00,
                "bars_used": n,
                "is_partial_window": True,
            }

        # Evaluate R/S across dyadic chunk sizes
        lags: List[int] = []
        rs_vals: List[float] = []
        chunk = 8
        while chunk <= m // 2:
            num_chunks = m // chunk
            rs_list = []
            for idx in range(num_chunks):
                sub = returns[idx * chunk:(idx + 1) * chunk]
                mean_r = sum(sub) / chunk
                dev = []
                acc = 0.0
                for r in sub:
                    acc += (r - mean_r)
                    dev.append(acc)
                r_range = max(dev) - min(dev)
                var = sum((r - mean_r) ** 2 for r in sub) / chunk
                std = math.sqrt(var)
                if std > 1e-12 and r_range > 0:
                    rs_list.append(r_range / std)
            if rs_list:
                lags.append(chunk)
                rs_vals.append(sum(rs_list) / len(rs_list))
            chunk *= 2

        if len(lags) < 2:
            # Fallback single-window R/S estimate
            mean_r = sum(returns) / m
            acc = 0.0
            dev = []
            for r in returns:
                acc += (r - mean_r)
                dev.append(acc)
            r_range = max(dev) - min(dev)
            std = math.sqrt(sum((r - mean_r) ** 2 for r in returns) / m)
            if std > 1e-12 and r_range > 0:
                h_est = math.log(r_range / std) / math.log(m)
            else:
                h_est = 0.50
        else:
            log_x = [math.log(x) for x in lags]
            log_y = [math.log(y) for y in rs_vals]
            mx = sum(log_x) / len(log_x)
            my = sum(log_y) / len(log_y)
            num = sum((x - mx) * (y - my) for x, y in zip(log_x, log_y))
            den = sum((x - mx) ** 2 for x in log_x)
            h_est = (num / den) if den > 1e-12 else 0.50

        h_clamped = round(max(0.15, min(0.85, h_est)), 3)
        if h_clamped > 0.55:
            regime = "PERSISTENT_TREND"
            bw_factor = 1.10
        elif h_clamped < 0.45:
            regime = "MEAN_REVERTING"
            bw_factor = 0.90
        else:
            regime = "RANDOM_WALK"
            bw_factor = 1.00

        return {
            "hurst_exponent": h_clamped,
            "regime": regime,
            "band_width_factor": bw_factor,
            "bars_used": n,
            "is_partial_window": n < 60,
        }

    @staticmethod
    def compute_fld_indicator(close_series: Optional[List[float]]) -> Dict[str, Any]:
        """
        Computes Hurst Future Line of Demarcation (FLD) for 09:15 AM opening bias (go vs fade).
        Uses 5-bar Williams fractals with peaks AND troughs to estimate half-cycle shift,
        plus 20d/40d FLD confluence and symmetric price projection (B-04 fix).
        """
        vals = [float(x) for x in (close_series or []) if x is not None and float(x) > 0]
        n = len(vals)
        if n < 4:
            curr = vals[-1] if vals else 0.0
            return {
                "fld_value": round(curr, 2),
                "cycle_period": 10,
                "half_cycle_shift": 5,
                "fld_spread_pct": 0.0,
                "opening_bias": "FLD_FADE_NEUTRAL",
            }

        # Detect 5-bar Williams fractal peaks AND troughs
        peaks = []
        troughs = []
        if n >= 5:
            for i in range(2, n - 2):
                window = vals[i - 2:i + 3]
                if vals[i] == max(window):
                    peaks.append(i)
                if vals[i] == min(window):
                    troughs.append(i)

        # ZigZag trough-to-trough cycles (alternative detection method)
        # Detect ZigZag peaks/troughs with configurable reversal threshold
        zigzag_peaks = []
        zigzag_troughs = []
        if n >= 3:
            # Simple ZigZag: find local extrema with minimum distance
            zigzag_threshold = max(1.0, 0.005 * vals[0])  # 0.5% of first value or 1.0 minimum
            last_extremum_idx = -1
            last_extremum_type = None  # 'peak' or 'trough'
            last_extremum_val = vals[0]

            for i in range(1, n - 1):
                if vals[i] > vals[i - 1] and vals[i] > vals[i + 1]:
                    # Potential peak
                    if vals[i] - last_extremum_val >= zigzag_threshold and last_extremum_type != 'peak':
                        zigzag_peaks.append(i)
                        last_extremum_idx = i
                        last_extremum_type = 'peak'
                        last_extremum_val = vals[i]
                elif vals[i] < vals[i - 1] and vals[i] < vals[i + 1]:
                    # Potential trough
                    if last_extremum_val - vals[i] >= zigzag_threshold and last_extremum_type != 'trough':
                        zigzag_troughs.append(i)
                        last_extremum_idx = i
                        last_extremum_type = 'trough'
                        last_extremum_val = vals[i]

        # Use ZigZag extrema if available, otherwise fall back to Williams fractals
        if zigzag_peaks and zigzag_troughs:
            peaks = zigzag_peaks
            troughs = zigzag_troughs

        # Estimate dominant cycle period from peak-to-peak or trough-to-trough spacing
        all_extrema = sorted(set(peaks + troughs))
        if len(all_extrema) >= 2:
            diffs = [all_extrema[k] - all_extrema[k - 1] for k in range(1, len(all_extrema)) if all_extrema[k] - all_extrema[k - 1] > 1]
            if diffs:
                est_period = max(4, min(40, round(sum(diffs) / len(diffs))))
            else:
                est_period = min(10, max(4, n // 2))
        elif len(peaks) >= 2:
            diffs = [peaks[k] - peaks[k - 1] for k in range(1, len(peaks))]
            est_period = max(4, min(40, round(sum(diffs) / len(diffs))))
        else:
            est_period = min(10, max(4, n // 2))

        half_shift = max(2, est_period // 2)

        # Cycle-phase % (early vs late-cycle turn window)
        # Position within current half-cycle: 0% = trough, 50% = midpoint, 100% = peak
        cycle_phase_pct = 0.0
        if len(all_extrema) >= 2:
            last_extremum_idx = all_extrema[-1]
            prev_extremum_idx = all_extrema[-2]
            half_cycle_len = last_extremum_idx - prev_extremum_idx
            if half_cycle_len > 0:
                cycle_phase_pct = min(100.0, max(0.0, ((n - 1 - last_extremum_idx) / half_cycle_len) * 100.0))
            else:
                cycle_phase_pct = 50.0  # default to midpoint
        elif len(peaks) >= 2:
            last_peak = peaks[-1]
            prev_peak = peaks[-2]
            half_cycle_len = last_peak - prev_peak
            if half_cycle_len > 0:
                cycle_phase_pct = min(100.0, max(0.0, ((n - 1 - last_peak) / half_cycle_len) * 100.0))
            else:
                cycle_phase_pct = 50.0
        else:
            cycle_phase_pct = 50.0

        # Determine cycle phase label
        if cycle_phase_pct <= 25.0:
            cycle_phase_label = "EARLY"
        elif cycle_phase_pct <= 75.0:
            cycle_phase_label = "MID"
        else:
            cycle_phase_label = "LATE"

        half_shift = max(2, est_period // 2)
        ref_idx = max(0, n - 1 - half_shift)
        fld_val = round(vals[ref_idx], 2)
        curr = vals[-1]
        spread_pct = round(((curr - fld_val) / fld_val) * 100.0, 2) if fld_val > 0 else 0.0

        # Slope check over last 2 FLD points
        prev_ref_idx = max(0, ref_idx - 1)
        fld_rising = vals[ref_idx] >= vals[prev_ref_idx]

        # 20d/40d FLD confluence (if enough data)
        confluence_bull = False
        confluence_bear = False
        if n >= 40:
            fld_20 = vals[max(0, n - 1 - 10)]  # ~20d half-cycle
            fld_40 = vals[max(0, n - 1 - 20)]  # ~40d half-cycle
            confluence_bull = (curr > fld_val and curr > fld_20 and curr > fld_40)
            confluence_bear = (curr < fld_val and curr < fld_20 and curr < fld_40)

        # Symmetric price projection (project half-cycle forward)
        projected_up = round(curr + (curr - fld_val), 2) if fld_val > 0 else curr
        projected_dn = round(curr - (fld_val - curr), 2) if fld_val > 0 else curr

        if curr > fld_val and spread_pct >= 0.25 and fld_rising:
            opening_bias = "FLD_BULLISH_GO"
            if confluence_bull:
                opening_bias = "FLD_BULLISH_GO_STRONG"
        elif curr < fld_val and spread_pct <= -0.25 and not fld_rising:
            opening_bias = "FLD_BEARISH_GO"
            if confluence_bear:
                opening_bias = "FLD_BEARISH_GO_STRONG"
        else:
            opening_bias = "FLD_FADE_NEUTRAL"

        return {
            "fld_value": fld_val,
            "cycle_period": est_period,
            "half_cycle_shift": half_shift,
            "fld_spread_pct": spread_pct,
            "opening_bias": opening_bias,
            "projected_target_up": projected_up,
            "projected_target_dn": projected_dn,
            "peaks_detected": len(peaks),
            "troughs_detected": len(troughs),
            "zigzag_peaks_detected": len(zigzag_peaks),
            "zigzag_troughs_detected": len(zigzag_troughs),
            "cycle_phase_pct": round(cycle_phase_pct, 2),
            "cycle_phase_label": cycle_phase_label,
            "confluence_20_40d": "BULL" if confluence_bull else ("BEAR" if confluence_bear else "NONE"),
        }

    @classmethod
    def analyze(cls, close_series: Optional[List[float]]) -> Dict[str, Any]:
        """Runs combined Hurst Exponent + FLD Cycle Regime analysis."""
        hurst = cls.compute_hurst_exponent(close_series)
        fld = cls.compute_fld_indicator(close_series)
        return {
            "hurst_exponent": hurst["hurst_exponent"],
            "hurst_regime": hurst["regime"],
            "band_width_factor": hurst["band_width_factor"],
            "bars_used": hurst["bars_used"],
            "is_partial_window": hurst["is_partial_window"],
            "fld_value": fld["fld_value"],
            "fld_cycle_period": fld["cycle_period"],
            "fld_spread_pct": fld["fld_spread_pct"],
            "fld_opening_bias": fld["opening_bias"],
        }


cycle_regime_analyzer = CycleRegimeAnalyzer()
