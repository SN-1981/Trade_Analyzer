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
from trade_classifier import classify_risk


class StockActionEngine:
    """
    Evaluates individual assets using multi-factor confluence scoring
    and maps them to discrete execution actions.
    """

    @staticmethod
    def compute_technical_score(asset: Dict[str, Any], vwap_pts: float = 0.0, day_chg_pct: Optional[float] = None) -> float:
        """
        Computes technical score [-100 to +100] using spot vs entry/VWAP, intraday momentum,
        and optional per-stock RSI / 20-DMA breakdown when supplied.
        """
        spot = float(asset.get("current_spot", 0.0))
        entry = float(asset.get("entry_price", spot))
        if entry <= 0:
            return 0.0

        pnl_pct = ((spot - entry) / entry) * 100.0

        # Base technical momentum
        score = max(-50.0, min(50.0, pnl_pct * 5.0))

        # Intraday per-stock momentum (when available)
        chg = day_chg_pct if day_chg_pct is not None else asset.get("day_change_pct", asset.get("pchange"))
        if chg is not None:
            score += max(-20.0, min(20.0, float(chg) * 5.0))

        # Per-stock RSI / 20-DMA / EMA-slope deterioration (when supplied)
        if asset.get("rsi_14") is not None:
            rsi_v = float(asset["rsi_14"])
            if rsi_v < 35.0:
                score -= 15.0
            elif rsi_v > 65.0:
                score += 10.0
        if asset.get("dma20") and spot > 0 and spot < float(asset["dma20"]):
            score -= 15.0
        if asset.get("ema_slope_pct") is not None:
            score += max(-15.0, min(15.0, float(asset["ema_slope_pct"]) * 10.0))
        if asset.get("renko_trend") is not None:
            # +1..+N green bricks = +10; -2 or more red reversal bricks = -15
            r_tr = int(asset["renko_trend"])
            if r_tr <= -2:
                score -= 15.0
            elif r_tr >= 2:
                score += 10.0
        if asset.get("ichimoku_signal"):
            ichi = str(asset["ichimoku_signal"]).upper()
            if ichi == "ABOVE_KUMO":
                score += 10.0
            elif ichi == "BELOW_KUMO":
                score -= 15.0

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
        price_chg_pct: float = 0.0,
        stock_pcr: Optional[float] = None,
        put_wall: float = 0.0,
        spot: float = 0.0
    ) -> float:
        """
        Computes derivatives institutional positioning score [-100 to +100].
        Uses stock-specific Cost of Carry, Basis, Futures OI Buildup quadrant,
        and per-stock Options PCR / Put-Wall breach when available.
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
        # Per-stock Options OI overlay (when stock option chain is available)
        if stock_pcr is not None:
            if stock_pcr < 0.75:
                score -= 15.0
            elif stock_pcr >= 1.15:
                score += 10.0
        if put_wall > 0 and spot > 0 and spot < put_wall:
            score -= 20.0  # Put Wall support broken
        return round(max(-100.0, min(100.0, score)), 1)

    @staticmethod
    def compute_atr_chandelier_floor(
        closes: List[float],
        highs: Optional[List[float]] = None,
        lows: Optional[List[float]] = None,
        period: int = 14,
        k: float = 2.0,
    ) -> float:
        """
        Computes a volatility-normalized Chandelier trailing stop floor:
        HighestClose_period - k * ATR_period. Returns 0.0 if insufficient bars.
        """
        if not closes or len(closes) < 2:
            return 0.0
        n = min(period, len(closes) - 1)
        trs = []
        for i in range(-n, 0):
            h = float(highs[i]) if highs and len(highs) == len(closes) else float(closes[i])
            l = float(lows[i]) if lows and len(lows) == len(closes) else float(closes[i])
            pc = float(closes[i - 1])
            trs.append(max(h - l, abs(h - pc), abs(l - pc)))
        atr = sum(trs) / len(trs) if trs else 0.0
        hi_ref = max(float(c) for c in closes[-(n + 1):])
        return round(max(0.0, hi_ref - k * atr), 2)

    @staticmethod
    def compute_renko_signal(
        closes: List[float],
        brick_size: Optional[float] = None,
        atr_period: int = 14,
    ) -> Dict[str, Any]:
        """
        Deterministic ATR-normalized Renko brick builder (`0.5 * ATR_14` default brick).
        Returns {brick_size, last_direction (+1/-1/0), streak (signed consecutive bricks)}.
        """
        if not closes or len(closes) < 2:
            return {"brick_size": 0.0, "last_direction": 0, "streak": 0}
        b_size = float(brick_size) if brick_size and brick_size > 0 else 0.0
        if b_size <= 0.0:
            n = min(atr_period, len(closes) - 1)
            diffs = [abs(float(closes[i]) - float(closes[i - 1])) for i in range(-n, 0)]
            b_size = round(max(0.01, (sum(diffs) / len(diffs)) * 0.5), 4)
        anchor = float(closes[0])
        bricks: List[int] = []
        for c in closes[1:]:
            price = float(c)
            while price >= anchor + b_size:
                anchor += b_size
                bricks.append(1)
            while price <= anchor - b_size:
                anchor -= b_size
                bricks.append(-1)
        if not bricks:
            return {"brick_size": b_size, "last_direction": 0, "streak": 0}
        last_dir = bricks[-1]
        streak = 0
        for b in reversed(bricks):
            if b == last_dir:
                streak += last_dir
            else:
                break
        return {"brick_size": b_size, "last_direction": last_dir, "streak": streak}

    @staticmethod
    def compute_ichimoku_signal(
        highs: List[float],
        lows: List[float],
        closes: List[float],
    ) -> Dict[str, Any]:
        """
        Deterministic Ichimoku Kinko Hyo (9 / 26 / 52) swing cloud filter.
        Pure rolling midpoints (zero repainting).
        """
        n = min(len(highs), len(lows), len(closes))
        if n < 26:
            return {"tenkan": 0.0, "kijun": 0.0, "senkou_a": 0.0, "senkou_b": 0.0, "cloud_status": "INSUFFICIENT_BARS"}

        def _mid(arr_h: List[float], arr_l: List[float], p: int) -> float:
            w = min(p, len(arr_h))
            return round((max(arr_h[-w:]) + min(arr_l[-w:])) / 2.0, 2)

        tenkan = _mid(highs, lows, 9)
        kijun = _mid(highs, lows, 26)
        senkou_a = round((tenkan + kijun) / 2.0, 2)
        senkou_b = _mid(highs, lows, 52)
        spot = float(closes[-1])
        top = max(senkou_a, senkou_b)
        bot = min(senkou_a, senkou_b)
        if spot > top:
            status = "ABOVE_KUMO"
        elif spot < bot:
            status = "BELOW_KUMO"
        else:
            status = "INSIDE_KUMO"
        return {
            "tenkan": tenkan,
            "kijun": kijun,
            "senkou_a": senkou_a,
            "senkou_b": senkou_b,
            "cloud_status": status,
        }

    @staticmethod
    def compute_floor_score(spot: float, safe_floor: float, price_chg_pct: float = 0.0) -> Tuple[float, float, bool]:
        """
        Computes safe floor proximity score [-100 to +100], cushion %, and breach flag.
        Applies a pre-breach approach penalty when cushion <= 3.0% and price momentum is negative,
        so deteriorating swings warn/trim before touching safe_floor.
        """
        if safe_floor <= 0 or spot <= 0:
            return 0.0, 0.0, False

        cushion_pct = ((spot - safe_floor) / safe_floor) * 100.0
        breached = spot < safe_floor

        if breached:
            return -100.0, round(cushion_pct, 2), True

        if cushion_pct <= 3.0 and price_chg_pct < 0.0:
            # Progressive pre-breach penalty: 0 at 3.0% cushion down to -60.0 at 0.0% cushion
            penalty = -round(((3.0 - cushion_pct) / 3.0) * 60.0, 1)
            return penalty, round(cushion_pct, 2), False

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
        day_chg = (stock_deriv or {}).get("day_change_pct", asset.get("day_change_pct", asset.get("pchange")))
        eff_chg = float(day_chg) if day_chg is not None else pnl_pct
        tech_score = cls.compute_technical_score(asset, vwap_pts, day_chg_pct=float(day_chg) if day_chg is not None else None)
        if stock_deriv and stock_deriv.get("fut_ltp"):
            s_basis = float(stock_deriv.get("basis", 0.0))
            s_coc = float(stock_deriv.get("coc_pct", 0.0))
            s_oi_delta = float(stock_deriv.get("fut_oi_delta", 0.0))
            s_pcr = stock_deriv.get("stock_pcr")
            s_put_wall = float(stock_deriv.get("put_wall") or 0.0)
            deriv_score = cls.compute_derivatives_score(
                s_basis, s_coc, fut_oi_delta=s_oi_delta, price_chg_pct=eff_chg,
                stock_pcr=float(s_pcr) if s_pcr is not None else None, put_wall=s_put_wall, spot=spot
            )
            deriv_source = "STOCK_FNO"
        else:
            deriv_score = cls.compute_derivatives_score(market_basis, market_coc)
            deriv_source = "INDEX_FALLBACK"
        floor_score, cushion_pct, breached = cls.compute_floor_score(spot, floor, price_chg_pct=eff_chg)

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
            "Target Progress", "Composite Score (-100 to +100)", "Action Directive", "Institutional Rationale", "Risk Bucket"
        ]
        md = [
            "| " + " | ".join(headers) + " |",
            "| " + " | ".join([":---"] * len(headers)) + " |"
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

            risk_bucket = classify_risk(d).name

            md.append(
                f"| **{d['ticker']}** | {d['asset_type']} | ₹{d['current_spot']:,.2f} | "
                f"{cushion_str} | {prog:.1f}% Met | **{score_str}** | {action_str} | {d['rationale']} | {risk_bucket} |"
            )

        return "\n".join(md)


# Singleton instance
stock_action_engine = StockActionEngine()
