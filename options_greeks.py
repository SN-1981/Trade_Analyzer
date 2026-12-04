#!/usr/bin/env python3
"""
========================================================================================
QUANTITATIVE OPTION GREEKS & VOLATILITY REGIME ENGINE (VERSION 19)
========================================================================================
Implements institutional Black-Scholes-Merton (BSM) Greek calculations for European
index options (Nifty 50 and Bank Nifty):
1. Delta (Δ):
   - First-order directional price sensitivity (points per 1 pt underlying move).
   - Position Delta (₹/point) tracks exact index share equivalent exposure.
2. Gamma (Γ):
   - Second-order directional acceleration risk (dDelta / dSpot).
   - Detects the explosive gamma zone near At-The-Money (ATM) where short option losses
     accelerate faster than theta can harvest.
3. Theta (Θ):
   - Deterministic time-decay velocity.
   - Computes expected daily decay (₹/day) and 15-minute operational interval decay (₹/slice).
   - Acts as the baseline income benchmark for the short strangle desk.
4. Vega (ν):
   - Volatility sensitivity (₹ P&L impact per 1.0% shift in Implied Volatility).
   - Audits unhedged short volatility risk against India VIX expansion.
5. Implied Volatility (IV) Inversion:
   - Numerical Newton-Raphson solver to extract market-implied volatility from live premiums.
========================================================================================
"""

import math
import os
from exchange_specs import current_lot_size
from datetime import datetime, date
from typing import Dict, Any, List, Optional, Tuple

DEFAULT_RISK_FREE_RATE = float(os.getenv("SUTRANA_RISK_FREE_RATE", "0.065"))
DEFAULT_DIVIDEND_YIELD = float(os.getenv("SUTRANA_DIVIDEND_YIELD", "0.012"))


class OptionGreeksEngine:
    """
    Computes Black-Scholes Greeks, Implied Volatility, and Portfolio Sensitivity Aggregations
    for index option strangles.
    """

    @staticmethod
    def norm_cdf(x: float) -> float:
        """Standard Normal Cumulative Distribution Function N(x)."""
        return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))

    @staticmethod
    def norm_pdf(x: float) -> float:
        """Standard Normal Probability Density Function N'(x)."""
        return math.exp(-0.5 * x * x) / math.sqrt(2.0 * math.pi)

    @classmethod
    def black_scholes_price(
        cls,
        spot: float,
        strike: float,
        t_years: float,
        r: float,
        sigma: float,
        opt_type: str
    ) -> float:
        """Calculates theoretical Black-Scholes European option price."""
        if t_years <= 0.0 or sigma <= 0.0 or spot <= 0.0 or strike <= 0.0:
            if opt_type.upper() == "CE":
                return max(0.0, spot - strike)
            else:
                return max(0.0, strike - spot)

        d1 = (math.log(spot / strike) + (r + 0.5 * sigma * sigma) * t_years) / (sigma * math.sqrt(t_years))
        d2 = d1 - sigma * math.sqrt(t_years)

        df = math.exp(-r * t_years)
        if opt_type.upper() == "CE":
            return (spot * cls.norm_cdf(d1)) - (strike * df * cls.norm_cdf(d2))
        else:
            return (strike * df * cls.norm_cdf(-d2)) - (spot * cls.norm_cdf(-d1))

    @classmethod
    def black76_price(
        cls,
        forward: float,
        strike: float,
        t_years: float,
        r: float,
        sigma: float,
        opt_type: str
    ) -> float:
        """V-07: Black-76 option price off futures forward F with discount rate r."""
        if t_years <= 0.0001 or sigma <= 0.001 or forward <= 0.0 or strike <= 0.0:
            intrinsic = max(0.0, forward - strike) if opt_type.upper() == "CE" else max(0.0, strike - forward)
            return math.exp(-r * max(0.0, t_years)) * intrinsic
        sqrt_t = math.sqrt(t_years)
        d1 = (math.log(forward / strike) + 0.5 * sigma * sigma * t_years) / (sigma * sqrt_t)
        d2 = d1 - sigma * sqrt_t
        df = math.exp(-r * t_years)
        if opt_type.upper() == "CE":
            return df * (forward * cls.norm_cdf(d1) - strike * cls.norm_cdf(d2))
        return df * (strike * cls.norm_cdf(-d2) - forward * cls.norm_cdf(-d1))

    @classmethod
    def black_scholes_delta(cls, spot: float, strike: float, t_years: float, r: float, sigma: float, opt_type: str) -> float:
        """Computes Black-Scholes option delta in [-1, 1]."""
        if t_years <= 0.0001 or sigma <= 0.001 or spot <= 0.0 or strike <= 0.0:
            if opt_type.upper() == "CE":
                return 1.0 if spot > strike else 0.0
            return -1.0 if strike > spot else 0.0
        d1 = (math.log(spot / strike) + (r + 0.5 * sigma * sigma) * t_years) / (sigma * math.sqrt(t_years))
        return cls.norm_cdf(d1) if opt_type.upper() == "CE" else cls.norm_cdf(d1) - 1.0

    @classmethod
    def calculate_implied_volatility_with_source(
        cls,
        spot: float,
        strike: float,
        t_years: float,
        r: float,
        market_price: float,
        opt_type: str,
        default_vix: Optional[float] = None
    ) -> Tuple[float, str]:
        """
        V-06: Bracketed Implied Volatility solver (Newton-Raphson + bisection fallback on [0.01, 3.0]).
        Returns (sigma, iv_source) where iv_source is 'SOLVED', 'FALLBACK_VIX', or 'NO_DATA'.
        """
        has_vix = default_vix is not None and float(default_vix) > 0
        default_sigma = max(0.08, min(0.60, float(default_vix) / 100.0)) if has_vix else 0.15
        if market_price <= 0.5 or t_years <= 0.001 or spot <= 0.0 or strike <= 0.0:
            return (round(default_sigma, 4), "FALLBACK_VIX") if has_vix else (0.0, "NO_DATA")

        # 1. Fast Newton-Raphson pass (skip undiscounted intrinsic check; European Puts can trade < K - S)
        sigma = default_sigma
        for _ in range(25):
            price = cls.black_scholes_price(spot, strike, t_years, r, sigma, opt_type)
            diff = price - market_price
            if abs(diff) < 1e-9:
                return round(sigma, 4), "SOLVED"
            d1 = (math.log(spot / strike) + (r + 0.5 * sigma * sigma) * t_years) / (sigma * math.sqrt(t_years))
            vega = spot * math.sqrt(t_years) * cls.norm_pdf(d1)
            if vega < 1e-4:
                break
            sigma -= diff / vega
            if sigma <= 0.01 or sigma > 3.0:
                break

        # 2. Bracketed bisection fallback on [0.01, 3.0] (also enforces exact BS lower/upper arbitrage bounds)
        lo, hi = 0.01, 3.0
        p_lo = cls.black_scholes_price(spot, strike, t_years, r, lo, opt_type)
        p_hi = cls.black_scholes_price(spot, strike, t_years, r, hi, opt_type)
        if p_lo <= market_price <= p_hi:
            for _ in range(70):
                mid = 0.5 * (lo + hi)
                p_mid = cls.black_scholes_price(spot, strike, t_years, r, mid, opt_type)
                if abs(p_mid - market_price) < 1e-10 or (hi - lo) < 1e-6:
                    return round(mid, 4), "SOLVED"
                if p_mid < market_price:
                    lo = mid
                else:
                    hi = mid
            return round(0.5 * (lo + hi), 4), "SOLVED"

        return (round(default_sigma, 4), "FALLBACK_VIX") if has_vix else (0.0, "NO_DATA")

    @classmethod
    def calculate_implied_volatility(
        cls,
        spot: float,
        strike: float,
        t_years: float,
        r: float,
        market_price: float,
        opt_type: str,
        default_vix: Optional[float] = None
    ) -> float:
        """Backward-compatible wrapper returning solved sigma."""
        sigma, _ = cls.calculate_implied_volatility_with_source(
            spot, strike, t_years, r, market_price, opt_type, default_vix=default_vix
        )
        return sigma

    @classmethod
    def calculate_leg_greeks(
        cls,
        spot: float,
        strike: float,
        dte_days: float,
        opt_type: str,
        current_prem: float,
        lot_qty: int,
        r: float = DEFAULT_RISK_FREE_RATE,
        default_vix: Optional[float] = None,
        is_short: bool = True,
        forward_price: Optional[float] = None,
        q: float = DEFAULT_DIVIDEND_YIELD,
        use_black76: bool = True,
    ) -> Dict[str, Any]:
        """
        Calculates individual contract Greeks and position sensitivity for an option leg (V-07: Black-76 on forward).
        For short options (our desk stance), theta is positive income and gamma is negative risk.
        """
        # Ensure time to expiry is strictly positive (at least 0.25 trading day)
        t_years = max(float(dte_days) / 365.0, 0.25 / 365.0)
        opt_type = opt_type.upper()
        fwd = float(forward_price) if (forward_price and float(forward_price) > 0) else (spot * math.exp((r - q) * t_years))

        # 1. Compute Implied Volatility with source tracking (V-06 / V-32)
        iv, iv_source = cls.calculate_implied_volatility_with_source(
            spot, strike, t_years, r, current_prem, opt_type, default_vix=default_vix
        )
        if iv <= 0.0 or iv_source == "NO_DATA":
            return {
                "spot_ref": spot,
                "forward_ref": round(fwd, 2),
                "pricing_model": "BLACK_76" if use_black76 else "SPOT_BSM",
                "strike": strike,
                "dte_days": round(dte_days, 1),
                "opt_type": opt_type,
                "iv_pct": None,
                "iv_source": "NO_DATA",
                "contract_delta": 0.0,
                "contract_gamma": 0.0,
                "contract_theta_daily": 0.0,
                "contract_theta_15m": 0.0,
                "contract_vega_1pct": 0.0,
                "position_delta": 0.0,
                "position_gamma": 0.0,
                "position_theta_daily": 0.0,
                "position_theta_15m": 0.0,
                "position_vega": 0.0,
                "sigma_distance": None,
                "prob_itm_expiry": None,
                "prob_touch": None,
                "expected_move_pts": None,
                "gamma_risk": "NO_DATA",
                "risk_badge": "⚪ NO_DATA",
                "description": "Missing live quote and VIX; Greeks unavailable.",
            }

        # 2. Compute d1, d2 (Black-76 off forward when enabled)
        sqrt_t = math.sqrt(t_years)
        df = math.exp(-r * t_years)
        if use_black76:
            d1 = (math.log(fwd / strike) + 0.5 * iv * iv * t_years) / (iv * sqrt_t)
            d2 = d1 - iv * sqrt_t
            pdf_d1 = cls.norm_pdf(d1)
            cdf_d1 = cls.norm_cdf(d1)
            cdf_d2 = cls.norm_cdf(d2)
            if opt_type == "CE":
                contract_delta = df * cdf_d1
                b76_p = df * (fwd * cdf_d1 - strike * cdf_d2)
            else:
                contract_delta = df * (cdf_d1 - 1.0)
                b76_p = df * (strike * cls.norm_cdf(-d2) - fwd * cls.norm_cdf(-d1))
            annual_theta = (-(fwd * df * iv * pdf_d1) / (2.0 * sqrt_t)) + (r * b76_p)
            contract_gamma = (df * pdf_d1) / (fwd * iv * sqrt_t)
            contract_vega_1pct = (fwd * df * sqrt_t * pdf_d1) / 100.0
        else:
            d1 = (math.log(spot / strike) + (r + 0.5 * iv * iv) * t_years) / (iv * sqrt_t)
            d2 = d1 - iv * sqrt_t
            pdf_d1 = cls.norm_pdf(d1)
            cdf_d1 = cls.norm_cdf(d1)
            cdf_d2 = cls.norm_cdf(d2)
            if opt_type == "CE":
                contract_delta = cdf_d1
                annual_theta = (-(spot * iv * pdf_d1) / (2.0 * sqrt_t)) - (r * strike * df * cdf_d2)
            else:
                contract_delta = cdf_d1 - 1.0
                annual_theta = (-(spot * iv * pdf_d1) / (2.0 * sqrt_t)) + (r * strike * df * cls.norm_cdf(-d2))
            contract_gamma = pdf_d1 / (spot * iv * sqrt_t)
            contract_vega_1pct = (spot * sqrt_t * pdf_d1) / 100.0

        contract_theta_daily = annual_theta / 365.0
        contract_theta_15m = contract_theta_daily / 25.0
        prob_itm_expiry = cdf_d2 if opt_type == "CE" else cls.norm_cdf(-d2)
        prob_touch = min(1.0, 2.0 * prob_itm_expiry)
        sigma_distance = abs(math.log(strike / fwd)) / (iv * sqrt_t) if (fwd > 0 and strike > 0 and iv > 0 and sqrt_t > 0) else 0.0
        expected_move_pts = spot * iv * sqrt_t

        # 4. Position Greeks (Scaled by Lot Quantity & Short / Long Stance)
        # Note: A short seller receives theta as positive cash inflow (+), but holds short delta and negative gamma!
        direction_sign = -1.0 if is_short else 1.0

        pos_delta = round(direction_sign * contract_delta * lot_qty, 2)
        pos_gamma = round(direction_sign * contract_gamma * lot_qty, 5)
        # Time decay is positive income for short options sellers:
        pos_theta_daily = round((-contract_theta_daily) * lot_qty * (1.0 if is_short else -1.0), 2)
        pos_theta_15m = round((-contract_theta_15m) * lot_qty * (1.0 if is_short else -1.0), 2)
        pos_vega = round(direction_sign * contract_vega_1pct * lot_qty, 2)

        # 5. Gamma Acceleration Risk Classification
        abs_delta = abs(contract_delta)
        if abs_delta >= 0.45 or contract_gamma >= 0.0025:
            gamma_risk = "EXTREME_GAMMA"
            risk_badge = "🔴 EXTREME (ATM Breach Zone)"
            desc = "Option near ATM; gamma will rapidly inflate delta on spot moves, accelerating losses."
        elif abs_delta >= 0.35 or contract_gamma >= 0.0015:
            gamma_risk = "ELEVATED_GAMMA"
            risk_badge = "⚠️ ELEVATED (Cushion Narrowing)"
            desc = "Moderate gamma acceleration; monitor strike proximity closely."
        elif abs_delta <= 0.20:
            gamma_risk = "SAFE_THETA_ZONE"
            risk_badge = "🟢 SAFE (Deep Extrinsic OTM)"
            desc = "Low gamma curvature; steady theta decay harvest with minimal delta drift."
        else:
            gamma_risk = "MODERATE_GAMMA"
            risk_badge = "🟡 MODERATE (Normal OTM Corridor)"
            desc = "Standard OTM wing; gamma curvature within manageable hedging tolerance."

        return {
            "spot_ref": spot,
            "forward_ref": round(fwd, 2),
            "pricing_model": "BLACK_76" if use_black76 else "SPOT_BSM",
            "strike": strike,
            "dte_days": round(dte_days, 1),
            "opt_type": opt_type,
            "iv_pct": round(iv * 100.0, 2),
            "iv_source": iv_source,
            "contract_delta": round(contract_delta, 3),
            "contract_gamma": round(contract_gamma, 6),
            "contract_theta_daily": round(contract_theta_daily, 2),
            "contract_vega_1pct": round(contract_vega_1pct, 2),
            "pos_delta": pos_delta,
            "pos_gamma": pos_gamma,
            "pos_theta_daily": pos_theta_daily,
            "pos_theta_15m": pos_theta_15m,
            "pos_vega": pos_vega,
            "sigma_distance": round(sigma_distance, 2),
            "prob_itm_expiry": round(prob_itm_expiry, 4),
            "prob_touch": round(prob_touch, 4),
            "expected_move_pts": round(expected_move_pts, 2),
            "gamma_risk": gamma_risk,
            "risk_badge": risk_badge,
            "desc": desc
        }

    @classmethod
    def evaluate_portfolio_greeks(
        cls,
        options_legs: List[Dict[str, Any]],
        nifty_spot: float,
        banknifty_spot: float,
        default_vix: Optional[float] = None,
        now_dt: Optional[datetime] = None,
        nifty_fut: Optional[float] = None,
        banknifty_fut: Optional[float] = None,
    ) -> Dict[str, Any]:
        """
        Aggregates individual leg Greeks across the entire active options book (V-08/V-09/V-10:
        per-underlying deltas, Rs.-notional delta, IST DTE clock, and lots * lot_size quantity).
        """
        from datetime import timezone, timedelta
        _ist = timezone(timedelta(hours=5, minutes=30))
        if now_dt is None:
            now = datetime.now(_ist)
        elif now_dt.tzinfo is not None:
            now = now_dt.astimezone(_ist)
        else:
            now = now_dt
        evaluated_legs = []

        total_pos_delta = 0.0
        nifty_pos_delta = 0.0
        banknifty_pos_delta = 0.0
        notional_delta_inr = 0.0
        total_pos_gamma = 0.0
        total_theta_daily = 0.0
        total_theta_15m = 0.0
        total_pos_vega = 0.0

        for leg in options_legs:
            name = leg.get("name", "Option Leg")
            underlying = str(leg.get("underlying", "NIFTY")).upper()
            is_bn = "BANK" in underlying or "Bank" in name
            spot = banknifty_spot if is_bn else nifty_spot

            strike = float(leg.get("strike_price", 0.0))
            if strike <= 0.0:
                parts = name.replace(",", "").split()
                for p in parts:
                    if p.isdigit() and len(p) >= 4:
                        strike = float(p)
                        break
            if strike <= 0.0:
                strike = spot

            opt_type = str(leg.get("option_type", "CE" if "CE" in name else "PE")).upper()
            _lots = int(leg.get("lots") or 1)
            _lsize = int(leg.get("lot_size") or current_lot_size("BANKNIFTY" if is_bn else "NIFTY"))
            if leg.get("lots") is not None and leg.get("lot_size") is not None:
                lot_qty = _lots * _lsize
            elif leg.get("lot_qty") is not None:
                lot_qty = int(leg["lot_qty"]) * (_lots if _lots > 1 and int(leg["lot_qty"]) == _lsize else 1)
            else:
                lot_qty = _lots * _lsize
            curr_p = float(leg.get("curr_prem", leg.get("current_premium", 50.0)))

            # Calculate DTE from expiry_date
            exp_str = leg.get("expiry_date", "")
            dte_days = 7.0
            if exp_str:
                try:
                    exp_date = datetime.strptime(exp_str, "%Y-%m-%d").date()
                    diff = (exp_date - now.date()).days
                    dte_days = max(0.5, float(diff))
                except Exception:
                    dte_days = 7.0

            leg_greeks = cls.calculate_leg_greeks(
                spot=spot,
                strike=strike,
                dte_days=dte_days,
                opt_type=opt_type,
                current_prem=curr_p,
                lot_qty=lot_qty,
                default_vix=default_vix,
                is_short=True,
                forward_price=(banknifty_fut if is_bn else nifty_fut),
            )
            leg_greeks["name"] = name
            leg_greeks["underlying"] = underlying
            leg_greeks["lot_qty"] = lot_qty
            _ent_p = float(leg.get("entry_prem") or curr_p or 0.0)
            _margin_inr = float(leg.get("margin_inr") or 0.0)
            leg_greeks["breakeven_distance_pts"] = round(abs(strike - spot) + _ent_p, 2)
            leg_greeks["premium_per_margin_pct"] = round((_ent_p * lot_qty / _margin_inr) * 100.0, 2) if _margin_inr > 0 else None
            evaluated_legs.append(leg_greeks)

            total_pos_delta += leg_greeks["pos_delta"]
            if is_bn:
                banknifty_pos_delta += leg_greeks["pos_delta"]
            else:
                nifty_pos_delta += leg_greeks["pos_delta"]
            notional_delta_inr += leg_greeks["pos_delta"] * spot
            total_pos_gamma += leg_greeks["pos_gamma"]
            total_theta_daily += leg_greeks["pos_theta_daily"]
            total_theta_15m += leg_greeks["pos_theta_15m"]
            total_pos_vega += leg_greeks["pos_vega"]

        # Delta Neutrality Classification
        if abs(total_pos_delta) <= 15.0:
            delta_status = "DELTA_NEUTRAL"
            delta_badge = "⚖️ DELTA NEUTRAL (Balanced)"
        elif total_pos_delta > 15.0:
            delta_status = "LONG_DELTA_SKEW"
            delta_badge = f"📈 LONG DELTA (+{total_pos_delta:,.1f} shares equiv)"
        else:
            delta_status = "SHORT_DELTA_SKEW"
            delta_badge = f"📉 SHORT DELTA ({total_pos_delta:,.1f} shares equiv)"

        # Gamma Risk Assessment
        critical_gamma_legs = [l for l in evaluated_legs if l["gamma_risk"] == "EXTREME_GAMMA"]
        elevated_gamma_legs = [l for l in evaluated_legs if l["gamma_risk"] == "ELEVATED_GAMMA"]
        if critical_gamma_legs:
            gamma_verdict = "CRITICAL_GAMMA_WARNING"
            gamma_badge = "🔴 HIGH GAMMA ACCELERATION RISK"
            gamma_note = f"{len(critical_gamma_legs)} leg(s) in extreme gamma zone. Spot gap will accelerate losses exponentially."
        elif elevated_gamma_legs:
            gamma_verdict = "ELEVATED_GAMMA_MONITOR"
            gamma_badge = "⚠️ ELEVATED GAMMA RISK"
            gamma_note = f"{len(elevated_gamma_legs)} leg(s) approaching ATM. Cushion narrowing."
        else:
            gamma_verdict = "STABLE_THETA_HARVEST"
            gamma_badge = "🟢 SAFE / LOW GAMMA ZONE"
            gamma_note = "All legs deep in OTM extrinsic harvest territory. Theta decay velocity dominant."

        return {
            "legs": evaluated_legs,
            "net_delta": round(total_pos_delta, 2),
            "nifty_delta": round(nifty_pos_delta, 2),
            "banknifty_delta": round(banknifty_pos_delta, 2),
            "notional_delta_inr": round(notional_delta_inr, 2),
            "delta_status": delta_status,
            "delta_badge": delta_badge,
            "total_gamma": round(total_pos_gamma, 5),
            "gamma_verdict": gamma_verdict,
            "gamma_badge": gamma_badge,
            "gamma_note": gamma_note,
            "total_theta_daily_inr": round(total_theta_daily, 2),
            "total_theta_15m_inr": round(total_theta_15m, 2),
            "total_vega_inr": round(total_pos_vega, 2)
        }

    @classmethod
    def render_markdown_greeks_table(cls, portfolio_greeks: Dict[str, Any]) -> str:
        """
        Renders the Option Greeks & Sensitivity Matrix table for Section 2 of reports.
        """
        headers = [
            "Contract", "Strike", "Spot Ref", "IV (%)", "σ-Dist", "P(ITM)", "P(Touch)", "Delta (Δ)",
            "Gamma (Γ)", "Daily Theta (₹)", "15-Min Theta (₹)", "Vega (₹/1% IV)", "Gamma Risk Level"
        ]
        rows = []
        for l in portfolio_greeks.get("legs", []):
            name = l["name"]
            strike = f"₹{l['strike']:,.0f}"
            spot = f"₹{l['spot_ref']:,.2f}"
            iv = "n/a" if l.get("iv_source") == "FALLBACK_VIX" else f"{l['iv_pct']:.1f}%"
            _sd = l.get("sigma_distance")
            _pitm = l.get("prob_itm_expiry")
            _ptch = l.get("prob_touch")
            sig_str = f"{_sd:.2f}σ" if _sd is not None else "n/a"
            pitm_str = f"{_pitm * 100.0:.1f}%" if _pitm is not None else "n/a"
            ptch_str = f"{_ptch * 100.0:.1f}%" if _ptch is not None else "n/a"
            # Contract delta and position delta
            delta_str = f"{l['contract_delta']:+.3f} (`{l['pos_delta']:+.1f}`)"
            gamma_str = f"{l['contract_gamma']:.6f}"
            theta_day_str = f"+₹{l['pos_theta_daily']:,.2f}" if l['pos_theta_daily'] >= 0 else f"-₹{abs(l['pos_theta_daily']):,.2f}"
            theta_15m_str = f"+₹{l['pos_theta_15m']:,.2f}" if l['pos_theta_15m'] >= 0 else f"-₹{abs(l['pos_theta_15m']):,.2f}"
            vega_str = f"-₹{abs(l['pos_vega']):,.2f}" if l['pos_vega'] < 0 else f"+₹{l['pos_vega']:,.2f}"
            badge = l["risk_badge"]

            rows.append(
                f"| **{name}** | {strike} | {spot} | **{iv}** | `{sig_str}` | `{pitm_str}` | `{ptch_str}` | {delta_str} | "
                f"`{gamma_str}` | **{theta_day_str}** | **{theta_15m_str}** | {vega_str} | {badge} |"
            )

        # In-Table Portfolio Total Row
        p_delta = portfolio_greeks.get("net_delta", 0.0)
        p_delta_str = f"+{p_delta:,.1f}" if p_delta >= 0 else f"{p_delta:,.1f}"
        p_theta_d = portfolio_greeks.get("total_theta_daily_inr", 0.0)
        p_theta_15m = portfolio_greeks.get("total_theta_15m_inr", 0.0)
        p_vega = portfolio_greeks.get("total_vega_inr", 0.0)
        tot_theta_d_str = f"+₹{p_theta_d:,.2f}" if p_theta_d >= 0 else f"-₹{abs(p_theta_d):,.2f}"
        tot_theta_15m_str = f"+₹{p_theta_15m:,.2f}" if p_theta_15m >= 0 else f"-₹{abs(p_theta_15m):,.2f}"
        tot_vega_str = f"-₹{abs(p_vega):,.2f}" if p_vega < 0 else f"+₹{p_vega:,.2f}"
        gamma_badge = portfolio_greeks.get("gamma_badge", "🟢 SAFE")

        rows.append(
            f"| **TOTAL / PORTFOLIO GREEKS** | — | — | — | — | — | — | **`{p_delta_str}`** | "
            f"**`{portfolio_greeks.get('total_gamma', 0.0):.6f}`** | **{tot_theta_d_str}** | **{tot_theta_15m_str}** | **{tot_vega_str}** | {gamma_badge} |"
        )

        table_md = "| " + " | ".join(headers) + " |\n"
        table_md += "| " + " | ".join([":---" if i == 0 else ":---:" for i in range(len(headers))]) + " |\n"
        table_md += "\n".join(rows) + "\n"

        p_delta = portfolio_greeks.get("net_delta", 0.0)
        p_delta_str = f"+{p_delta:,.1f}" if p_delta >= 0 else f"{p_delta:,.1f}"
        p_theta_d = portfolio_greeks.get("total_theta_daily_inr", 0.0)
        p_theta_15m = portfolio_greeks.get("total_theta_15m_inr", 0.0)
        p_vega = portfolio_greeks.get("total_vega_inr", 0.0)

        n_delta = portfolio_greeks.get("nifty_delta", 0.0)
        bn_delta = portfolio_greeks.get("banknifty_delta", 0.0)
        notional_d = portfolio_greeks.get("notional_delta_inr", 0.0)
        summary_bullets = [
            f"* **Net Delta Exposure:** Nifty: `{n_delta:+.1f}` NIFTY shares | Bank Nifty: `{bn_delta:+.1f}` BANKNIFTY shares | **₹-Notional Delta:** `₹{notional_d:+,.0f}` ({portfolio_greeks.get('delta_badge')})",
            f"* **Expected Theta Velocity:** **+₹{p_theta_d:,.2f} / day** (~**+₹{p_theta_15m:,.2f}** per 15-minute slice)",
            f"* **Gamma Curvature Status:** {portfolio_greeks.get('gamma_badge')} — {portfolio_greeks.get('gamma_note')}",
            f"* **Net Vega Exposure:** **-₹{abs(p_vega):,.2f}** per 1 vol-point of option IV"
        ]

        return table_md + "\n" + "\n".join(summary_bullets) + "\n"


options_greeks_engine = OptionGreeksEngine()
# Backwards-compatibility alias
OptionsGreeksEngine = OptionGreeksEngine
