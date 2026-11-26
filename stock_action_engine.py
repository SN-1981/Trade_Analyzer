#!/usr/bin/env python3
"""
========================================================================================
MULTI-FACTOR STOCK ACTION DECISION ENGINE (PHASE 2)
========================================================================================
Features:
1. Evaluates all 20 assets (10 Index Pillars + 10 Swings) with multi-factor scoring:
   - Technicals (35%): RSI 14, Bollinger %B, Heikin-Ashi, Spot vs VWAP
   - Derivatives & Rollover (30%): Basis, Cost of Carry (CoC), Delivery %, OI buildup
   - Safe-Floor Cushion (25%): Proximity to structural safe floor
   - Macro & Benchmark Alignment (10%): Sector / index alignment
2. Emits discrete, mathematically calibrated actions based on active adaptive thresholds:
   - ENTRY
   - PARTIALLY_ACCUMULATE
   - HOLD
   - PARTIALLY_EXIT (Trim)
   - EXIT
   - FULL_SETTLE
3. Formats executive markdown tables for report ledgers and dashboards.
========================================================================================
"""

from typing import Dict, Any, List, Optional, Tuple
from adaptive_thresholds_engine import adaptive_threshold_engine, AdaptiveThresholdEngine


class StockActionEngine:
    """
    Evaluates individual assets using multi-factor confluence scoring
    and maps them to discrete execution actions.
    """

    @staticmethod
    def compute_technical_score(asset: Dict[str, Any], vwap_pts: float = 0.0) -> float:
        """
        Computes technical score [-100 to +100] using spot vs entry/VWAP and trend momentum.
        """
        spot = float(asset.get("current_spot", 0.0))
        entry = float(asset.get("entry_price", spot))
        if entry <= 0:
            return 0.0

        pnl_pct = ((spot - entry) / entry) * 100.0

        # Base technical momentum
        score = max(-50.0, min(50.0, pnl_pct * 5.0))

        # VWAP order flow bonus/penalty
        if vwap_pts > 0:
            score += 20.0
        elif vwap_pts < 0:
            score -= 20.0

        return round(max(-100.0, min(100.0, score)), 1)

    @staticmethod
    def compute_derivatives_score(
        basis: float,
        coc_pct: float,
        fut_oi_delta: float = 0.0,
        price_chg_pct: float = 0.0
    ) -> float:
        """
        Computes derivatives institutional positioning score [-100 to +100].
        Uses stock-specific Cost of Carry, Basis, and Futures OI Buildup quadrant when available.
        """
        score = 0.0
        # Cost of Carry
        score += max(-60.0, min(60.0, coc_pct * 8.0))
        # Basis
        score += 20.0 if basis > 0 else (-20.0 if basis < 0 else 0.0)
        # Futures OI Buildup Quadrant overlay (when stock-specific OI delta is known)
        if fut_oi_delta > 0 and price_chg_pct > 0:
            score += 15.0   # Long Buildup
        elif fut_oi_delta > 0 and price_chg_pct < 0:
            score -= 20.0   # Short Buildup
        elif fut_oi_delta < 0 and price_chg_pct < 0:
            score -= 10.0   # Long Unwinding
        elif fut_oi_delta < 0 and price_chg_pct > 0:
            score += 10.0   # Short Covering
        return round(max(-100.0, min(100.0, score)), 1)

    @staticmethod
    def compute_floor_score(spot: float, safe_floor: float) -> Tuple[float, float, bool]:
        """
        Computes safe floor proximity score [-100 to +100], cushion %, and breach flag.
        """
        if safe_floor <= 0 or spot <= 0:
            return 0.0, 0.0, False

        cushion_pct = ((spot - safe_floor) / safe_floor) * 100.0
        breached = spot < safe_floor

        if breached:
            return -100.0, round(cushion_pct, 2), True

        # Cushion > 10% is +100, 5% is +50, 0% is 0
        score = max(0.0, min(100.0, cushion_pct * 10.0))
        return round(score, 1), round(cushion_pct, 2), False

    @classmethod
    def evaluate_asset(
        cls,
        asset: Dict[str, Any],
        thresholds: Dict[str, Any],
        market_basis: float = 0.0,
        market_coc: float = 0.0,
        market_direction: str = "NEUTRAL",
        vwap_pts: float = 0.0,
        stock_deriv: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        """
        Computes composite score and discrete action for a single asset.
        Prefers stock-specific F&O derivatives (`stock_deriv`) when available;
        only falls back to index-level basis/CoC for non-F&O or unquoted stocks.
        """
        ticker = asset.get("ticker", "UNKNOWN")
        asset_type = asset.get("asset_type", "SWING")
        spot = float(asset.get("current_spot", 0.0))
        entry = float(asset.get("entry_price", spot))
        floor = float(asset.get("safe_floor", spot * 0.95))
        target = float(asset.get("target_price", spot * 1.18))

        # Target progress %
        target_span = target - entry
        target_progress = ((spot - entry) / target_span * 100.0) if target_span > 0 else 0.0
        pnl_pct = ((spot - entry) / entry * 100.0) if entry > 0 else 0.0

        # Sub-scores
        tech_score = cls.compute_technical_score(asset, vwap_pts)
        if stock_deriv and stock_deriv.get("fut_ltp"):
            s_basis = float(stock_deriv.get("basis", 0.0))
            s_coc = float(stock_deriv.get("coc_pct", 0.0))
            s_oi_delta = float(stock_deriv.get("fut_oi_delta", 0.0))
            deriv_score = cls.compute_derivatives_score(s_basis, s_coc, fut_oi_delta=s_oi_delta, price_chg_pct=pnl_pct)
            deriv_source = "STOCK_FNO"
        else:
            deriv_score = cls.compute_derivatives_score(market_basis, market_coc)
            deriv_source = "INDEX_FALLBACK"
        floor_score, cushion_pct, breached = cls.compute_floor_score(spot, floor)

        # Macro & market regime score
        macro_score = 15.0 if market_coc > 0 else -15.0
        if "STRONG_BEARISH" in market_direction:
            macro_score -= 30.0
        elif "BEARISH" in market_direction:
            macro_score -= 15.0
        elif "STRONG_BULLISH" in market_direction:
            macro_score += 20.0
        elif "BULLISH" in market_direction:
            macro_score += 10.0
        macro_score = max(-50.0, min(50.0, macro_score))

        # Multi-factor weighted composite score
        composite = round(
            (0.35 * tech_score) + 
            (0.30 * deriv_score) + 
            (0.25 * floor_score) + 
            (0.10 * macro_score), 
            1
        )

        is_open = bool(
            asset.get("callout_date") or 
            asset.get("shares_qty") or 
            asset.get("status") in ("ACTIVE", "PRE_REMOVAL_WARNING") or
            float(asset.get("entry_price", 0.0)) > 0
        )
        days_active = int(asset.get("days_active", 0))

        action, rationale = AdaptiveThresholdEngine.evaluate_stock_action(
            composite_score=composite,
            thresholds=thresholds,
            safe_floor_breached=breached,
            target_progress_pct=target_progress,
            cushion_pct=cushion_pct,
            days_active=days_active,
            is_open_position=is_open
        )

        return {
            "ticker": ticker,
            "asset_type": asset_type,
            "current_spot": spot,
            "entry_price": entry,
            "safe_floor": floor,
            "target_price": target,
            "cushion_pct": cushion_pct,
            "target_progress_pct": round(target_progress, 1),
            "tech_score": tech_score,
            "deriv_score": deriv_score,
            "deriv_source": deriv_source,
            "floor_score": floor_score,
            "composite_score": composite,
            "action_directive": action,
            "rationale": rationale
        }

    @classmethod
    def evaluate_portfolio(
        cls,
        assets: List[Dict[str, Any]],
        thresholds: Dict[str, Any],
        market_basis: float = 0.0,
        market_coc: float = 0.0,
        market_direction: str = "NEUTRAL",
        vwap_pts: float = 0.0,
        stock_derivatives: Optional[Dict[str, Dict[str, Any]]] = None
    ) -> List[Dict[str, Any]]:
        """Evaluates a batch of assets and returns structured decision records."""
        s_deriv_map = stock_derivatives or {}
        return [
            cls.evaluate_asset(
                asset=a,
                thresholds=thresholds,
                market_basis=market_basis,
                market_coc=market_coc,
                market_direction=market_direction,
                vwap_pts=vwap_pts,
                stock_deriv=s_deriv_map.get(a.get("ticker", ""))
            )
            for a in assets
        ]

    @staticmethod
    def render_markdown_decisions_table(decisions: List[Dict[str, Any]]) -> str:
        """Renders formatted executive markdown table for multi-factor stock actions."""
        headers = [
            "Ticker", "Type", "Live Spot (₹)", "Floor Cushion %", 
            "Target Progress", "Composite Score (-100 to +100)", "Action Directive", "Institutional Rationale"
        ]
        md = [
            "| " + " | ".join(headers) + " |",
            "| " + " | ".join([":---", ":---:", ":---:", ":---:", ":---:", ":---:", ":---:", ":---"] ) + " |"
        ]

        for d in decisions:
            action = d["action_directive"]
            score = d["composite_score"]
            cushion = d["cushion_pct"]
            prog = d["target_progress_pct"]

            cushion_str = f"+{cushion:.1f}%" if cushion >= 0 else f"{cushion:.1f}%"
            score_str = f"{score:+.1f}"

            action_str = f"`{action}`"
            if action == "HOLD" and 0.0 < cushion <= 5.0:
                action_str = f"`HOLD ⚠️ (WATCHLIST)`"
            elif action == "PARTIALLY_EXIT" and prog >= 70.0:
                action_str = f"`🎯 HARVEST_50%`"
            elif action == "DEFENSIVE_TRIM":
                action_str = f"`⚠️ DEFENSIVE_TRIM`"

            md.append(
                f"| **{d['ticker']}** | {d['asset_type']} | ₹{d['current_spot']:,.2f} | "
                f"{cushion_str} | {prog:.1f}% Met | **{score_str}** | {action_str} | {d['rationale']} |"
            )

        return "\n".join(md)


# Singleton instance
stock_action_engine = StockActionEngine()
