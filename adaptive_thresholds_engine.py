#!/usr/bin/env python3
"""
========================================================================================
ADAPTIVE THRESHOLDS & FIBONACCI HARMONIC REGIME ENGINE (PHASE 2)
========================================================================================
Features:
1. Fibonacci-Anchored Base Thresholds (+61.8 Golden Pocket, +38.2 Retracement, -23.6 Consolidation).
2. Dynamic Volatility Regime Elasticity Multiplier:
   M_vol = clamp((VIX / 14.5)^0.35, 0.786, 1.272).
3. Evaluated periodically at after-hours session settlement (04:30 PM / 08:45 PM),
   preventing intra-day threshold jitter.
4. Maps normalized multi-factor composite scores [-100, +100] into 6 discrete actions:
   ENTRY, PARTIALLY_ACCUMULATE, HOLD, PARTIALLY_EXIT, EXIT, FULL_SETTLE.
========================================================================================
"""

import math
from typing import Dict, Any, Tuple, Optional  # sweep: List was unused


class AdaptiveThresholdEngine:
    """
    Mathematical threshold calibration engine utilizing Fibonacci ratios
    and India VIX volatility elasticity.
    """

    # Base Fibonacci anchors (derived from Golden Ratio phi = 1.618 and harmonics)
    BASE_ENTRY = 61.80        # Golden pocket breakout confirmation
    BASE_ACCUMULATE = 38.20   # Primary harmonic accumulation band
    BASE_HOLD_MIN = -23.60    # Shallow consolidation lower bound
    BASE_HOLD_MAX = 38.20     # Consolidation upper bound
    BASE_TRIM = -38.20        # Defensive trimming / profit preservation
    BASE_EXIT = -61.80        # Structural invalidation / stop loss

    BASELINE_VIX = 14.50      # Long-term median India VIX baseline
    VOL_ELASTICITY = 0.35     # Sub-linear elasticity damper to prevent over-reaction
    CLAMP_MIN = 0.786         # Fibonacci 78.6% floor clamp
    CLAMP_MAX = 1.272         # Fibonacci 127.2% ceiling clamp

    @classmethod
    def compute_volatility_multiplier(
        cls, 
        current_vix: float, 
        baseline_vix: float = BASELINE_VIX, 
        elasticity: float = VOL_ELASTICITY
    ) -> float:
        """
        Calculates volatility regime multiplier M_vol(T):
        M_vol = clamp( (VIX / baseline)^elasticity, 0.786, 1.272 )
        """
        safe_vix = max(8.0, min(60.0, float(current_vix)))
        raw_ratio = safe_vix / baseline_vix
        mult = math.pow(raw_ratio, elasticity)
        return round(max(cls.CLAMP_MIN, min(cls.CLAMP_MAX, mult)), 4)

    @classmethod
    def classify_regime(cls, current_vix: float, vol_mult: float) -> str:
        """Classifies the volatility regime."""
        if current_vix > 18.0 or vol_mult > 1.08:
            return "HIGH_VOL_EXPANSION"
        elif current_vix < 12.5 or vol_mult < 0.94:
            return "LOW_VOL_COMPRESSION"
        return "NORMAL_VOL"

    @classmethod
    def calibrate_session_thresholds(
        cls, 
        current_vix: float, 
        trading_date: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Calibrates the active discrete action thresholds for the session.
        Evaluated at after-hours session close (04:30 PM / 08:45 PM).
        """
        vol_mult = cls.compute_volatility_multiplier(current_vix)
        regime = cls.classify_regime(current_vix, vol_mult)

        # Apply multiplier and round to 2 decimals
        entry_t = min(85.0, round(cls.BASE_ENTRY * vol_mult, 2))
        accumulate_t = round(cls.BASE_ACCUMULATE * vol_mult, 2)
        hold_min_t = round(cls.BASE_HOLD_MIN * vol_mult, 2)
        hold_max_t = round(cls.BASE_HOLD_MAX * vol_mult, 2)
        trim_t = round(cls.BASE_TRIM * vol_mult, 2)
        exit_t = max(-85.0, round(cls.BASE_EXIT * vol_mult, 2))

        reason = (
            f"Fibonacci Harmonic with VIX={current_vix:.1f} (Multiplier: {vol_mult:.4f}x | Regime: {regime})"
        )

        return {
            "trading_date": trading_date or "",
            "regime_type": regime,
            "vix_level": round(current_vix, 2),
            "vol_multiplier": vol_mult,
            "entry_threshold": entry_t,
            "accumulate_threshold": accumulate_t,
            "hold_min": hold_min_t,
            "hold_max": hold_max_t,
            "trim_threshold": trim_t,
            "exit_threshold": exit_t,
            "calibration_reason": reason
        }

    @classmethod
    def evaluate_stock_action(
        cls,
        composite_score: float,
        thresholds: Dict[str, Any],
        safe_floor_breached: bool = False,
        target_progress_pct: float = 0.0,
        cushion_pct: float = 0.0,
        days_active: int = 0,
        is_open_position: bool = False
    ) -> Tuple[str, str]:
        """
        Maps an asset's multi-factor score into one of the 6 canonical discrete actions:
        - ENTRY
        - PARTIALLY_ACCUMULATE
        - HOLD
        - PARTIALLY_EXIT
        - EXIT
        - FULL_SETTLE
        """
        # 1. Hard Overrides: Structural Safe Floor Breach
        if safe_floor_breached:
            return "EXIT", "Structural safe floor breached (Automated capital protection exit)"

        # 2. Terminal Score Exhaustion
        if composite_score <= -85.0:
            return "FULL_SETTLE", "Terminal score exhaustion (Full liquidation / settle)"

        entry_t = thresholds.get("entry_threshold", cls.BASE_ENTRY)
        accum_t = thresholds.get("accumulate_threshold", cls.BASE_ACCUMULATE)
        trim_t = thresholds.get("trim_threshold", cls.BASE_TRIM)
        exit_t = thresholds.get("exit_threshold", cls.BASE_EXIT)

        # 3. 100% Target Met: Strong Hold Runner override if composite_score >= entry_t;
        # otherwise FULL_SETTLE so position is exited and removed from future schedules.
        if target_progress_pct >= 100.0:
            if is_open_position and composite_score >= entry_t:
                return (
                    "HOLD",
                    f"🚀 Strong Hold Runner ({target_progress_pct:.1f}% Target Met, Score {composite_score:+.1f} >= {entry_t:+.1f}): Hold with trailing stop for further gains.",
                )
            return (
                "FULL_SETTLE",
                f"🎯 Target Achieved ({target_progress_pct:.1f}% Met, Score {composite_score:+.1f} < {entry_t:+.1f}): Full profit harvest & capital release.",
            )

        # 4. 70% Target Progress Harvest Zone (Lock 50% Profit & Trail Stop)
        # For positions approaching target, profit taking MUST override momentum score!
        if target_progress_pct >= 70.0:
            return "PARTIALLY_EXIT", f"🎯 Target Progress {target_progress_pct:.1f}% Met >= 70% (Lock 50% profit, trail runner stop to lock gains)"

        # 5. Immediate Stop Loss Proximity Alert (Within 2.5% of Floor)
        if 0.0 < cushion_pct <= 2.5:
            if composite_score <= trim_t:
                return "PARTIALLY_EXIT", f"⚠️ Pre-Breach Defensive Trim (Cushion +{cushion_pct:.2f}%, Score {composite_score:+.1f} <= {trim_t:+.1f}): Trim 50% before floor breach."
            return "DEFENSIVE_TRIM", f"⚠️ Floor Stop Alert: Cushion only +{cushion_pct:.2f}% above Safe Floor. Immediate defensive surveillance."

        # 6. Standard Threshold Mapping
        if composite_score >= entry_t:
            if is_open_position:
                return "HOLD", f"🟢 Bullish Continuation: Score {composite_score:+.1f}/100 crosses Entry trigger ({entry_t:+.1f}). Existing position: active trailing stop."
            return "ENTRY", f"Confirmed Bullish Breakout: Score {composite_score:+.1f}/100 crosses Entry trigger ({entry_t:+.1f})"
        elif composite_score >= accum_t:
            return "PARTIALLY_ACCUMULATE", f"Institutional Accumulation: Score {composite_score:+.1f}/100 in Accumulation Zone ({accum_t:+.1f} to {entry_t:+.1f})"
        elif composite_score > trim_t:
            if 0.0 < cushion_pct <= 5.0:
                return "HOLD", f"⚠️ Potential Exit Watchlist: Score {composite_score:+.1f}/100 | Thin Safe Floor cushion (+{cushion_pct:.2f}%). Close surveillance for defensive exit on breach."
            if days_active >= 55 and target_progress_pct < 40.0:
                return "HOLD", f"⏳ Max Horizon Review (8–12w): Active {days_active} trading days (~1Q) with {target_progress_pct:.1f}% progress. Reassess for exit/rotation."
            if days_active >= 30 and target_progress_pct <= 5.0:
                return "HOLD", f"⏳ Mid-Horizon Review (4–6w): Active {days_active} trading days with stagnant momentum ({target_progress_pct:.1f}% progress). Monitor for 8–12w breakout or rotation."
            return "HOLD", f"Core Holding Band Intact: Score {composite_score:+.1f}/100 within Neutral Range ({trim_t:+.1f} to {accum_t:+.1f})"
        elif composite_score > exit_t:
            return "PARTIALLY_EXIT", f"Defensive Trimming Alert: Score {composite_score:+.1f}/100 slipped below Trim trigger ({trim_t:+.1f})"
        else:
            return "EXIT", f"Structural Invalidation: Score {composite_score:+.1f}/100 breached Exit stop ({exit_t:+.1f})"


# Singleton instance
adaptive_threshold_engine = AdaptiveThresholdEngine()
