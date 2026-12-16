#!/usr/bin/env python3
"""
========================================================================================
QUANTITATIVE TECHNICAL INDICATORS & DIRECTIONAL REGIME ENGINE (VERSION 19)
========================================================================================
Provides continuous technical directional gauging across Nifty 50 and Bank Nifty:
1. Relative Strength Index (RSI - 14 Period):
   - Measures momentum overbought (>70), oversold (<30), and centerline (50) bias.
2. Bollinger Bands (20 Period, 2 Standard Deviations):
   - Upper Band, 20 SMA Middle Band, Lower Band, %B Oscillator, and Volatility Bandwidth Squeeze.
3. Heikin-Ashi Candlestick Trend Smoothing:
   - Filters out random intraday noise to identify pure buying pressure (green without lower wicks),
     pure selling pressure (red without upper wicks), or consolidation dojis.
4. Volume-Weighted Average Price (VWAP):
   - Institutional intraday anchor. Evaluates whether bulls (>VWAP) or bears (<VWAP) control order flow.
5. Composite Directional Score & Strangle Skew Recommendations:
   - Synthesizes technical readings into actionable delta/gamma corridor skews.
========================================================================================
"""

import math
from typing import Dict, Any, List, Optional  # sweep: Tuple was unused


class TechnicalIndicatorEngine:
    """
    Computes RSI, Bollinger Bands, Heikin-Ashi, and VWAP metrics,
    synthesizing multi-indicator consensus into deterministic directional regimes.
    """

    @staticmethod
    def compute_rsi(prices: List[float], period: int = 14) -> float:
        """
        Calculates Wilder's 14-period Relative Strength Index.
        Accepts price series (oldest to newest).
        """
        if not prices or len(prices) < 2:
            return 50.0  # Neutral baseline if insufficient data

        deltas = [prices[i] - prices[i - 1] for i in range(1, len(prices))]
        if len(deltas) < period:
            # Short-sample approximation
            gains = [d for d in deltas if d > 0]
            losses = [abs(d) for d in deltas if d < 0]
            avg_g = sum(gains) / len(deltas) if deltas else 0.0
            avg_l = sum(losses) / len(deltas) if deltas else 0.0
        else:
            # First window average
            seed_deltas = deltas[:period]
            avg_g = sum(d for d in seed_deltas if d > 0) / period
            avg_l = sum(abs(d) for d in seed_deltas if d < 0) / period

            # Wilder's smoothing for subsequent periods
            for d in deltas[period:]:
                gain = d if d > 0 else 0.0
                loss = abs(d) if d < 0 else 0.0
                avg_g = (avg_g * (period - 1) + gain) / period
                avg_l = (avg_l * (period - 1) + loss) / period

        if avg_l == 0.0:
            return 100.0 if avg_g > 0 else 50.0
        rs = avg_g / avg_l
        rsi = 100.0 - (100.0 / (1.0 + rs))
        return round(rsi, 2)

    @staticmethod
    def compute_bollinger_bands(
        prices: List[float], 
        period: int = 20, 
        num_std: float = 2.0
    ) -> Dict[str, float]:
        """
        Calculates 20-period, 2-sigma Bollinger Bands.
        Returns middle_band, upper_band, lower_band, percent_b, and bandwidth_pct.
        """
        if not prices:
            return {
                "middle_band": 0.0,
                "upper_band": 0.0,
                "lower_band": 0.0,
                "percent_b": 0.5,
                "bandwidth_pct": 0.0,
                "regime": "NEUTRAL"
            }

        sample = prices[-period:] if len(prices) >= period else prices
        n = len(sample)
        sma = sum(sample) / n
        current_price = prices[-1]

        if n > 1:
            # V-13: Population std dev (N) matching standard TradingView / Bollinger convention
            variance = sum((p - sma) ** 2 for p in sample) / n
            std_dev = math.sqrt(variance)
        else:
            std_dev = current_price * 0.008  # Default ~0.8% volatility floor

        upper = round(sma + (num_std * std_dev), 2)
        lower = round(sma - (num_std * std_dev), 2)
        bandwidth = round(((upper - lower) / sma) * 100.0, 2) if sma > 0 else 0.0

        denom = upper - lower
        pct_b = round((current_price - lower) / denom, 2) if denom > 0 else 0.50

        if pct_b >= 1.0:
            regime = "UPPER_BAND_PIERCE"
        elif pct_b >= 0.8:
            regime = "UPPER_BAND_TEST"
        elif pct_b <= 0.0:
            regime = "LOWER_BAND_PIERCE"
        elif pct_b <= 0.2:
            regime = "LOWER_BAND_TEST"
        else:
            regime = "MID_BAND_CONSOLIDATION"

        return {
            "middle_band": round(sma, 2),
            "upper_band": upper,
            "lower_band": lower,
            "percent_b": pct_b,
            "bandwidth_pct": bandwidth,
            "regime": regime
        }

    @staticmethod
    def compute_heikin_ashi(
        open_p: float,
        high_p: float,
        low_p: float,
        close_p: float,
        prev_ha_open: Optional[float] = None,
        prev_ha_close: Optional[float] = None
    ) -> Dict[str, Any]:
        """
        Calculates smoothed Heikin-Ashi candlestick metrics and trend state:
        - HA_Close = (Open + High + Low + Close) / 4
        - HA_Open = (prev_ha_open + prev_ha_close) / 2
        - HA_High = max(High, HA_Open, HA_Close)
        - HA_Low = min(Low, HA_Open, HA_Close)
        """
        ha_close = round((open_p + high_p + low_p + close_p) / 4.0, 2)

        if prev_ha_open is not None and prev_ha_close is not None:
            ha_open = round((prev_ha_open + prev_ha_close) / 2.0, 2)
        else:
            ha_open = round((open_p + close_p) / 2.0, 2)

        ha_high = round(max(high_p, ha_open, ha_close), 2)
        ha_low = round(min(low_p, ha_open, ha_close), 2)

        is_green = ha_close >= ha_open
        body = abs(ha_close - ha_open)
        upper_wick = ha_high - max(ha_open, ha_close)
        lower_wick = min(ha_open, ha_close) - ha_low

        candle_range = (ha_high - ha_low) if ha_high > ha_low else 1.0

        # Pattern classification
        if body < (candle_range * 0.15) and upper_wick > 0 and lower_wick > 0:
            trend_state = "CONSOLIDATION_DOJI"
            signal = "NEUTRAL"
            desc = "Doji Spinning Top — Indecision / Momentum Pause"
        elif is_green:
            if lower_wick <= (candle_range * 0.05):
                trend_state = "BULLISH_NO_LOWER_WICK"
                signal = "STRONG_BULLISH"
                desc = "Pure Buying Pressure (Shaven Bottom)"
            else:
                trend_state = "BULLISH_WITH_WICK"
                signal = "MILD_BULLISH"
                desc = "Bullish Continuation with moderate support testing"
        else:
            if upper_wick <= (candle_range * 0.05):
                trend_state = "BEARISH_NO_UPPER_WICK"
                signal = "STRONG_BEARISH"
                desc = "Pure Selling Pressure (Shaven Head)"
            else:
                trend_state = "BEARISH_WITH_WICK"
                signal = "MILD_BEARISH"
                desc = "Bearish Pullback with overhead supply"

        return {
            "ha_open": ha_open,
            "ha_high": ha_high,
            "ha_low": ha_low,
            "ha_close": ha_close,
            "is_green": is_green,
            "trend_state": trend_state,
            "signal": signal,
            "desc": desc
        }

    @staticmethod
    def compute_vwap(
        high_p: float,
        low_p: float,
        close_p: float,
        open_p: Optional[float] = None,
        prev_close: Optional[float] = None,
        cumulative_value: Optional[float] = None,
        cumulative_volume: Optional[float] = None
    ) -> Dict[str, Any]:
        """
        Calculates intraday Volume-Weighted Average Price (VWAP).
        If cumulative value and volume exist from exchange feed: VWAP = value / volume.
        Otherwise calculates institutional intraday typical-price baseline:
        TP = (High + Low + Close) / 3 (anchored to prior close equilibrium).
        """
        if cumulative_value and cumulative_volume and cumulative_volume > 0:
            vwap = round(cumulative_value / cumulative_volume, 2)
            is_proxy = False
            source = "EXCHANGE_VWAP"
            lbl = "VWAP"
        else:
            op = open_p if open_p else close_p
            vwap = round((op + 2.0 * high_p + 2.0 * low_p + 3.0 * close_p) / 8.0, 2)
            is_proxy = True
            source = "TYPICAL_PRICE_PROXY"
            lbl = "TYPICAL-PRICE PROXY"

        diff_pts = round(close_p - vwap, 2)
        diff_pct = round((diff_pts / vwap) * 100.0, 2) if vwap > 0 else 0.0

        if diff_pct >= 0.25:
            bias = "BULLISH_ABOVE_VWAP"
            desc = f"Spot trading +{diff_pts:,.1f} pts (+{diff_pct:+.2f}%) above {lbl}."
        elif diff_pct <= -0.25:
            bias = "BEARISH_BELOW_VWAP"
            desc = f"Spot trading {diff_pts:,.1f} pts ({diff_pct:+.2f}%) below {lbl}."
        else:
            bias = "AT_VWAP_EQUILIBRIUM"
            desc = f"Spot oscillating around {lbl} (spread: {diff_pts:+.1f} pts, {diff_pct:+.2f}%)."

        return {
            "vwap": vwap,
            "diff_pts": diff_pts,
            "diff_pct": diff_pct,
            "bias": bias,
            "is_proxy": is_proxy,
            "source": source,
            "desc": desc
        }

    @classmethod
    def evaluate_technical_direction(
        cls,
        symbol: str,
        current_spot: float,
        ohlc: Optional[Dict[str, float]] = None,
        price_history: Optional[List[float]] = None,
        feed_stale: bool = False,
    ) -> Dict[str, Any]:
        """
        Synthesizes RSI, Bollinger Bands, Heikin-Ashi, and VWAP into a composite technical regime.
        Generates actionable directional guidance and short strangle skew recommendations.
        Returns NO_DATA when feed_stale is True or spot is missing/non-positive (V-56).
        """
        if feed_stale or current_spot is None or float(current_spot or 0.0) <= 0.0:
            spot_val = float(current_spot or 0.0)
            return {
                "symbol": symbol,
                "spot": spot_val,
                "rsi": None,
                "bollinger": {"upper_band": None, "lower_band": None, "percent_b": None},
                "heikin_ashi": {"signal": "NO_DATA"},
                "vwap": {"vwap": None, "diff_pct": None, "is_proxy": True, "status": "NO_DATA"},
                "composite_score": 0,
                "regime": "NO_DATA",
                "bias_badge": "⚪ NO_DATA",
                "strangle_skew": "NO_DATA",
                "skew_note": "Technical regime withheld — live spot feed is stale or unavailable.",
            }

        ohlc = ohlc or {}
        open_p = float(ohlc["open"]) if ohlc.get("open") is not None else float(current_spot)
        high_p = float(ohlc["high"]) if ohlc.get("high") is not None else max(open_p, float(current_spot))
        low_p = float(ohlc["low"]) if ohlc.get("low") is not None else min(open_p, float(current_spot))
        close_p = current_spot
        prev_raw = ohlc.get("previousClose") if ohlc.get("previousClose") is not None else ohlc.get("prev_close")
        prev_close = float(prev_raw) if prev_raw is not None else open_p

        # Build synthetic or provided price series for indicators
        if price_history and len(price_history) >= 5:
            hist = list(price_history)
            if hist[-1] != close_p:
                hist.append(close_p)
        else:
            # Reconstruct 20-period price curve around OHLC boundaries
            step = (close_p - prev_close) / 10.0 if prev_close else 0.0
            hist = [prev_close + (i * step) for i in range(10)]
            hist.extend([open_p, (open_p + high_p) / 2.0, high_p, (high_p + low_p) / 2.0, low_p, (low_p + close_p) / 2.0, close_p])

        # 1. Compute Individual Indicators
        rsi = cls.compute_rsi(hist, period=14)
        bb = cls.compute_bollinger_bands(hist, period=20, num_std=2.0)
        ha = cls.compute_heikin_ashi(open_p, high_p, low_p, close_p)
        vwap_data = cls.compute_vwap(high_p, low_p, close_p, open_p=open_p, prev_close=prev_close)

        # 2. Composite Directional Scoring (-100 to +100)
        score = 0

        # RSI contribution (-30 to +30)
        if rsi >= 65:
            score += 30
        elif rsi >= 55:
            score += 15
        elif rsi <= 35:
            score -= 30
        elif rsi <= 45:
            score -= 15

        # VWAP contribution (-30 to +30) — V-12: exclude TYPICAL_PRICE_PROXY from consensus vote
        if not vwap_data.get("is_proxy"):
            if vwap_data["bias"] == "BULLISH_ABOVE_VWAP":
                score += 30 if vwap_data["diff_pct"] >= 0.5 else 15
            elif vwap_data["bias"] == "BEARISH_BELOW_VWAP":
                score -= 30 if vwap_data["diff_pct"] <= -0.5 else -15

        # Heikin-Ashi contribution (-25 to +25)
        if ha["signal"] == "STRONG_BULLISH":
            score += 25
        elif ha["signal"] == "MILD_BULLISH":
            score += 15
        elif ha["signal"] == "STRONG_BEARISH":
            score -= 25
        elif ha["signal"] == "MILD_BEARISH":
            score -= 15

        # Bollinger %B contribution (-15 to +15)
        if bb["percent_b"] >= 0.8:
            score += 15
        elif bb["percent_b"] <= 0.2:
            score -= 15

        # 3. Classify Overall Regime
        if score >= 45:
            regime = "STRONG_BULLISH"
            bias_badge = "🟢 STRONG BULLISH"
            strangle_skew = "SKEW_PUTS_UP"
            skew_note = "Extend Call strikes further OTM to prevent gamma breaches; roll Put wings up closer to spot."
        elif score >= 15:
            regime = "MILD_BULLISH"
            bias_badge = "↗️ MILD BULLISH"
            strangle_skew = "SLIGHT_PUT_SKEW"
            skew_note = "Moderately bullish tone; ensure upper Call strike maintains at least 1.5% cushion."
        elif score <= -45:
            regime = "STRONG_BEARISH"
            bias_badge = "🔴 STRONG BEARISH"
            strangle_skew = "SKEW_CALLS_DOWN"
            skew_note = "Extend Put strikes further OTM to prevent delta blowouts; roll Call wings down closer to spot."
        elif score <= -15:
            regime = "MILD_BEARISH"
            bias_badge = "↘️ MILD BEARISH"
            strangle_skew = "SLIGHT_CALL_SKEW"
            skew_note = "Moderately bearish tone; ensure lower Put strike maintains at least 1.5% cushion."
        else:
            regime = "NEUTRAL_CONSOLIDATION"
            bias_badge = "⚪ CONSOLIDATION / RANGE"
            strangle_skew = "SYMMETRIC_STRANGLE"
            skew_note = "Oscillating within bands; symmetric OTM short strangle wings optimal for theta harvest."

        return {
            "symbol": symbol,
            "spot": current_spot,
            "rsi": rsi,
            "bollinger": bb,
            "heikin_ashi": ha,
            "vwap": vwap_data,
            "composite_score": score,
            "regime": regime,
            "bias_badge": bias_badge,
            "strangle_skew": strangle_skew,
            "skew_note": skew_note
        }

    @classmethod
    def render_markdown_radar(
        cls, 
        nifty_tech: Dict[str, Any], 
        banknifty_tech: Dict[str, Any]
    ) -> str:
        """
        Renders an institutional Technical Directional Radar table for Section 1 of reports.
        """
        headers = [
            "Index Benchmark", "Spot (₹)", "VWAP (₹)", "VWAP Spread", 
            "RSI (14)", "BB Upper (₹)", "BB Lower (₹)", "BB %B", 
            "Heikin-Ashi Candle", "Directional Signal"
        ]
        rows = []
        for d in [nifty_tech, banknifty_tech]:
            sym = d.get("symbol", "INDEX")
            spot = d.get("spot", 0.0)
            is_no_data = d.get("regime") == "NO_DATA"
            vwap_d = d.get("vwap", {})
            vwap = vwap_d.get("vwap")
            v_spread = vwap_d.get("diff_pct")
            rsi = d.get("rsi")
            bb_d = d.get("bollinger", {})
            bb_u = bb_d.get("upper_band")
            bb_l = bb_d.get("lower_band")
            bb_pct = bb_d.get("percent_b")
            ha_state = d.get("heikin_ashi", {}).get("signal", "NEUTRAL")
            ha_color = "⚪" if is_no_data or ha_state == "NO_DATA" else ("🟢" if "BULLISH" in ha_state else ("🔴" if "BEARISH" in ha_state else "⚪"))
            badge = d.get("bias_badge", "NEUTRAL")

            spot_s = f"**₹{spot:,.2f}**" if spot and not is_no_data else ("`NO_DATA`" if not spot else f"₹{spot:,.2f} *(stale)*")
            vwap_s = f"₹{vwap:,.2f}" if vwap is not None else "`NO_DATA`"
            v_spread_s = f"**{v_spread:+.2f}%**" if v_spread is not None else "`NO_DATA`"
            rsi_s = f"**{rsi:.1f}**" if rsi is not None else "`NO_DATA`"
            bb_u_s = f"₹{bb_u:,.2f}" if bb_u is not None else "`NO_DATA`"
            bb_l_s = f"₹{bb_l:,.2f}" if bb_l is not None else "`NO_DATA`"
            bb_pct_s = f"{bb_pct:.2f}" if bb_pct is not None else "`NO_DATA`"

            rows.append(
                f"| **{sym}** | {spot_s} | {vwap_s} | {v_spread_s} | "
                f"{rsi_s} | {bb_u_s} | {bb_l_s} | {bb_pct_s} | "
                f"{ha_color} `{ha_state}` | **{badge}** |"
            )

        table_md = "| " + " | ".join(headers) + " |\n"
        table_md += "| " + " | ".join([":---" if i == 0 else ":---:" for i in range(len(headers))]) + " |\n"
        table_md += "\n".join(rows) + "\n"

        notes = [
            f"* **Nifty Strangle Skew Directive:** `{nifty_tech.get('strangle_skew')}` — {nifty_tech.get('skew_note')}",
            f"* **Bank Nifty Strangle Skew Directive:** `{banknifty_tech.get('strangle_skew')}` — {banknifty_tech.get('skew_note')}"
        ]
        return table_md + "\n" + "\n".join(notes) + "\n"


technical_engine = TechnicalIndicatorEngine()
