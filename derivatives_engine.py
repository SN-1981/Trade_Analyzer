#!/usr/bin/env python3
r"""
========================================================================================
QUANTITATIVE DERIVATIVES & ROLLOVER SURFACE ENGINE (PHASE 2)
========================================================================================
Features:
1. Futures Basis ($F - S$) & Annualized Cost of Carry ($CoC$).
2. Expiry Rollover Pace ($Roll\% = (OI_{next} + OI_{far}) / OI_{total}$).
3. Put-Call Ratio ($PCR_{OI}$ and $PCR_{VOL}$).
4. Strike-Wise Max Pain Equilibrium Calculation.
5. Implied Volatility (IV) Skew ($\Delta IV_{25\Delta} = IV_{PE} - IV_{CE}$).
6. Net Gamma Exposure ($GEX$) tracking volatility dampening vs acceleration regimes.
7. Renders markdown derivatives telemetry summaries.
========================================================================================
"""

import math
from typing import Dict, Any, List, Optional, Tuple


class DerivativesEngine:
    """
    Mathematical modeling for index and equity derivatives, futures basis,
    and open interest surface dynamics.
    """

    @staticmethod
    def compute_basis(fut_price: float, spot_price: float) -> float:
        """Computes basis in price points: Basis = Futures - Spot."""
        return round(float(fut_price) - float(spot_price), 2)

    @staticmethod
    def compute_cost_of_carry(fut_price: float, spot_price: float, dte_days: float) -> float:
        """
        Computes annualized Cost of Carry %:
        CoC = ((Futures - Spot) / Spot) * (365 / max(1.0, DTE)) * 100%
        """
        if spot_price <= 0:
            return 0.0
        safe_dte = max(1.0, float(dte_days))
        diff = float(fut_price) - float(spot_price)
        coc = (diff / float(spot_price)) * (365.0 / safe_dte) * 100.0
        return round(coc, 2)

    @staticmethod
    def compute_rollover_pace(near_oi: float, next_oi: float, far_oi: float = 0.0) -> float:
        """
        Computes rollover pace percentage into next and far expiries:
        Roll% = (next_oi + far_oi) / (near_oi + next_oi + far_oi) * 100%
        """
        total_oi = float(near_oi) + float(next_oi) + float(far_oi)
        if total_oi <= 0:
            return 0.0
        roll_pct = ((float(next_oi) + float(far_oi)) / total_oi) * 100.0
        return round(roll_pct, 2)

    @staticmethod
    def compute_pcr(pe_oi: float, ce_oi: float, pe_vol: float = 0.0, ce_vol: float = 0.0) -> Dict[str, float]:
        """
        Computes Open Interest and Volume Put-Call Ratios:
        PCR_OI = PE_OI / CE_OI
        PCR_VOL = PE_VOL / CE_VOL
        """
        safe_ce_oi = max(1.0, float(ce_oi))
        safe_ce_vol = max(1.0, float(ce_vol))
        pcr_oi = round(float(pe_oi) / safe_ce_oi, 2)
        pcr_vol = round(float(pe_vol) / safe_ce_vol, 2) if pe_vol > 0 else pcr_oi
        return {
            "pcr_oi": pcr_oi,
            "pcr_vol": pcr_vol
        }

    @staticmethod
    def compute_max_pain(strikes_oi: List[Dict[str, Any]]) -> float:
        """
        V-19: Computes Max Pain strike where option buyers' cumulative intrinsic payout
        (equivalently, option writers' cumulative expiry liability) is minimized:
        Pain(K) = sum(max(0, K - Strike_i) * CE_OI_i) + sum(max(0, Strike_i - K) * PE_OI_i)
        """
        if not strikes_oi:
            return 0.0

        all_strikes = sorted(list({float(s["strike"]) for s in strikes_oi if "strike" in s}))
        if not all_strikes:
            return 0.0

        min_pain = float("inf")
        best_strike = all_strikes[0]

        for k in all_strikes:
            total_loss = 0.0
            for row in strikes_oi:
                st = float(row.get("strike", 0.0))
                ce_oi = float(row.get("ce_oi", 0.0))
                pe_oi = float(row.get("pe_oi", 0.0))

                # If spot expires at k:
                # Call writers lose max(0, k - st) * ce_oi
                if k > st:
                    total_loss += (k - st) * ce_oi
                # Put writers lose max(0, st - k) * pe_oi
                if st > k:
                    total_loss += (st - k) * pe_oi

            if total_loss < min_pain:
                min_pain = total_loss
                best_strike = k

        return best_strike

    @staticmethod
    def compute_iv_skew(pe_iv_25d: float, ce_iv_25d: float) -> float:
        """Computes 25-Delta IV Skew: Delta_IV = PE_IV - CE_IV."""
        return round(float(pe_iv_25d) - float(ce_iv_25d), 2)

    @staticmethod
    def compute_net_gex(options_chain: List[Dict[str, Any]], spot_price: float, default_lot_size: Optional[int] = None) -> float:
        """
        V-11: Computes indicative Net Gamma Exposure (in Rs. Crores per 1% move, dealer long-CE/short-PE convention):
        GEX_net = sum( (Gamma_CE * OI_CE * lot_size - Gamma_PE * OI_PE * lot_size) * S^2 * 0.01 ) / 1e7.
        Excludes strikes lacking gamma (computes BSM gamma when strike & dte_days provided; never uses 0.0001).
        """
        if spot_price <= 0 or not options_chain:
            return 0.0
        if default_lot_size is None:
            from exchange_specs import current_lot_size
            default_lot_size = current_lot_size("NIFTY")

        spot_sq_factor = (float(spot_price) ** 2) * 0.01 / 1e7
        net_gamma_val = 0.0

        for leg in options_chain:
            gamma_raw = leg.get("gamma")
            if gamma_raw is None:
                strike = float(leg.get("strike_price") or leg.get("strike") or 0.0)
                dte_d = float(leg.get("dte_days") or 0.0)
                if strike > 0 and dte_d > 0:
                    try:
                        from options_greeks import OptionGreeksEngine
                        import math as _m
                        t_y = max(dte_d / 365.0, 0.25 / 365.0)
                        iv_v = float(leg.get("iv") or 0.15)
                        d1 = (_m.log(spot_price / strike) + (0.065 + 0.5 * iv_v * iv_v) * t_y) / (iv_v * _m.sqrt(t_y))
                        gamma_raw = OptionGreeksEngine.norm_pdf(d1) / (spot_price * iv_v * _m.sqrt(t_y))
                    except Exception:
                        gamma_raw = None
            if gamma_raw is None:
                continue
            gamma = float(gamma_raw)
            oi = float(leg.get("oi", 0.0))
            l_size = int(leg.get("lot_size") or default_lot_size)
            is_ce = leg.get("option_type", "CE").upper() == "CE"
            if is_ce:
                net_gamma_val += gamma * oi * l_size * spot_sq_factor
            else:
                net_gamma_val -= gamma * oi * l_size * spot_sq_factor

        return round(net_gamma_val, 2)

    @staticmethod
    def analyze_strike_oi_matrix(
        chain: List[Dict[str, Any]],
        spot_price: float,
        step: float = 50.0,
        num_strikes: int = 5
    ) -> Dict[str, Any]:
        """
        TODO-U1: Analyzes strike-wise Open Interest and OI changes across ATM ± num_strikes.
        Detects aggressive Call Unwinding (short squeeze) and Put Support building.
        """
        if spot_price <= 0 or not chain:
            return {
                "atm_strike": 0.0,
                "strike_matrix": [],
                "tot_ce_oi": 0.0,
                "tot_pe_oi": 0.0,
                "tot_ce_change_oi": 0.0,
                "tot_pe_change_oi": 0.0,
                "call_wall_strike": 0.0,
                "put_wall_strike": 0.0,
                "call_unwinding": False,
                "put_support_building": False,
                "score": 0.0,
                "regime": "NEUTRAL_STRIP_EQUILIBRIUM"
            }

        atm = round(float(spot_price) / step) * step
        min_k = atm - (num_strikes * step)
        max_k = atm + (num_strikes * step)

        strike_map = {}
        for row in chain:
            k = float(row.get("strike", 0.0))
            if k <= 0 or not (min_k <= k <= max_k):
                continue
            if k not in strike_map:
                strike_map[k] = {"strike": k, "ce_oi": 0.0, "pe_oi": 0.0, "ce_change_oi": 0.0, "pe_change_oi": 0.0}

            opt_type = str(row.get("option_type", "")).upper()
            oi_val = float(row.get("oi", 0.0))
            chg_val = float(row.get("change_oi", 0.0))

            if opt_type == "CE":
                strike_map[k]["ce_oi"] += float(row.get("ce_oi", oi_val))
                strike_map[k]["ce_change_oi"] += float(row.get("ce_change_oi", row.get("ce_chg", chg_val)))
            elif opt_type == "PE":
                strike_map[k]["pe_oi"] += float(row.get("pe_oi", oi_val))
                strike_map[k]["pe_change_oi"] += float(row.get("pe_change_oi", row.get("pe_chg", chg_val)))
            else:
                strike_map[k]["ce_oi"] += float(row.get("ce_oi", 0.0))
                strike_map[k]["pe_oi"] += float(row.get("pe_oi", 0.0))
                strike_map[k]["ce_change_oi"] += float(row.get("ce_change_oi", row.get("ce_chg", 0.0)))
                strike_map[k]["pe_change_oi"] += float(row.get("pe_change_oi", row.get("pe_chg", 0.0)))

        window_strikes = []
        tot_ce_oi = 0.0
        tot_pe_oi = 0.0
        tot_ce_change = 0.0
        tot_pe_change = 0.0
        max_ce_oi = -1.0
        max_pe_oi = -1.0
        call_wall = atm
        put_wall = atm

        for k in sorted(strike_map.keys()):
            data = strike_map[k]
            c_oi = data["ce_oi"]
            p_oi = data["pe_oi"]
            c_chg = data["ce_change_oi"]
            p_chg = data["pe_change_oi"]

            tot_ce_oi += c_oi
            tot_pe_oi += p_oi
            tot_ce_change += c_chg
            tot_pe_change += p_chg

            if c_oi > max_ce_oi:
                max_ce_oi = c_oi
                call_wall = k
            if p_oi > max_pe_oi:
                max_pe_oi = p_oi
                put_wall = k

            window_strikes.append({
                "strike": k,
                "ce_oi": c_oi,
                "pe_oi": p_oi,
                "ce_change_oi": c_chg,
                "pe_change_oi": p_chg,
                "net_change": p_chg - c_chg
            })

        # Detect Call Unwinding & Put Writing Support
        call_unwinding = tot_ce_change < 0 and (tot_pe_change > tot_ce_change)
        put_support_building = tot_pe_change > 0 and tot_pe_change >= tot_ce_change

        net_oi_change = tot_pe_change - tot_ce_change
        denom = max(1000.0, abs(tot_pe_change) + abs(tot_ce_change))
        flow_score = max(-100.0, min(100.0, round((net_oi_change / denom) * 100.0, 1)))

        if flow_score >= 25.0 or (call_unwinding and spot_price >= atm):
            regime = "BULLISH_PUT_WRITING_CALL_UNWINDING"
            flow_score = max(flow_score, 35.0)
        elif flow_score <= -25.0:
            regime = "BEARISH_CALL_WRITING_PUT_UNWINDING"
        else:
            regime = "NEUTRAL_STRIP_EQUILIBRIUM"

        return {
            "atm_strike": atm,
            "strike_matrix": window_strikes,
            "tot_ce_oi": tot_ce_oi,
            "tot_pe_oi": tot_pe_oi,
            "tot_ce_change_oi": tot_ce_change,
            "tot_pe_change_oi": tot_pe_change,
            "call_wall": call_wall,
            "call_wall_strike": call_wall,
            "put_wall": put_wall,
            "put_wall_strike": put_wall,
            "call_unwinding": call_unwinding,
            "put_support_building": put_support_building,
            "score": flow_score,
            "strike_flow_score": flow_score,
            "regime": regime
        }

    @staticmethod
    def classify_futures_buildup(
        curr_fut_price: float,
        prev_fut_price: float,
        curr_oi: float,
        prev_oi: float,
        basis: float = 0.0,
        prev_basis: float = 0.0
    ) -> Dict[str, Any]:
        """
        TODO-U2: Evaluates Futures 4-Quadrant Market Flow:
        - Price UP + OI UP   => LONG_BUILDUP (Bullish trend continuation)
        - Price UP + OI DOWN => SHORT_COVERING (Bull squeeze / short panic)
        - Price DOWN + OI UP => SHORT_BUILDUP (Bearish aggressive shorting)
        - Price DOWN + OI DOWN => LONG_UNWINDING (Bull liquidation / stop hits)
        """
        if prev_fut_price <= 0:
            return {
                "regime": "NEUTRAL_EQUILIBRIUM",
                "quadrant": "NEUTRAL_EQUILIBRIUM",
                "score": 0.0,
                "delta_price": 0.0,
                "delta_price_pct": 0.0,
                "delta_oi": 0.0,
                "delta_oi_pct": 0.0,
                "delta_basis": 0.0,
                "basis_momentum": 0.0
            }

        delta_price = round(curr_fut_price - prev_fut_price, 2)
        delta_price_pct = round((delta_price / prev_fut_price) * 100.0, 2)

        safe_prev_oi = max(1.0, float(prev_oi))
        delta_oi = round(float(curr_oi) - float(prev_oi), 0)
        delta_oi_pct = round((delta_oi / safe_prev_oi) * 100.0, 2)

        delta_basis = round(basis - prev_basis, 2)

        # 4-Quadrant mapping
        if delta_price_pct >= 0.05 and delta_oi_pct >= 0.10:
            regime = "LONG_BUILDUP"
            score = min(100.0, round(30.0 + (delta_price_pct * 25.0) + (delta_oi_pct * 8.0) + (max(0.0, delta_basis) * 0.5), 1))
        elif delta_price_pct >= 0.05 and delta_oi_pct <= -0.10:
            regime = "SHORT_COVERING"
            score = min(100.0, round(25.0 + (delta_price_pct * 20.0) + (abs(delta_oi_pct) * 8.0), 1))
        elif delta_price_pct <= -0.05 and delta_oi_pct >= 0.10:
            regime = "SHORT_BUILDUP"
            score = max(-100.0, round(-30.0 - (abs(delta_price_pct) * 25.0) - (delta_oi_pct * 8.0), 1))
        elif delta_price_pct <= -0.05 and delta_oi_pct <= -0.10:
            regime = "LONG_UNWINDING"
            score = max(-100.0, round(-25.0 - (abs(delta_price_pct) * 20.0) - (abs(delta_oi_pct) * 8.0), 1))
        else:
            regime = "CONSOLIDATION_NEUTRAL"
            score = round(max(-20.0, min(20.0, delta_price_pct * 15.0)), 1)

        return {
            "regime": regime,
            "quadrant": regime,
            "score": score,
            "delta_price": delta_price,
            "delta_price_pct": delta_price_pct,
            "delta_oi": delta_oi,
            "delta_oi_pct": delta_oi_pct,
            "delta_basis": delta_basis,
            "basis_momentum": delta_basis
        }

    @staticmethod
    def evaluate_heavyweights_confluence(heavyweights: List[Dict[str, Any]]) -> Dict[str, Any]:
        """
        TODO-U3: Evaluates weighted derivatives & price confluence across Top Heavyweights
        controlling >45% of Nifty (HDFCBANK, RELIANCE, ICICIBANK, INFY, TCS, LT, AXISBANK, etc.).
        """
        if not heavyweights:
            return {
                "score": 0.0,
                "regime": "HEAVYWEIGHT_NEUTRAL_CONFLUENCE",
                "weighted_sum": 0.0,
                "advancers": 0,
                "decliners": 0,
                "top_anchor": "None"
            }

        weights_map = {
            "HDFCBANK": 13.5,
            "RELIANCE": 10.2,
            "ICICIBANK": 8.1,
            "INFY": 5.6,
            "TCS": 4.2,
            "LT": 4.0,
            "AXISBANK": 3.5,
            "KOTAKBANK": 3.2,
            "SBIN": 3.0,
            "ITC": 2.8
        }

        weighted_score_sum = 0.0
        tot_weight = 0.0
        advancers = 0
        decliners = 0
        top_moving_ticker = "None"
        max_abs_move = -1.0

        for item in heavyweights:
            ticker = str(item.get("ticker", item.get("symbol", item.get("name", "")))).upper().strip()
            spot = float(item.get("current_spot", item.get("spot", 0.0)))
            entry_or_prev = float(item.get("prev_spot", item.get("callout_price", item.get("entry_price", spot))))
            if spot <= 0 or entry_or_prev <= 0:
                continue

            change_pct = ((spot - entry_or_prev) / entry_or_prev) * 100.0
            w = weights_map.get(ticker, float(item.get("weight_pct", 2.0)))
            tot_weight += w

            # Contribution [-100 to +100 scaled by weight]
            contrib = (change_pct / 1.0) * w * 1.5
            weighted_score_sum += contrib

            if change_pct > 0.05:
                advancers += 1
            elif change_pct < -0.05:
                decliners += 1

            if abs(change_pct) > max_abs_move:
                max_abs_move = abs(change_pct)
                top_moving_ticker = f"{ticker} ({change_pct:+.2f}%)"

        norm_score = max(-100.0, min(100.0, round((weighted_score_sum / max(1.0, tot_weight)) * 15.0, 1)))

        if norm_score >= 20.0:
            regime = "HEAVYWEIGHT_BULLISH_EXPANSION"
        elif norm_score <= -20.0:
            regime = "HEAVYWEIGHT_BEARISH_DRAG"
        else:
            regime = "HEAVYWEIGHT_BALANCED_CONFLUENCE"

        return {
            "score": norm_score,
            "confluence_score": norm_score,
            "regime": regime,
            "weighted_sum": round(weighted_score_sum, 2),
            "advancers": advancers,
            "decliners": decliners,
            "top_anchor": top_moving_ticker
        }

    @staticmethod
    def analyze_orderbook_depth(quote_data: Dict[str, Any]) -> Dict[str, Any]:
        """
        Calculates Microstructure Orderbook Depth Imbalance & Pressure from live Kite quotes:
        Imbalance Ratio = sum(buy_qty) / sum(sell_qty)
        Buy pressure >= 1.35 indicates aggressive institutional demand / bid support.
        Sell pressure <= 0.75 indicates heavy supply resistance / call wall pressing.
        """
        if not quote_data:
            return {
                "imbalance_ratio": 1.0,
                "buy_pressure_pct": 50.0,
                "regime": "BALANCED_DEPTH_LIQUIDITY",
                "depth_score": 0.0,
                "total_bids": 0,
                "total_asks": 0
            }

        depth = quote_data.get("depth", {})
        buys = depth.get("buy", [])
        sells = depth.get("sell", [])

        tot_buy_qty = sum(int(b.get("quantity", 0)) for b in buys) if buys else int(quote_data.get("buy_quantity", 0))
        tot_sell_qty = sum(int(s.get("quantity", 0)) for s in sells) if sells else int(quote_data.get("sell_quantity", 0))

        tot_volume = tot_buy_qty + tot_sell_qty
        if tot_volume <= 0:
            return {
                "imbalance_ratio": 1.0,
                "buy_pressure_pct": 50.0,
                "regime": "BALANCED_DEPTH_LIQUIDITY",
                "depth_score": 0.0,
                "total_bids": 0,
                "total_asks": 0
            }

        imbalance_ratio = round(tot_buy_qty / max(1.0, float(tot_sell_qty)), 2)
        buy_pct = round((tot_buy_qty / tot_volume) * 100.0, 1)

        if imbalance_ratio >= 1.35:
            regime = "AGGRESSIVE_BID_EXPANSION"
            depth_score = min(100.0, round((imbalance_ratio - 1.0) * 100.0, 1))
        elif imbalance_ratio <= 0.75:
            regime = "HEAVY_SUPPLY_WALL"
            depth_score = max(-100.0, round((imbalance_ratio - 1.0) * 100.0, 1))
        else:
            regime = "BALANCED_DEPTH_LIQUIDITY"
            depth_score = 0.0

        return {
            "imbalance_ratio": imbalance_ratio,
            "buy_pressure_pct": buy_pct,
            "regime": regime,
            "depth_score": depth_score,
            "total_bids": tot_buy_qty,
            "total_asks": tot_sell_qty
        }

    @staticmethod
    def compute_iv_rank_and_percentile(current_val: Optional[float], history_vals: List[float]) -> Dict[str, Any]:
        """ENH-16 WP-B: Computes 252-day IV Rank and IV Percentile from historical VIX or ATM IV series."""
        clean = [float(v) for v in (history_vals or []) if v is not None and float(v) > 0][-252:]
        if current_val is None or float(current_val) <= 0 or len(clean) < 2:
            return {"iv_rank": None, "iv_percentile": None, "sample_size": len(clean)}
        cur = float(current_val)
        lo, hi = min(clean), max(clean)
        iv_rank = round(max(0.0, min(100.0, ((cur - lo) / (hi - lo)) * 100.0)), 1) if hi > lo else 50.0
        iv_pct = round((sum(1 for v in clean if v <= cur) / len(clean)) * 100.0, 1)
        return {"iv_rank": iv_rank, "iv_percentile": iv_pct, "sample_size": len(clean)}

    @classmethod
    def compute_volatility_context(
        cls,
        india_vix: Optional[float],
        vix_history: Optional[List[float]] = None,
        iv_snapshots: Optional[List[Dict[str, Any]]] = None,
        realized_vol_row: Optional[Dict[str, Any]] = None,
        spot_price: Optional[float] = None,
        dte_days: float = 7.0,
    ) -> Dict[str, Any]:
        """ENH-16 WP-B: Synthesizes VIX rank/percentile, VRP (IV - RV), term-structure slope, skew, and expected move."""
        vix_stats = cls.compute_iv_rank_and_percentile(india_vix, vix_history or [])
        rv_row = realized_vol_row or {}
        rv_10 = rv_row.get("rv_10d")
        rv_20 = rv_row.get("garman_klass_20d") if rv_row.get("garman_klass_20d") is not None else rv_row.get("rv_20d")

        by_horizon: Dict[str, Dict[str, Any]] = {}
        for snap in (iv_snapshots or []):
            htag = str(snap.get("horizon_tag") or "").upper()
            if htag and htag not in by_horizon:
                by_horizon[htag] = snap

        w0_iv = (by_horizon.get("W0") or {}).get("atm_iv")
        m1_iv = (by_horizon.get("M1") or {}).get("atm_iv")
        m2_iv = (by_horizon.get("M2") or {}).get("atm_iv")
        ref_iv = float(w0_iv) if w0_iv is not None and float(w0_iv) > 0 else (float(india_vix) if india_vix and float(india_vix) > 0 else None)

        vrp_10d = round(ref_iv - float(rv_10), 2) if (ref_iv is not None and rv_10 is not None) else None
        vrp_20d = round(ref_iv - float(rv_20), 2) if (ref_iv is not None and rv_20 is not None) else None
        if vrp_20d is None:
            vrp_regime = "NO_DATA"
        elif vrp_20d >= 1.0:
            vrp_regime = "HARVEST_PAID"
        elif vrp_20d < 0.0:
            vrp_regime = "NEGATIVE_VRP_CAUTION"
        else:
            vrp_regime = "NEUTRAL_VRP"

        far_iv = m1_iv if m1_iv is not None else m2_iv
        term_slope = round(float(far_iv) - float(w0_iv), 2) if (w0_iv is not None and far_iv is not None) else None
        if term_slope is None:
            term_structure = "NO_DATA"
        elif term_slope < -0.5:
            term_structure = "BACKWARDATION_INVERSION"
        else:
            term_structure = "CONTANGO"

        w0_snap = by_horizon.get("W0") or {}
        p25, c25 = w0_snap.get("put_25d_iv"), w0_snap.get("call_25d_iv")
        skew_25d = round(float(p25) - float(c25), 2) if (p25 is not None and c25 is not None) else None

        expected_move_pts = None
        if spot_price and float(spot_price) > 0 and ref_iv is not None:
            expected_move_pts = round(float(spot_price) * (ref_iv / 100.0) * math.sqrt(max(0.5, dte_days) / 365.0), 2)

        return {
            "india_vix": round(float(india_vix), 2) if india_vix is not None else None,
            "vix_iv_rank": vix_stats["iv_rank"],
            "vix_iv_percentile": vix_stats["iv_percentile"],
            "vix_history_n": vix_stats["sample_size"],
            "ref_iv_pct": round(ref_iv, 2) if ref_iv is not None else None,
            "rv_10d_pct": rv_10,
            "rv_20d_pct": rv_20,
            "vrp_10d": vrp_10d,
            "vrp_20d": vrp_20d,
            "vrp_regime": vrp_regime,
            "term_slope_pts": term_slope,
            "term_structure": term_structure,
            "skew_25d_pts": skew_25d,
            "expected_move_pts": expected_move_pts,
            "horizon_atm_iv": {k: v.get("atm_iv") for k, v in by_horizon.items()},
        }

    @classmethod
    def evaluate_macro_regime(
        cls,
        india_vix: float,
        vix_percentile: float = 50.0,
        ad_ratio: float = 1.0,
        breadth_reading: str = "mixed",
        vix_history: Optional[List[float]] = None,
    ) -> Dict[str, Any]:
        """
        Synthesizes Macro Volatility & Market Breadth (NSE Bhavcopy / Market Mood):
        - WP-B: Uses 252-day VIX percentile regimes when >=20 historical points exist (replacing fixed 16.5 threshold).
        - Falls back to VIX level only when historical sample < 20.
        """
        regime_basis = "STATIC_FALLBACK"
        if vix_history and len([v for v in vix_history if v and float(v) > 0]) >= 20:
            stats = cls.compute_iv_rank_and_percentile(india_vix, vix_history)
            if stats["iv_percentile"] is not None:
                vix_percentile = float(stats["iv_percentile"])
                regime_basis = "VIX_PERCENTILE_252D"

        if regime_basis == "VIX_PERCENTILE_252D":
            is_vega_expansion = vix_percentile >= 70.0
            if vix_percentile >= 85.0:
                strangle_mult = 1.35
                vix_regime = "EXTREME_VOLATILITY_EXPANSION"
            elif vix_percentile >= 70.0:
                strangle_mult = 1.20
                vix_regime = "ELEVATED_VEGA_EXPANSION"
            elif vix_percentile <= 25.0:
                strangle_mult = 0.85
                vix_regime = "LOW_VOLATILITY_COMPRESSION"
            else:
                strangle_mult = 1.00
                vix_regime = "NORMAL_VOLATILITY_EQUILIBRIUM"
        else:
            is_vega_expansion = (vix_percentile >= 70.0 or india_vix >= 16.5)
            if india_vix >= 18.0 or vix_percentile >= 80.0:
                strangle_mult = 1.35
                vix_regime = "EXTREME_VOLATILITY_EXPANSION"
            elif is_vega_expansion:
                strangle_mult = 1.20
                vix_regime = "ELEVATED_VEGA_EXPANSION"
            elif india_vix <= 12.5:
                strangle_mult = 0.85
                vix_regime = "LOW_VOLATILITY_COMPRESSION"
            else:
                strangle_mult = 1.00
                vix_regime = "NORMAL_VOLATILITY_EQUILIBRIUM"

        is_breadth_divergence = (ad_ratio < 0.70 or "decline" in breadth_reading.lower())

        if ad_ratio >= 1.50:
            breadth_state = "BROAD_BASED_ACCUMULATION"
        elif is_breadth_divergence:
            breadth_state = "HEAVYWEIGHT_DIVERGENCE_CONCENTRATION"
        else:
            breadth_state = "BALANCED_BREADTH"

        return {
            "india_vix": round(india_vix, 2),
            "vix_percentile": round(vix_percentile, 1),
            "vix_regime": vix_regime,
            "regime_basis": regime_basis,
            "is_vega_expansion": is_vega_expansion,
            "strangle_width_multiplier": strangle_mult,
            "ad_ratio": round(ad_ratio, 2),
            "breadth_reading": breadth_reading,
            "breadth_state": breadth_state,
            "is_breadth_divergence": is_breadth_divergence
        }

    @classmethod
    def evaluate_derivatives_health(
        cls,
        spot: float,
        fut: float,
        dte_days: float,
        pcr_oi: float,
        iv_skew: float,
        net_gex: float
    ) -> Dict[str, Any]:
        """Synthesizes derivatives metrics into an institutional bias badge and score."""
        basis = cls.compute_basis(fut, spot)
        coc = cls.compute_cost_of_carry(fut, spot, dte_days)

        # Score components [-100 to +100]
        # Basis/CoC: +7.5% CoC is +50, -5.0% is -50
        coc_score = max(-50.0, min(50.0, coc * 5.0))
        # PCR: 1.0 is neutral, 1.4 is +30, 0.7 is -30
        pcr_score = max(-30.0, min(30.0, (pcr_oi - 1.0) * 100.0))
        # Skew: Low skew is bullish (+20), high put skew is bearish (-20)
        skew_score = max(-20.0, min(20.0, -iv_skew * 10.0))

        composite_deriv_score = round(coc_score + pcr_score + skew_score, 1)

        if composite_deriv_score >= 35.0:
            badge = "BULLISH_CARRY_EXPANSION"
        elif composite_deriv_score <= -35.0:
            badge = "BEARISH_DISCOUNT_UNWINDING"
        else:
            badge = "BALANCED_ARBITRAGE_EQUILIBRIUM"

        gex_regime = "LONG_GAMMA_DAMPENING" if net_gex >= 0 else "SHORT_GAMMA_CASCADE_RISK"

        return {
            "basis": basis,
            "coc_pct": coc,
            "pcr_oi": pcr_oi,
            "iv_skew": iv_skew,
            "net_gex": net_gex,
            "gex_regime": gex_regime,
            "score": composite_deriv_score,
            "bias_badge": badge
        }

    @staticmethod
    def render_markdown_derivatives_summary(snapshot: Dict[str, Any]) -> str:
        """Renders formatted markdown table for Derivatives & Rollover Surface."""
        nifty_basis = snapshot.get("nifty_basis", 0.0)
        nifty_coc = snapshot.get("nifty_coc", 0.0)
        bn_basis = snapshot.get("banknifty_basis", 0.0)
        bn_coc = snapshot.get("banknifty_coc", 0.0)
        pcr = snapshot.get("pcr_oi", 1.0)
        gex = snapshot.get("net_gex", 0.0)
        skew = snapshot.get("iv_skew_25d", 0.0)
        roll = snapshot.get("roll_pace_pct", 0.0)
        pain = snapshot.get("max_pain_strike", 0.0)

        n_basis_str = f"+{nifty_basis:.2f} pts" if nifty_basis >= 0 else f"{nifty_basis:.2f} pts"
        n_coc_str = f"+{nifty_coc:.2f}%" if nifty_coc >= 0 else f"{nifty_coc:.2f}%"
        bn_basis_str = f"+{bn_basis:.2f} pts" if bn_basis >= 0 else f"{bn_basis:.2f} pts"
        bn_coc_str = f"+{bn_coc:.2f}%" if bn_coc >= 0 else f"{bn_coc:.2f}%"

        bn_pcr_s = f"{float(snapshot['bn_pcr_oi']):.2f}" if snapshot.get("bn_pcr_oi") else "—"
        bn_mp_s = f"{float(snapshot['bn_max_pain']):,.0f}" if snapshot.get("bn_max_pain") else "—"
        bn_gex_s = f"{float(snapshot['bn_net_gex_cr']):+.2f}" if snapshot.get("bn_net_gex_cr") is not None else "—"
        md = [
            "| Underlying / Metric | Live Spot (₹) | Futures (₹) | Basis (Pts) | Cost of Carry (CoC %) | PCR (OI) | Net GEX (₹ Cr) | Max Pain Strike |",
            "| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
            f"| **NIFTY 50** | ₹{snapshot.get('nifty_spot', 0.0):,.2f} | ₹{snapshot.get('nifty_fut', 0.0):,.2f} | **{n_basis_str}** | **{n_coc_str}** | {pcr:.2f} | {gex:+.2f} | {pain:,.0f} |",
            f"| **BANK NIFTY** | ₹{snapshot.get('banknifty_spot', 0.0):,.2f} | ₹{snapshot.get('banknifty_fut', 0.0):,.2f} | **{bn_basis_str}** | **{bn_coc_str}** | {bn_pcr_s} | {bn_gex_s} | {bn_mp_s} |",
            "",
            f"**Derivatives Regime Intelligence**: 25Δ IV Skew: `{skew:+.2f}%` | 2–3 Month Expiry Rollover Pace: `{roll:.1f}%`"
        ]
        most_active = snapshot.get("most_active_fno")
        if isinstance(most_active, dict) and any(most_active.get(k) for k in ("top_calls", "top_puts", "top_futures")):
            md.append("")
            md.append("**Most Active Contracts (Tracked F&O Universe — by Live OI / Volume):**")
            md.append("| Category | Top Contract / Ticker | Strike / Expiry | Live OI | Volume / ΔOI | LTP / Basis |")
            md.append("| :--- | :--- | :---: | :---: | :---: | :---: |")
            for c_row in most_active.get("top_calls", [])[:3]:
                md.append(f"| **Index Call** | {c_row['label']} | {c_row['strike']:,.0f} CE | {c_row['oi']:,.0f} | Vol {c_row['volume']:,.0f} | ₹{c_row['ltp']:,.2f} |")
            for p_row in most_active.get("top_puts", [])[:3]:
                md.append(f"| **Index Put** | {p_row['label']} | {p_row['strike']:,.0f} PE | {p_row['oi']:,.0f} | Vol {p_row['volume']:,.0f} | ₹{p_row['ltp']:,.2f} |")
            for f_row in most_active.get("top_futures", [])[:3]:
                md.append(f"| **Stock Future** | **{f_row['ticker']}** | {f_row['expiry']} | {f_row['oi']:,.0f} | ΔOI {f_row['oi_delta']:+,.0f} | Basis {f_row['basis']:+.2f} |")
        return "\n".join(md)

    @staticmethod
    def build_most_active_tracked_fno(
        nifty_chain: Optional[List[Dict[str, Any]]] = None,
        bn_strike_map: Optional[Dict[Any, Any]] = None,
        stock_derivatives: Optional[Dict[str, Dict[str, Any]]] = None,
        top_n: int = 3,
    ) -> Dict[str, List[Dict[str, Any]]]:
        """Ranks most active Calls, Puts (by OI/Volume), and Stock Futures (by OI) in our tracked F&O universe."""
        calls: List[Dict[str, Any]] = []
        puts: List[Dict[str, Any]] = []
        for r in (nifty_chain or []):
            ot = str(r.get("option_type", "")).upper()
            item = {
                "label": "NIFTY",
                "strike": float(r.get("strike") or 0.0),
                "oi": float(r.get("oi") or 0.0),
                "volume": float(r.get("volume") or 0.0),
                "ltp": float(r.get("ltp") or 0.0),
            }
            if ot == "CE" and item["oi"] > 0:
                calls.append(item)
            elif ot == "PE" and item["oi"] > 0:
                puts.append(item)
        if isinstance(bn_strike_map, dict):
            for k, legs in bn_strike_map.items():
                for ot, lst in (("CE", calls), ("PE", puts)):
                    info = (legs or {}).get(ot) or {}
                    oi_v = float(info.get("oi") or 0.0)
                    if oi_v > 0:
                        lst.append({
                            "label": "BANKNIFTY",
                            "strike": float(k),
                            "oi": oi_v,
                            "volume": float(info.get("volume") or 0.0),
                            "ltp": float(info.get("ltp") or info.get("last_price") or 0.0),
                        })
        futures: List[Dict[str, Any]] = []
        for tkr, sd in (stock_derivatives or {}).items():
            if not isinstance(sd, dict):
                continue
            oi_v = float(sd.get("fut_oi") or 0.0)
            if oi_v > 0:
                futures.append({
                    "ticker": tkr,
                    "expiry": str(sd.get("expiry") or "—")[:10],
                    "oi": oi_v,
                    "oi_delta": float(sd.get("fut_oi_delta") or 0.0),
                    "basis": float(sd.get("basis") or 0.0),
                })
        calls.sort(key=lambda x: (x["oi"], x["volume"]), reverse=True)
        puts.sort(key=lambda x: (x["oi"], x["volume"]), reverse=True)
        futures.sort(key=lambda x: (x["oi"], abs(x["oi_delta"])), reverse=True)
        return {
            "top_calls": calls[:top_n],
            "top_puts": puts[:top_n],
            "top_futures": futures[:top_n],
        }


# Singleton instance
derivatives_engine = DerivativesEngine()
