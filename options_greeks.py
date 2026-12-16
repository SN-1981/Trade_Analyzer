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
from datetime import datetime  # sweep: date class was unused
from typing import Dict, Any, List, Optional, Tuple
from ist_clock import now_ist

DEFAULT_RISK_FREE_RATE = float(os.getenv("SUTRANA_RISK_FREE_RATE", "0.065"))
DEFAULT_DIVIDEND_YIELD = float(os.getenv("SUTRANA_DIVIDEND_YIELD", "0.012"))


def find_leg_greeks(greek_legs: List[Dict[str, Any]], leg: Dict[str, Any]) -> Dict[str, Any]:
    """Greeks for exactly one contract (SA-01).

    A display name such as "Nifty 26,500 CE" can exist for two expiries at once. Match on name AND expiry; fall back to
    name only when it is unambiguous; return {} (no Greeks, hence no trigger) rather than another contract's numbers.
    """
    name = str(leg.get("name", ""))
    expiry = str(leg.get("expiry_date") or "")[:10]
    same_name = [g for g in greek_legs if str(g.get("name", "")) == name]
    exact = [g for g in same_name if expiry and str(g.get("expiry_date") or "")[:10] == expiry]
    if exact:
        return exact[0]
    return same_name[0] if len(same_name) == 1 else {}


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
                "pos_delta": 0.0,
                "pos_gamma": 0.0,
                "pos_theta_daily": 0.0,
                "pos_theta_15m": 0.0,
                "pos_vega": 0.0,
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
            now = now_ist()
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
            leg_greeks["expiry_date"] = str(leg.get("expiry_date") or "")[:10]  # SA-01: contract identity
            leg_greeks["entered_at"] = str(leg.get("entered_at") or "")
            leg_greeks["underlying"] = underlying
            leg_greeks["lot_qty"] = lot_qty
            _ent_p = float(leg.get("entry_prem") or curr_p or 0.0)
            _margin_inr = float(leg.get("margin_inr") or 0.0)
            leg_greeks["breakeven_distance_pts"] = round(abs(strike - spot) + _ent_p, 2)
            leg_greeks["premium_per_margin_pct"] = round((_ent_p * lot_qty / _margin_inr) * 100.0, 2) if _margin_inr > 0 else None
            evaluated_legs.append(leg_greeks)

            total_pos_delta += (leg_greeks.get("pos_delta") or 0.0)
            if is_bn:
                banknifty_pos_delta += (leg_greeks.get("pos_delta") or 0.0)
            else:
                nifty_pos_delta += (leg_greeks.get("pos_delta") or 0.0)
            notional_delta_inr += (leg_greeks.get("pos_delta") or 0.0) * spot
            total_pos_gamma += (leg_greeks.get("pos_gamma") or 0.0)
            total_theta_daily += (leg_greeks.get("pos_theta_daily") or 0.0)
            total_theta_15m += (leg_greeks.get("pos_theta_15m") or 0.0)
            total_pos_vega += (leg_greeks.get("pos_vega") or 0.0)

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

    @classmethod
    def evaluate_risk_and_scenarios(
        cls,
        options_legs: List[Dict[str, Any]],
        nifty_spot: float,
        banknifty_spot: float,
        default_vix: Optional[float] = None,
        now_dt: Optional[datetime] = None,
        nifty_fut: Optional[float] = None,
        banknifty_fut: Optional[float] = None,
        capital_inr: Optional[float] = None,
        broker_margin_used: Optional[float] = None,
        expiry_delta_threshold: float = 0.25,
        spread_warn_pct: float = 2.5,
    ) -> Dict[str, Any]:
        """
        ENH-16 WP-D: Reprices ACTIVE short options book under Black-76 spot/vol/time shocks,
        computes Tier-1 (1.50x) and Tier-2 (2.00x) stop losses, margin utilisation,
        expiry-day gamma flags, and bid-ask spread/liquidity flags.
        """
        now = now_dt or now_ist()
        active_legs = [l for l in (options_legs or []) if str(l.get("status", "ACTIVE")).upper() != "ARCHIVED"]

        # Precompute per-leg pricing inputs & risk flags
        leg_specs: List[Dict[str, Any]] = []
        tier1_by_und: Dict[str, float] = {}
        tier2_by_und: Dict[str, float] = {}
        expiry_gamma_flags: List[Dict[str, Any]] = []
        liquidity_flags: List[Dict[str, Any]] = []
        margin_sum = 0.0
        has_leg_margin = False

        for leg in active_legs:
            name = str(leg.get("name", ""))
            underlying = str(leg.get("underlying") or ("BANKNIFTY" if "BANK" in name.upper() else "NIFTY")).upper()
            is_bn = "BANK" in underlying
            und_norm = "BANKNIFTY" if is_bn else "NIFTY"
            spot = float(banknifty_spot if is_bn else nifty_spot)
            fwd_override = banknifty_fut if is_bn else nifty_fut
            strike = float(leg.get("strike_price", 0.0) or 0.0)
            opt_type = str(leg.get("option_type") or ("CE" if "CE" in name.upper() else "PE")).upper()
            lot_qty = int(leg.get("lot_qty") or leg.get("lot_size") or (30 if is_bn else 65))
            ent_p = float(leg.get("entry_prem") or 0.0)
            cur_p = float(leg.get("curr_prem") or ent_p or 0.0)

            dte_days = 7.0
            exp_str = str(leg.get("expiry_date") or "")[:10]
            if exp_str:
                try:
                    exp_date = datetime.strptime(exp_str, "%Y-%m-%d").date()
                    dte_days = max(0.25, float((exp_date - now.date()).days))
                except ValueError:
                    dte_days = 7.0

            t_years = max(dte_days / 365.0, 0.25 / 365.0)
            fwd = float(fwd_override) if (fwd_override and float(fwd_override) > 0) else (spot * math.exp((DEFAULT_RISK_FREE_RATE - DEFAULT_DIVIDEND_YIELD) * t_years))
            iv, iv_src = cls.calculate_implied_volatility_with_source(
                spot, strike, t_years, DEFAULT_RISK_FREE_RATE, cur_p, opt_type, default_vix=default_vix
            )

            # Tier-1 (1.50x credit) and Tier-2 (2.00x credit) stop loss in Rs from current mark
            t1_loss = max(0.0, (ent_p * 1.50 - cur_p)) * lot_qty if ent_p > 0 else 0.0
            t2_loss = max(0.0, (ent_p * 2.00 - cur_p)) * lot_qty if ent_p > 0 else 0.0
            tier1_by_und[und_norm] = round(tier1_by_und.get(und_norm, 0.0) + t1_loss, 2)
            tier2_by_und[und_norm] = round(tier2_by_und.get(und_norm, 0.0) + t2_loss, 2)

            leg_margin = leg.get("margin_inr")
            if leg_margin is not None and float(leg_margin) > 0:
                margin_sum += float(leg_margin)
                has_leg_margin = True

            # Expiry-day & gamma flag (DTE <= 1 and |delta| >= threshold)
            lg = cls.calculate_leg_greeks(
                spot=spot, strike=strike, dte_days=dte_days, opt_type=opt_type,
                current_prem=cur_p, lot_qty=lot_qty, default_vix=default_vix,
                is_short=True, forward_price=fwd_override,
            )
            abs_d = abs(float(lg.get("contract_delta") or 0.0))
            if dte_days <= 1.0 and abs_d >= expiry_delta_threshold:
                expiry_gamma_flags.append({
                    "name": name, "underlying": und_norm, "dte_days": dte_days, "abs_delta": round(abs_d, 3),
                })

            # Bid-ask spread & liquidity flag
            bid = leg.get("bid")
            ask = leg.get("ask")
            spread_pct = leg.get("spread_pct")
            if spread_pct is None and bid is not None and ask is not None and float(ask) > 0:
                mid = 0.5 * (float(bid) + float(ask))
                if mid > 0:
                    spread_pct = ((float(ask) - float(bid)) / mid) * 100.0
            if spread_pct is not None:
                sp_f = round(float(spread_pct), 2)
                liq_status = "ILLIQUID_SPREAD" if sp_f > spread_warn_pct else "LIQUID"
            else:
                sp_f = None
                liq_status = "NO_BID_ASK"
            liquidity_flags.append({"name": name, "spread_pct": sp_f, "status": liq_status})

            leg_specs.append({
                "name": name, "spot": spot, "fwd": fwd, "strike": strike,
                "opt_type": opt_type, "lot_qty": lot_qty, "dte_days": dte_days,
                "t_years": t_years, "cur_p": cur_p, "iv": iv, "iv_src": iv_src,
            })

        total_margin_used = float(broker_margin_used) if (broker_margin_used is not None and float(broker_margin_used) > 0) else (round(margin_sum, 2) if has_leg_margin else None)
        cap_ref = float(capital_inr) if (capital_inr is not None and float(capital_inr) > 0) else total_margin_used
        margin_util_pct = round((total_margin_used / cap_ref) * 100.0, 2) if (total_margin_used is not None and cap_ref and cap_ref > 0) else None

        def _scenario_pnl(spot_mult: float, vol_shift_pts: float, day_decay: float) -> Dict[str, Any]:
            pnl_inr = 0.0
            priced_legs = 0
            for sp in leg_specs:
                if sp["iv"] <= 0 or sp["iv_src"] == "NO_DATA":
                    continue
                new_fwd = sp["fwd"] * spot_mult
                new_iv = max(0.05, sp["iv"] + (vol_shift_pts / 100.0))
                new_t = max(0.25 / 365.0, (sp["dte_days"] - day_decay) / 365.0)
                base_p = cls.black76_price(sp["fwd"], sp["strike"], sp["t_years"], DEFAULT_RISK_FREE_RATE, sp["iv"], sp["opt_type"])
                shocked_p = cls.black76_price(new_fwd, sp["strike"], new_t, DEFAULT_RISK_FREE_RATE, new_iv, sp["opt_type"])
                # Short option: P&L = (base_p - shocked_p) * lot_qty
                pnl_inr += (base_p - shocked_p) * sp["lot_qty"]
                priced_legs += 1
            pnl_r = round(pnl_inr, 2)
            pnl_pct = round((pnl_r / cap_ref) * 100.0, 2) if (cap_ref and cap_ref > 0) else None
            return {"pnl_inr": pnl_r, "pnl_pct_capital": pnl_pct, "priced_legs": priced_legs}

        scenarios = {
            "spot_-3pct": _scenario_pnl(0.97, 0.0, 0.0),
            "spot_-2pct": _scenario_pnl(0.98, 0.0, 0.0),
            "spot_-1pct": _scenario_pnl(0.99, 0.0, 0.0),
            "spot_+1pct": _scenario_pnl(1.01, 0.0, 0.0),
            "spot_+2pct": _scenario_pnl(1.02, 0.0, 0.0),
            "spot_+3pct": _scenario_pnl(1.03, 0.0, 0.0),
            "vol_-3pts": _scenario_pnl(1.00, -3.0, 0.0),
            "vol_+3pts": _scenario_pnl(1.00, +3.0, 0.0),
            "time_+1d": _scenario_pnl(1.00, 0.0, 1.0),
        }

        return {
            "scenarios": scenarios,
            "tier1_stop_loss_inr": round(sum(tier1_by_und.values()), 2),
            "tier2_stop_loss_inr": round(sum(tier2_by_und.values()), 2),
            "tier1_by_underlying": tier1_by_und,
            "tier2_by_underlying": tier2_by_und,
            "margin_used_inr": total_margin_used,
            "capital_ref_inr": cap_ref,
            "margin_utilisation_pct": margin_util_pct,
            "expiry_gamma_flags": expiry_gamma_flags,
            "liquidity_flags": liquidity_flags,
        }

    @classmethod
    def render_markdown_risk_scenarios(cls, risk_data: Dict[str, Any]) -> str:
        """ENH-16 WP-D: Renders Black-76 stress scenarios, stop-loss exposure, margin, and expiry/liquidity flags."""
        if not isinstance(risk_data, dict):
            return ""
        sc = risk_data.get("scenarios") or {}
        m_str = f"₹{risk_data['margin_used_inr']:,.0f}" if risk_data.get("margin_used_inr") is not None else "n/a"
        u_str = f"{risk_data['margin_utilisation_pct']:.1f}%" if risk_data.get("margin_utilisation_pct") is not None else "n/a"
        lines = [
            "#### TABLE 2.4 — RISK & BLACK-76 SCENARIO STRESS MATRIX",
            f"* **Stop-Loss Risk:** Tier-1 (`1.50x`): `₹{risk_data.get('tier1_stop_loss_inr', 0.0):,.0f}` | Tier-2 (`2.00x`): `₹{risk_data.get('tier2_stop_loss_inr', 0.0):,.0f}` | **Margin Used:** `{m_str}` (`{u_str}`)",
            "| Scenario | Est. P&L (₹) | % of Capital |",
            "| :--- | :---: | :---: |",
        ]
        labels = [
            ("spot_-3pct", "Spot -3%"), ("spot_-2pct", "Spot -2%"), ("spot_-1pct", "Spot -1%"),
            ("spot_+1pct", "Spot +1%"), ("spot_+2pct", "Spot +2%"), ("spot_+3pct", "Spot +3%"),
            ("vol_-3pts", "Vol -3 pts"), ("vol_+3pts", "Vol +3 pts"), ("time_+1d", "Time +1 Day"),
        ]
        for k, lbl in labels:
            s = sc.get(k) or {}
            p = float(s.get("pnl_inr") or 0.0)
            pct = s.get("pnl_pct_capital")
            pct_s = f"{pct:+.2f}%" if pct is not None else "n/a"
            lines.append(f"| {lbl} | ₹{p:+,.0f} | {pct_s} |")
        if risk_data.get("expiry_gamma_flags"):
            lines.append("* **⚠️ Expiry-Day Gamma Flags:** " + ", ".join(f"{x['name']} (DTE {x['dte_days']}, |Δ| {x['abs_delta']})" for x in risk_data["expiry_gamma_flags"]))
        illiquid = [x for x in (risk_data.get("liquidity_flags") or []) if x.get("status") == "ILLIQUID_SPREAD"]
        if illiquid:
            lines.append("* **⚠️ Liquidity / Spread Warnings:** " + ", ".join(f"{x['name']} ({x['spread_pct']}%)" for x in illiquid))
        return "\n".join(lines) + "\n"

    @staticmethod
    def compute_pnl_attribution(
        portfolio_greeks: Dict[str, Any],
        spot_change_pts: float,
        iv_change_pts: float = 0.0,
        days_elapsed: float = 1.0,
        costs_inr: float = 0.0,
        realized_total_pnl: Optional[float] = None,
    ) -> Dict[str, Any]:
        """ENH-16 WP-F: Decomposes daily P&L into theta, delta, gamma, vega, costs, and residual."""
        pg = portfolio_greeks or {}
        delta_sh = float(pg.get("net_delta") or 0.0)
        gamma_val = float(pg.get("total_gamma") or 0.0)
        theta_d = float(pg.get("total_theta_daily_inr") or 0.0)
        vega_1pct = float(pg.get("total_vega_inr") or 0.0)

        dx = float(spot_change_pts or 0.0)
        theta_pnl = round(theta_d * float(days_elapsed), 2)
        delta_pnl = round(delta_sh * dx, 2)
        gamma_pnl = round(0.5 * gamma_val * (dx ** 2), 2)
        vega_pnl = round(vega_1pct * float(iv_change_pts or 0.0), 2)
        costs_r = round(abs(float(costs_inr or 0.0)), 2)
        explained = round(theta_pnl + delta_pnl + gamma_pnl + vega_pnl - costs_r, 2)
        residual = round(float(realized_total_pnl) - explained, 2) if realized_total_pnl is not None else 0.0
        return {
            "theta_pnl_inr": theta_pnl,
            "delta_pnl_inr": delta_pnl,
            "gamma_pnl_inr": gamma_pnl,
            "vega_pnl_inr": vega_pnl,
            "costs_inr": costs_r,
            "explained_pnl_inr": explained,
            "residual_pnl_inr": residual,
        }


options_greeks_engine = OptionGreeksEngine()
# Backwards-compatibility alias
OptionsGreeksEngine = OptionGreeksEngine
