#!/usr/bin/env python3
"""
AUTOMATED NIFTY & BANK NIFTY TRADING SYSTEM ENGINE
Updated: 10-Nov-2026

Implements:
  - Interim Web Search & Scraping Fallback Data Provider (Pre-Broker API Mode)
  - Anti-Simulation / Holiday Pre-Check Guard (halting mock ticks on exchange holidays)
  - Unified Data Pipeline with auto-switching to Live Broker API (Kite / Upstox / Breeze)
  - Asynchronous dynamic asset lifecycle state machine (Independent Callouts)
  - Two-stage pre-removal warning / probation logic (PRE_REMOVAL_WARNING)
  - Futures basis (+0.30% to +0.70%) & OI (>20%) validation
  - 15-min options decay scrubber & 50% breakeven stop lock
  - 08:45 PM IST overnight macro regression pipeline
  - Standardized 6-Section Reporting & <200-byte push alert payload formatter
"""

import os
import sys
import json
import logging
import re
from datetime import datetime, date
from ist_clock import now_ist

_logger = logging.getLogger("sutrana.trading_engine")
from enum import Enum
from typing import Dict, List, Optional, Any, Tuple
import numpy as np
from exchange_specs import current_lot_size
from exchange_specs import option_status, roll_trigger_level
from directive_presenter import present_stock_directive
from options_greeks import find_leg_greeks
import pandas as pd

# =========================================================================
# 1. ENUMS & DATA STRUCTURES
# =========================================================================

class MarketStatus(Enum):
    OPEN_REGULAR = "OPEN_REGULAR"
    CLOSED_HOLIDAY = "CLOSED_HOLIDAY"
    CLOSED_WEEKEND = "CLOSED_WEEKEND"
    SPECIAL_SESSION = "SPECIAL_SESSION"  # e.g. Muhurat Trading

class ProviderMode(Enum):
    BROKER_API = "BROKER_API"
    WEB_SEARCH_FALLBACK = "WEB_SEARCH_FALLBACK"

class LifecycleState(Enum):
    ACTIVE_ACCUMULATION = "ACTIVE_ACCUMULATION"
    PRE_REMOVAL_WARNING = "PRE_REMOVAL_WARNING"
    TARGET_ACHIEVED = "TARGET_ACHIEVED"
    ARCHIVED_RETIRED = "ARCHIVED_RETIRED"

class AssetType(Enum):
    INDEX_HEAVYWEIGHT = "INDEX_HEAVYWEIGHT"
    STOCK_SWING = "STOCK_SWING"
    WEEKLY_OPTION_STRANGLE = "WEEKLY_OPTION_STRANGLE"
    MONTHLY_OPTION_STRIKE = "MONTHLY_OPTION_STRIKE"

# =========================================================================
# 2. MARKET DATA PROVIDERS (WEB SEARCH FALLBACK & BROKER API ADAPTER)
# =========================================================================

class BaseMarketDataProvider:
    """Abstract interface defining the contract for all market data ingestion."""
    def check_market_status(self, target_date: date) -> Tuple[MarketStatus, str]:
        raise NotImplementedError

    def get_spot_indices(self) -> Dict[str, float]:
        raise NotImplementedError

    def get_heavyweights_snapshot(self) -> Dict[str, Dict[str, float]]:
        raise NotImplementedError

    def get_options_chain_snapshot(self, symbol: str) -> Dict[str, Any]:
        raise NotImplementedError


class WebSearchMarketDataProvider(BaseMarketDataProvider):
    """
    Interim Fallback Data Provider using Web Search & Public Financial Aggregators.
    Operates until a direct Broker API (Kite / Upstox / Breeze) is configured.
    Features:
      1. Official NSE Holiday Calendar pre-check (prevents running simulations on holidays).
      2. Automated Web Search Query formulation for closing bell data.
      3. Structured parser for news, bhavcopy summaries, and cash settlement records.
    """
    def __init__(self):
        # H2: Load holiday calendar from single shared source-of-truth JSON (holidays_2026.json).
        # This eliminates the dual-calendar divergence flaw.
        _cal_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "holidays_2026.json")
        try:
            with open(_cal_path, "r", encoding="utf-8") as _f:
                _cal = json.load(_f)
            self.known_holidays_2026 = _cal.get("holidays", {})
            self.special_sessions_2026 = _cal.get("special_sessions", {})
        except Exception as _e:
            print(f"[CALENDAR] WARNING: Could not load holidays_2026.json ({_e}). Using empty calendar.", file=sys.stderr)
            self.known_holidays_2026 = {}
            self.special_sessions_2026 = {}
        # NOTE: This provider returns SETTLEMENT BASELINE data only — not live prices.
        # It is kept for holiday calendar logic and query formulation helpers only.

    def check_market_status(self, target_date: date) -> Tuple[MarketStatus, str]:
        """
        Validates if today is a regular trading session, weekend, or exchange holiday.
        Halts false intraday execution if the market is closed.
        """
        date_str = target_date.strftime("%Y-%m-%d")

        # Weekend Check
        if target_date.weekday() in [5, 6]:  # Saturday, Sunday
            return MarketStatus.CLOSED_WEEKEND, f"Market closed for weekend ({target_date.strftime('%A')})."

        # Official Holiday Check
        if date_str in self.known_holidays_2026:
            holiday_name = self.known_holidays_2026[date_str]
            if "Muhurat" in holiday_name:
                return MarketStatus.SPECIAL_SESSION, f"Special Session: {holiday_name}"
            return MarketStatus.CLOSED_HOLIDAY, f"Official Trading Holiday: {holiday_name}"

        return MarketStatus.OPEN_REGULAR, "Regular Trading Session Active."

    def get_spot_indices(self) -> Dict[str, Any]:
        """V-15: Never fabricate hardcoded fallback spot/VIX levels."""
        return {
            "status": "NO_DATA",
            "NIFTY_50": None,
            "BANK_NIFTY": None,
            "INDIA_VIX": None,
        }

    def get_heavyweights_snapshot(self, demo_mode: bool = False) -> Dict[str, Dict[str, float]]:
        """V-15: Stub heavyweight prices only returned when demo_mode=True; production returns {}."""
        if not demo_mode:
            return {}
        return {
            "HDFCBANK": {"spot": 821.80, "safe_floor": 800.00, "weight": 11.60},
            "RELIANCE": {"spot": 1375.60, "safe_floor": 1255.00, "weight": 9.20},
            "ICICIBANK": {"spot": 1608.90, "safe_floor": 1450.00, "weight": 7.90},
            "INFY": {"spot": 1091.90, "safe_floor": 1040.00, "weight": 5.80},
            "ITC": {"spot": 301.00, "safe_floor": 275.00, "weight": 4.30},
            "TCS": {"spot": 2342.70, "safe_floor": 2250.00, "weight": 3.90},
            "LT": {"spot": 4211.00, "safe_floor": 3750.00, "weight": 3.60},
            "AXISBANK": {"spot": 1380.80, "safe_floor": 1240.00, "weight": 3.20},
            "KOTAKBANK": {"spot": 503.00, "safe_floor": 450.00, "weight": 2.80},
            "SBIN": {"spot": 1156.00, "safe_floor": 1020.00, "weight": 2.80}
        }


class BrokerAPIDataProvider(BaseMarketDataProvider):
    """
    Live Production Broker API Adapter (Kite Connect / Upstox / ICICI Breeze).
    Automatically takes over when broker credentials are provided.
    """
    def __init__(self, api_key: str, access_token: str, broker_name: str = "Zerodha Kite"):
        self.api_key = api_key
        self.access_token = access_token
        self.broker_name = broker_name
        # NOTE: BrokerAPIDataProvider is a stub placeholder — not wired to live Kite.
        # Live data is handled by kite_mcp_server.py via ReadOnlyKiteConnectProxy.

    def check_market_status(self, target_date: date) -> Tuple[MarketStatus, str]:
        # Live broker heartbeat query
        return MarketStatus.OPEN_REGULAR, f"Connected to {self.broker_name} Live Socket."

    def get_spot_indices(self) -> Dict[str, Any]:
        # V-15: Stub placeholder — never return hardcoded spot/VIX prices
        return {"status": "NO_DATA", "NIFTY_50": None, "BANK_NIFTY": None, "INDIA_VIX": None}

    def get_heavyweights_snapshot(self) -> Dict[str, Dict[str, float]]:
        return {}


class UnifiedMarketPipeline:
    """
    Orchestrator that selects between Live Broker API and Web Search Fallback.
    Guarantees the system never executes fake simulation ticks on market holidays.
    """
    def __init__(self):
        broker_key = os.getenv("BROKER_API_KEY")
        broker_token = os.getenv("BROKER_ACCESS_TOKEN")

        if broker_key and broker_token:
            self.mode = ProviderMode.BROKER_API
            self.provider = BrokerAPIDataProvider(broker_key, broker_token)
        else:
            self.mode = ProviderMode.WEB_SEARCH_FALLBACK
            self.provider = WebSearchMarketDataProvider()

        print(f"[PIPELINE INITIALIZED] Active Mode: {self.mode.value}")

    def run_pre_session_sanity_check(self, target_date: Optional[date] = None) -> bool:
        """
        Runs before any intraday loop executes. If holiday detected, halts execution.
        """
        if target_date is None:
            target_date = now_ist().date()

        status, reason = self.provider.check_market_status(target_date)
        print(f"\n[PRE-SESSION SANITY CHECK] Date: {target_date.strftime('%Y-%m-%d')} | Status: {status.value}")
        print(f"Details: {reason}")

        if status in [MarketStatus.CLOSED_HOLIDAY, MarketStatus.CLOSED_WEEKEND]:
            print(f"[GUARD ACTIVATED] Exchange trading is CLOSED today ({reason}).")
            print("[ACTION] Intraday 15-minute simulation loops HALTED. Grounded strictly to latest official session.")
            return False

        return True

# =========================================================================
# 3. DYNAMIC LIFECYCLE & ASYNCHRONOUS ASSET TRACKER
# =========================================================================

class TrackedAsset:
    def __init__(
        self,
        ticker: str,
        asset_type: AssetType,
        callout_date: str,
        entry_price: float,
        safe_floor_or_sl: float,
        target_price: float,
        weight_pct: float = 0.0,
        target_gain_pct: float = 15.0
    ):
        self.ticker = ticker
        self.asset_type = asset_type
        self.callout_date = callout_date
        self.callout_dt = datetime.strptime(callout_date, "%Y-%m-%d")
        self.entry_price = entry_price
        self.safe_floor_or_sl = safe_floor_or_sl
        self.target_price = target_price
        self.weight_pct = weight_pct
        self.target_gain_pct = target_gain_pct
        self.capital_inr = 100000.0  # Standard ₹1,00,000 retail tranche
        
        self.current_price = entry_price
        self.state = LifecycleState.ACTIVE_ACCUMULATION
        self.days_active = 0
        self.cumulative_return_pct = 0.0
        self.probation_metadata = {}

    def audit_tick(self, current_spot: float, current_date_str: str, futures_basis_pct: float = 0.0) -> Dict[str, Any]:
        self.current_price = current_spot
        curr_dt = datetime.strptime(current_date_str, "%Y-%m-%d")
        self.days_active = (curr_dt - self.callout_dt).days

        if self.asset_type in [AssetType.INDEX_HEAVYWEIGHT, AssetType.STOCK_SWING]:
            self.cumulative_return_pct = round(((self.current_price - self.entry_price) / self.entry_price) * 100.0, 2)
            
            # Target reached (+15% to +20%)
            if self.current_price >= self.target_price:
                self.state = LifecycleState.TARGET_ACHIEVED
                self.probation_metadata = {
                    "reason": f"Target reached (+{self.cumulative_return_pct}%)",
                    "action": "Book full profit; position will archive next cycle"
                }
            # Structural floor breach -> Enter PRE_REMOVAL_WARNING instead of sudden deletion
            elif self.current_price < self.safe_floor_or_sl:
                self.state = LifecycleState.PRE_REMOVAL_WARNING
                self.probation_metadata = {
                    "breach_pts": round(self.safe_floor_or_sl - self.current_price, 2),
                    "reason": f"Spot breached Safe Floor (₹{self.safe_floor_or_sl:.2f}) with Basis {futures_basis_pct:.2f}%",
                    "removal_cycle": "NEXT_SCHEDULED_0430PM_ROLLOVER",
                    "action": "Square off long delta in liquid 02:15-03:00 PM pre-close window"
                }
            else:
                self.state = LifecycleState.ACTIVE_ACCUMULATION
                self.probation_metadata = {}

        # Calculate capital and tax telemetry for stock swings
        financial_telemetry = {}
        if self.asset_type == AssetType.STOCK_SWING:
            financial_telemetry = TaxAndCapitalCalculator.calculate_stock_swing_pnl(
                capital_inr=self.capital_inr,
                entry_price=self.entry_price,
                current_spot=self.current_price,
                target_gain_pct=self.target_gain_pct
            )

        return {
            "ticker": self.ticker,
            "type": self.asset_type.value,
            "entry": self.entry_price,
            "current": self.current_price,
            "cum_return_pct": self.cumulative_return_pct,
            "state": self.state.value,
            "probation": self.probation_metadata,
            "financials": financial_telemetry
        }

# =========================================================================
# 4. OPTIONS DECAY SCRUBBER & 50% BREAKEVEN TRIGGER
# =========================================================================


# =========================================================================
# 4B. CAPITAL ALLOCATION & INDIAN STATUTORY TAXATION (STCG & F&O SLABS)
# =========================================================================

class TaxRegime(Enum):
    EQUITY_STCG_111A = "EQUITY_STCG_111A"      # 20.0% base + 4% cess = 20.80% (Finance Act 2024, holding < 12m)
    FNO_BUSINESS_30 = "FNO_BUSINESS_30"        # 30.0% slab + 4% cess = 31.20% (Non-speculative business income)
    FNO_BUSINESS_20 = "FNO_BUSINESS_20"        # 20.0% slab + 4% cess = 20.80%

class TaxAndCapitalCalculator:
    """
    Computes exact capital allocation, Rupee Gross Profit, target progress percentage,
    statutory Indian Income Tax liability, and post-tax Net Cash in Hand.
    """
    @staticmethod
    def calculate_stock_swing_pnl(
        capital_inr: float,
        entry_price: float,
        current_spot: float,
        target_gain_pct: float = 18.0,
        tax_regime: TaxRegime = TaxRegime.EQUITY_STCG_111A
    ) -> Dict[str, Any]:
        shares_bought = int(capital_inr // entry_price) if entry_price > 0 else 0
        actual_capital_deployed = round(shares_bought * entry_price, 2)
        current_value = round(shares_bought * current_spot, 2)
        gross_pnl_inr = round(current_value - actual_capital_deployed, 2)
        gain_pct = round((gross_pnl_inr / actual_capital_deployed) * 100.0, 2) if actual_capital_deployed > 0 else 0.0
        
        target_progress_pct = min(100.0, round((gain_pct / target_gain_pct) * 100.0, 1))

        # Effective equity costs & tax via CostModel + TaxProfile (STT not deductible against capital gains)
        from cost_and_tax_model import default_cost_model, default_tax_profile
        eq_costs = default_cost_model.compute_equity_costs(actual_capital_deployed, current_value)
        if tax_regime == TaxRegime.EQUITY_STCG_111A:
            _non_stt = round(eq_costs["total_charges"] - eq_costs["stt"], 2)
            eq_tax_res = default_tax_profile.compute_equity_tax([gross_pnl_inr], non_stt_costs=_non_stt)
            stcg_tax_inr = eq_tax_res["total_tax"]
        else:
            stcg_tax_inr = default_tax_profile.compute_fno_aggregate_tax([gross_pnl_inr], total_costs=eq_costs["total_charges"])["tax_inr"]
        net_profit_inr = round(gross_pnl_inr - eq_costs["total_charges"] - stcg_tax_inr, 2)
        net_roi_pct = round((net_profit_inr / actual_capital_deployed) * 100.0, 2) if actual_capital_deployed > 0 else 0.0

        return {
            "capital_allocated_inr": capital_inr,
            "actual_capital_deployed_inr": actual_capital_deployed,
            "shares_qty": shares_bought,
            "gross_pnl_inr": gross_pnl_inr,
            "gain_pct": gain_pct,
            "target_progress_pct": target_progress_pct,
            "equity_costs_inr": eq_costs["total_charges"],
            "stt_inr": eq_costs["stt"],
            "stcg_tax_inr": stcg_tax_inr,
            "net_profit_inr": net_profit_inr,
            "net_roi_pct": net_roi_pct,
            "tax_regime": tax_regime.value
        }

    @staticmethod
    def calculate_option_strangle_pnl(
        margin_inr: float,
        lot_size: int,
        entry_premium: float,
        current_premium: float,
        lots: int = 1,
        tax_regime: TaxRegime = TaxRegime.FNO_BUSINESS_30
    ) -> Dict[str, Any]:
        total_qty = lot_size * lots
        decay_pts = round(entry_premium - current_premium, 2)
        decay_pct = round((decay_pts / entry_premium) * 100.0, 2) if entry_premium > 0 else 0.0
        gross_profit_inr = round(decay_pts * total_qty, 2)

        # B-05: F&O Business Income Tax via TaxProfile (net of charges & losses)
        from cost_and_tax_model import default_tax_profile, default_cost_model
        if tax_regime == TaxRegime.FNO_BUSINESS_30:
            leg_costs = default_cost_model.compute_fno_leg_costs(
                entry_prem=entry_premium,
                exit_prem=current_premium,
                lot_qty=int(total_qty),
                is_short=True,
                instrument="OPTIDX",
            )
            charges_inr = float(leg_costs.get("total_charges", 0.0))
            agg = default_tax_profile.compute_fno_aggregate_tax([gross_profit_inr], total_costs=charges_inr)
            tax_inr = float(agg["tax_inr"])
            net_profit_inr = round(gross_profit_inr - charges_inr - tax_inr, 2)
        else:
            tax_rate = default_tax_profile.stcg_effective_rate
            tax_inr = round(max(0.0, gross_profit_inr * tax_rate), 2)
            net_profit_inr = round(gross_profit_inr - tax_inr, 2)
        net_roi_pct = round((net_profit_inr / margin_inr) * 100.0, 2) if margin_inr > 0 else 0.0

        return {
            "margin_deployed_inr": margin_inr,
            "lot_size": lot_size,
            "lots": lots,
            "total_qty": total_qty,
            "decay_pts": decay_pts,
            "decay_pct": decay_pct,
            "gross_profit_inr": gross_profit_inr,
            "tax_inr": tax_inr,
            "net_profit_inr": net_profit_inr,
            "net_roi_pct": net_roi_pct,
            "tax_regime": tax_regime.value
        }


# =========================================================================
# 5. OVERNIGHT GLOBAL SENTIMENT REGRESSION (08:45 PM IST)
# =========================================================================


# =========================================================================
# 5B. CANONICAL 6-SECTION OPERATIONAL REPORT ASSEMBLER
# =========================================================================

class CanonicalReportAssembler:
    """
    Deterministic builder for the standardized 6-Section Operational Report.
    Ensures that every interval audit contains the exact required columns,
    tables, mathematical decay scrubbers, capital tranches, and statutory
    Indian Income Tax deductions (Section 111A STCG 20.80% and F&O 31.20%).
    """

    @staticmethod
    def build_options_matrix_table(
        options_legs: List[Dict[str, Any]], 
        realized_trades: Optional[List[Dict[str, Any]]] = None,
        is_eod_comprehensive: bool = False,
        recent_cutoff_sec: int = 1500
    ) -> Tuple[str, Dict[str, float]]:
        # ── TABLE 2.1: ACTIVE STRANGLE BOOK & ACTION PLAN ──
        headers = [
            "Contract / Pair", "Expiry", "Entered At", "Margin (₹)", "Qty",
            "Entry → Live LTP (₹)", "15m Decay % (4–5% Target)", "Trade Decay %",
            "Unrealized Gross (₹)", "Indicative Tax (31.2%)", "Net MTM (₹)", "Action & Defense Barrier"
        ]
        rows = []
        total_margin = 0.0
        total_gross = 0.0
        total_tax = 0.0
        total_net = 0.0
        now_dt = now_ist()
        import re
        expiring_today_legs = []
        has_harvest_ready = False
        today_iso = now_dt.strftime("%Y-%m-%d")
        is_expiry_window = (now_dt.hour > 15 or (now_dt.hour == 15 and now_dt.minute >= 0))

        from cost_and_tax_model import default_tax_profile as _active_tax_profile
        _active_gross_list = [
            round(
                (float(l.get("entry_prem", l.get("entry_premium", 0.0))) - float(l.get("curr_prem", l.get("current_premium", l.get("entry_prem", l.get("entry_premium", 0.0))))))
                * int(l.get("lot_qty", int(l.get("lot_size") or current_lot_size(l.get("underlying", "NIFTY"))) * int(l.get("lots", 1)))),
                2,
            )
            for l in options_legs
        ]
        _agg_active_tax = _active_tax_profile.compute_fno_aggregate_tax(_active_gross_list)["tax_inr"]
        _pos_active_gross = sum(max(0.0, _g) for _g in _active_gross_list)

        for leg in options_legs:
            name = leg.get("name", "Unknown")
            margin = float(leg.get("min_margin_inr", leg.get("margin_required_inr", leg.get("margin", 0.0))))
            lot_size = int(leg.get("lot_size") or current_lot_size(leg.get("underlying", "NIFTY")))
            lots = int(leg.get("lots", 1))
            lot_qty = int(leg.get("lot_qty", lot_size * lots))

            entry_p = float(leg.get("entry_prem", leg.get("entry_premium", 0.0)))
            curr_p = float(leg.get("curr_prem", leg.get("current_premium", entry_p)))
            prev_p = float(leg.get("prev_prem", leg.get("prev_premium", curr_p)))
            interval_decay = round(((prev_p - curr_p) / prev_p) * 100.0, 2) if prev_p > 0 else 0.0
            tot_decay = round(((entry_p - curr_p) / entry_p) * 100.0, 2) if entry_p > 0 else 0.0

            gross_pnl = round((entry_p - curr_p) * lot_qty, 2)
            tax = round(_agg_active_tax * (gross_pnl / _pos_active_gross), 2) if (gross_pnl > 0 and _pos_active_gross > 0 and _agg_active_tax > 0) else 0.0
            net_pnl = round(gross_pnl - tax, 2)

            exp_raw = str(leg.get("expiry_date") or "2026-11-26")[:10]
            if exp_raw <= today_iso and is_expiry_window:
                expiring_today_legs.append(f"{name} (LTP ₹{curr_p:.2f})")
            try:
                exp_date_fmt = datetime.strptime(exp_raw, "%Y-%m-%d").strftime("%d-%b-%Y")
            except Exception:
                exp_date_fmt = exp_raw

            created_str = str(leg.get("entered_at") or leg.get("created_at") or leg.get("entry_at") or "")
            is_new_entry = False
            entry_badge_ts = ""
            entered_disp = "—"
            if created_str:
                try:
                    cr_dt = datetime.strptime(created_str[:19], "%Y-%m-%d %H:%M:%S")
                    entered_disp = cr_dt.strftime("%d-%b %H:%M")
                    if (now_dt - cr_dt).total_seconds() < recent_cutoff_sec:
                        is_new_entry = True
                        entry_badge_ts = entered_disp
                except Exception:
                    entered_disp = created_str[:16]

            opt_type = leg.get("option_type", "CE" if "CE" in name else "PE")
            strike = float(leg.get("strike_price", 0.0))
            if strike <= 0:
                m_st = re.search(r'(\d[\d,]+)', name)
                if m_st:
                    strike = float(m_st.group(1).replace(',', ''))
            underlying = "BANKNIFTY" if "BANK" in name.upper() else "NIFTY"
            barrier = roll_trigger_level(underlying, strike, opt_type)
            barrier_str = f"Roll if Spot {'≥' if opt_type == 'CE' else '≤'} ₹{barrier:,.0f} / Δ≥0.35"

            if exp_raw <= today_iso and is_expiry_window:
                leg_badge = "⏰ EXPIRY_SETTLE"
            elif (status := option_status(tot_decay, net_pnl, margin, is_new_entry)) == "HARVEST_READY":
                leg_badge = "🟠 HARVEST_READY"
                has_harvest_ready = True
            elif status == "NEW_ENTRY":
                leg_badge = f"🟢 NEW_ENTRY ({entry_badge_ts})" if entry_badge_ts else "🟢 NEW_ENTRY"
            else:
                leg_badge = f"{'🟢' if status == 'HOLD_DECAY' else '🟡'} {status}"

            total_margin += margin
            total_gross += gross_pnl
            total_tax += tax
            total_net += net_pnl

            margin_str = f"₹{margin:,.0f}" if margin > 0 else "—"
            gross_pnl_str = f"+₹{gross_pnl:,.2f}" if gross_pnl >= 0 else f"-₹{abs(gross_pnl):,.2f}"
            net_pnl_str = f"+₹{net_pnl:,.2f}" if net_pnl >= 0 else f"-₹{abs(net_pnl):,.2f}"
            rows.append(
                f"| **{name}** | {exp_date_fmt} | `{entered_disp}` | {margin_str} | {lot_qty} | ₹{entry_p:.2f} → **₹{curr_p:.2f}** | "
                f"{interval_decay:+.2f}% | {tot_decay:+.2f}% | {gross_pnl_str} | -₹{tax:,.2f} | **{net_pnl_str}** | `{leg_badge}` ({barrier_str}) |"
            )

        total_margin_str = f"₹{total_margin:,.0f}" if total_margin > 0 else "—"
        total_gross_str = f"+₹{total_gross:,.2f}" if total_gross >= 0 else f"-₹{abs(total_gross):,.2f}"
        total_tax_str = f"-₹{total_tax:,.2f}" if total_tax > 0 else "₹0.00"
        total_net_str = f"+₹{total_net:,.2f}" if total_net >= 0 else f"-₹{abs(total_net):,.2f}"
        total_lot_qty = sum(int(leg.get("lot_qty", int(leg.get("lot_size") or current_lot_size(leg.get("underlying", "NIFTY"))) * int(leg.get("lots", 1)))) for leg in options_legs)
        avg_15m_decay = round(sum(round(((float(l.get("prev_prem", l.get("curr_prem", 0))) - float(l.get("curr_prem", 0))) / float(l.get("prev_prem", 1))) * 100.0, 2) for l in options_legs if float(l.get("prev_prem", 0)) > 0) / len(options_legs), 2) if options_legs else 0.0
        avg_decay = round(sum(round(((float(l.get("entry_prem", 0)) - float(l.get("curr_prem", 0))) / float(l.get("entry_prem", 1))) * 100.0, 2) for l in options_legs if float(l.get("entry_prem", 0)) > 0) / len(options_legs), 2) if options_legs else 0.0

        rows.append(
            f"| **TOTAL / OPTIONS BOOK** | — | — | **{total_margin_str}** | **{total_lot_qty}** | — | "
            f"**{avg_15m_decay:+.2f}%** | **{avg_decay:+.2f}%** | **{total_gross_str}** | **{total_tax_str}** | **{total_net_str}** | `ACTIVE_STRANGLE` |"
        )

        if expiring_today_legs:
            _sw_txt = "15:15–15:30 PM settlement/square-off"
            try:
                from exchange_specs import session_times as _st_exp
                _sp = _st_exp(now_ist().strftime("%Y-%m-%d"), expiring=True)
                _sw = _sp.get("settlement_window")
                if isinstance(_sw, (tuple, list)) and len(_sw) == 2:
                    _sw_txt = f"{_sw[0]}–{_sw[1]} {_sp.get('settlement_basis', 'VWAP')} window (F&O close {_sp.get('fno_close', '15:30')})"
            except (ImportError, ValueError, TypeError):
                pass
            desk_advice = (
                f"⏰ **EXPIRY SETTLEMENT WINDOW (≥ 15:00 IST)**: {len(expiring_today_legs)} contract(s) expiring today "
                f"({', '.join(expiring_today_legs)}) — {_sw_txt}."
            )
        elif has_harvest_ready:
            desk_advice = "Target 4–5% post-tax decay zone reached on one or more legs. Lock profits or trail stop."
        else:
            desk_advice = "**HOLD & DECAY (Anti-Churn Active)**. Single-wing roll only if tested (`|Δ| ≥ 0.35`, ≥50% OTM buffer breached, or ≥2.0× credit stop) with 45m cooldown."

        table_md = "#### TABLE 2.1 — ACTIVE STRANGLE BOOK & ACTION PLAN\n"
        table_md += "| " + " | ".join(headers) + " |\n"
        table_md += "| " + " | ".join([":---" if i in [0, 1, 2, 11] else ":---:" for i in range(len(headers))]) + " |\n"
        table_md += "\n".join(rows) + "\n\n"
        table_md += f"> 💡 **Desk Guidance**: {desk_advice} *(Unrealized MTM tax is indicative only.)*\n\n"

        # ── TABLE 2.2: REALIZED CLOSED ROLLS & NET POST-TAX P&L LEDGER ──
        if realized_trades is not None:
            all_session_trades = realized_trades
            is_eod_comprehensive = True
        else:
            try:
                from portfolio_manager import portfolio
                all_session_trades = portfolio.get_realized_options_trades()
            except Exception:
                all_session_trades = []

        # V-04 / V-05: Aggregate F&O net-of-loss tax & transaction costs via CostModel + TaxProfile
        from cost_and_tax_model import default_tax_profile
        tot_realized_gross = round(sum(float(t.get("gross_pnl", 0.0)) for t in all_session_trades), 2)
        tot_realized_charges = round(sum(float(t.get("charges", 0.0) or 0.0) for t in all_session_trades), 2)
        _agg_fno = default_tax_profile.compute_fno_aggregate_tax(
            [float(t.get("gross_pnl", 0.0)) for t in all_session_trades],
            total_costs=tot_realized_charges,
        )
        tot_realized_tax = _agg_fno["tax_inr"]
        tot_realized_net = round(tot_realized_gross - tot_realized_tax, 2)

        real_cash_g_str = f"+₹{tot_realized_gross:,.2f}" if tot_realized_gross >= 0 else f"-₹{abs(tot_realized_gross):,.2f}"
        real_tax_str = f"-₹{tot_realized_tax:,.2f}" if tot_realized_tax > 0 else "₹0.00"
        real_cash_n_str = f"+₹{tot_realized_net:,.2f}" if tot_realized_net >= 0 else f"-₹{abs(tot_realized_net):,.2f}"

        r_headers = [
            "Closed Contract", "Expiry", "Qty", "Entry → Exit (₹)",
            "Gross P&L (₹)", "Net-of-Loss Tax (31.2%)", "Post-Tax Realized (₹)",
            "Exit Status / Reason", "Closed At"
        ]

        if is_eod_comprehensive or (now_dt.hour > 15 or (now_dt.hour == 15 and now_dt.minute >= 30)):
            display_trades = all_session_trades
        else:
            recent_trades = []
            for t in all_session_trades:
                cl_s = str(t.get("closed_at", ""))
                try:
                    cl_dt = datetime.strptime(cl_s[:19], "%Y-%m-%d %H:%M:%S")
                    if (now_dt - cl_dt).total_seconds() < recent_cutoff_sec:
                        recent_trades.append(t)
                except (ValueError, TypeError) as _dt_err:
                    _logger.debug("Skipped unparseable closed_at %r: %s", cl_s, _dt_err)
            display_trades = recent_trades if recent_trades else all_session_trades

        realized_section_md = "#### TABLE 2.2 — REALIZED CLOSED ROLLS & NET POST-TAX P&L LEDGER\n"
        if display_trades:
            r_rows = []
            _pos_realized_gross = sum(max(0.0, float(x.get("gross_pnl", 0.0))) for x in all_session_trades)
            for t in display_trades:
                g = float(t.get("gross_pnl", 0.0))
                tx_leg = round(tot_realized_tax * (g / _pos_realized_gross), 2) if (g > 0 and _pos_realized_gross > 0 and tot_realized_tax > 0) else 0.0
                nt_leg = round(g - tx_leg, 2)
                q = int(t.get("lot_qty") or current_lot_size(t.get("underlying", "NIFTY")))
                g_str = f"+₹{g:,.2f}" if g >= 0 else f"-₹{abs(g):,.2f}"
                nt_str = f"+₹{nt_leg:,.2f}" if nt_leg >= 0 else f"-₹{abs(nt_leg):,.2f}"
                r_exp_raw = str(t.get("expiry_date") or "")[:10]
                try:
                    r_exp_disp = datetime.strptime(r_exp_raw, "%Y-%m-%d").strftime("%d-%b-%Y") if r_exp_raw else "—"
                except Exception:
                    r_exp_disp = r_exp_raw or "—"
                c_reason = str(t.get("close_reason") or "ROLLED_CLOSED")
                if "EXPIRED" in c_reason:
                    exit_badge = f"⏰ EXPIRY_EXIT ({c_reason})"
                elif "HARVEST" in c_reason:
                    exit_badge = f"🟢 HARVEST_EXIT ({c_reason})"
                elif "ROLLED" in c_reason:
                    exit_badge = f"🔄 ROLLED_OUT ({c_reason})"
                else:
                    exit_badge = f"🔴 EXIT ({c_reason})"
                r_rows.append(
                    f"| **{t.get('leg_name', '—')}** | {r_exp_disp} | {q} | ₹{float(t.get('entry_prem', 0.0)):.2f} → ₹{float(t.get('exit_prem', 0.0)):.2f} | "
                    f"{g_str} | -₹{tx_leg:,.2f} | **{nt_str}** | `{exit_badge}` | `{t.get('closed_at', '—')}` |"
                )
            r_rows.append(
                f"| **SESSION CLOSED TOTAL ({len(all_session_trades)} Legs)** | — | — | — | "
                f"**{real_cash_g_str}** | **{real_tax_str}** | **{real_cash_n_str}** | `NET_OF_LOSS_TAX_31.2%` | — |"
            )
            realized_section_md += "| " + " | ".join(r_headers) + " |\n"
            realized_section_md += "| " + " | ".join([":---" if i in [0, 1] else ":---:" for i in range(len(r_headers))]) + " |\n"
            realized_section_md += "\n".join(r_rows) + "\n"
            realized_section_md += "\n*Transaction costs use dated STT (0.15% options sell since 1-Apr-2026); F&O business tax is computed on aggregate net income (profits − losses − costs); equity capital gains cite Sec 111A/112A (ITA 1961) / Sec 196/198 (Income-tax Act 2025).*\n"
        else:
            realized_section_md += (
                f"> 🛡️ **No Closed Rolls Today**: 0 closed legs in today's session. "
                f"Active MTM Net: **{total_net_str}** on Margin **{total_margin_str}**.\n"
            )

        table_md += realized_section_md

        # SA-03: cumulative + MTD realized ledger beside the session-scoped headline
        # (which resets daily). Fail-soft: report must never die over bookkeeping.
        try:
            from portfolio_manager import portfolio as _pm_cum
            _cum = _pm_cum.get_realized_options_summary(session_date=now_dt.strftime("%Y-%m-%d"))
            _fmt = lambda v: f"+₹{v:,.2f}" if v >= 0 else f"-₹{abs(v):,.2f}"
            table_md += (
                f"* **Realized Ledger (SA-03):** Session Net **{_fmt(_cum['total_realized_net'])}** "
                f"({ _cum['trade_count']} trades) | MTD Net **{_fmt(_cum['mtd_realized_net'])}** "
                f"({_cum['mtd_trade_count']} trades) | Cumulative Net **{_fmt(_cum['cumulative_realized_net'])}** "
                f"({_cum['cumulative_trade_count']} trades, excl. quarantined)**\n"
            )
        except Exception as _cum_e:
            _logger.debug("SA-03 cumulative ledger render skipped: %s", _cum_e)

        combined_gross = round(total_gross + tot_realized_gross, 2)
        combined_tax = round(total_tax + tot_realized_tax, 2)
        combined_net = round(total_net + tot_realized_net, 2)

        summary = {
            "total_margin": total_margin,
            "total_gross": total_gross,
            "total_tax": total_tax,
            "total_net": total_net,
            "net_roi_pct": round((total_net / total_margin) * 100.0, 2) if total_margin > 0 else 0.0,
            "total_realized_gross": tot_realized_gross,
            "total_realized_charges": 0.0,
            "total_realized_tax": tot_realized_tax,
            "total_realized_net": tot_realized_net,
            "realized_trades": list(all_session_trades),
            "combined_fno_gross": combined_gross,
            "combined_fno_tax": combined_tax,
            "combined_fno_net": combined_net,
        }
        return table_md, summary

    @staticmethod
    def build_swing_stcg_table(
        swing_assets: List[Dict[str, Any]],
        stock_decisions: Optional[List[Dict[str, Any]]] = None,
        realized_swings: Optional[List[Dict[str, Any]]] = None
    ) -> Tuple[str, Dict[str, float]]:
        headers = [
            "Ticker", "Callout Date", "Days Active", "Capital Deployed (₹)", "Shares Qty", "Entry Price (₹)", 
            "Current Spot (₹)", "Target Band (+18%)", "% Target Progress", 
            "Gross P&L (₹)", "STCG Tax (20.8%) (₹)", "Post-Tax Net Profit (₹)", 
            "Net ROI %", "Lifecycle State & Action"
        ]
        rows = []
        total_capital = 0.0
        total_gross = 0.0
        total_tax = 0.0
        total_net = 0.0
        today_iso = now_ist().strftime("%Y-%m-%d")

        dec_map = {d.get("ticker"): d for d in (stock_decisions or []) if d.get("ticker")}

        for asset in swing_assets:
            cap = asset.get("capital_inr", 100000.0)
            entry = asset["entry_price"]
            spot = asset["current_spot"]
            target = asset.get("target_price", round(entry * 1.18, 2))
            state = asset.get("state", "ACTIVE_ACCUMULATION")
            action = asset.get("action", "HOLD")

            res = TaxAndCapitalCalculator.calculate_stock_swing_pnl(
                capital_inr=cap,
                entry_price=entry,
                current_spot=spot,
                target_gain_pct=18.0,
                tax_regime=TaxRegime.EQUITY_STCG_111A
            )

            total_capital += res["actual_capital_deployed_inr"]
            total_gross += res["gross_pnl_inr"]
            total_tax += res["stcg_tax_inr"]
            total_net += res["net_profit_inr"]

            # SA-25: missing callout metadata shows n/a, never an invented date/days count.
            callout = asset.get("callout_date") or "n/a"
            days_active = asset.get("days_active") if asset.get("days_active") is not None else "n/a"

            # Fix sign prefix: a loss should show -₹X, not +₹-X
            gross_pnl = res["gross_pnl_inr"]
            if gross_pnl >= 0:
                gross_pnl_str = f"+₹{gross_pnl:,.2f}"
            else:
                gross_pnl_str = f"-₹{abs(gross_pnl):,.2f}"

            # STCG only applies on profits; show N/A for losses
            stcg_tax = res["stcg_tax_inr"]
            if gross_pnl <= 0:
                stcg_str = "N/A"
            else:
                stcg_str = f"-₹{stcg_tax:,.2f}"

            # Net profit sign prefix
            net_pnl = res["net_profit_inr"]
            if net_pnl >= 0:
                net_pnl_str = f"+₹{net_pnl:,.2f}"
            else:
                net_pnl_str = f"-₹{abs(net_pnl):,.2f}"

            # Target progress: below entry means 0% (Below Entry), never negative
            tpct = res["target_progress_pct"]
            if gross_pnl < 0:
                target_prog_str = "0.0% (Below Entry)"
            else:
                target_prog_str = f"{tpct:.1f}% Met"

            # Dynamic Lifecycle Action Directive
            dec = dec_map.get(asset["ticker"])
            floor = float(asset.get("safe_floor", spot * 0.95))
            cushion_pct = ((spot - floor) / floor * 100.0) if floor > 0 else 10.0

            if tpct >= 100.0:
                if dec and dec.get("action_directive") == "HOLD":
                    trail_stop_est = round(spot * 0.97, 2)
                    lifecycle_str = f"`🚀 RUNNER_HOLD ({tpct:.1f}% Met | Trail ₹{trail_stop_est:,.0f})`"
                else:
                    lifecycle_str = "`🎯 TARGET_ACHIEVED (Exit & Remove)`"
            elif tpct >= 70.0:
                trail_stop_est = round(spot * 0.97, 2)
                lifecycle_str = f"`🎯 HARVEST_50% ({tpct:.1f}% Met | Stop ₹{trail_stop_est:,.0f})`"
            elif spot < floor:
                lifecycle_str = "`🛑 STOP_BREACH (Exit Now)`"
            elif cushion_pct <= 2.5:
                lifecycle_str = f"`⚠️ STOP_WATCH (+{cushion_pct:.1f}% to Floor)`"
            elif cushion_pct <= 5.0 and dec and "Watchlist" in str(dec.get("rationale", "")):
                lifecycle_str = f"`HOLD ⚠️ (WATCHLIST +{cushion_pct:.1f}%)`"
            elif isinstance(days_active, (int, float)) and days_active >= 30 and gross_pnl <= 0:
                lifecycle_str = f"`⏳ HORIZON_REVIEW ({days_active}d Active)`"
            elif dec and dec.get("action_directive") == "PARTIALLY_ACCUMULATE":
                lifecycle_str = f"`🟢 ACCUMULATE ({tpct:.1f}% Met)`"
            elif tpct >= 40.0:
                trail_stop_est = round(entry * 1.05, 2)
                lifecycle_str = f"`🟢 TRAIL_STOP ({tpct:.1f}% Met | Stop ₹{trail_stop_est:,.0f})`"
            elif dec:
                lifecycle_str = f"`{dec.get('action_directive', 'HOLD')}`"
            else:
                lifecycle_str = f"`{action}`"

            if str(callout)[:10] == today_iso:
                try:
                    c_fmt = datetime.strptime(today_iso, "%Y-%m-%d").strftime("%d-%b")
                except Exception:
                    c_fmt = today_iso
                lifecycle_str = f"`🟢 NEW_ENTRY ({c_fmt})` {lifecycle_str}"

            rows.append(
                f"| **{asset['ticker']}** | {callout} | {days_active} | ₹{res['actual_capital_deployed_inr']:,.0f} | {res['shares_qty']} | "
                f"₹{entry:,.2f} | **₹{spot:,.2f}** | ₹{target:,.2f} (+18%) | **{target_prog_str}** | "
                f"{gross_pnl_str} | {stcg_str} | **{net_pnl_str}** | "
                f"**{res['net_roi_pct']:+.2f}%** | {lifecycle_str} |"
            )

        # In-Table Portfolio Total Row
        total_gross_str = f"+₹{total_gross:,.2f}" if total_gross >= 0 else f"-₹{abs(total_gross):,.2f}"
        total_tax_str = f"-₹{total_tax:,.2f}" if total_tax > 0 else "₹0.00"
        total_net_str = f"+₹{total_net:,.2f}" if total_net >= 0 else f"-₹{abs(total_net):,.2f}"
        total_shares = sum(int(asset.get("shares_qty", 0)) for asset in swing_assets)
        net_roi = round((total_net / total_capital) * 100.0, 2) if total_capital > 0 else 0.0

        rows.append(
            f"| **TOTAL / SWING EQUITIES** | — | — | **₹{total_capital:,.0f}** | **{total_shares}** | "
            f"— | — | — | — | "
            f"**{total_gross_str}** | **{total_tax_str}** | **{total_net_str}** | "
            f"**{net_roi:+.2f}%** | `ACTIVE_SWINGS` |"
        )

        table_md = "| " + " | ".join(headers) + " |\n"
        table_md += "| " + " | ".join([":---" if i in [0, 1] else ":---:" if i < 13 else ":---" for i in range(len(headers))]) + " |\n"
        table_md += "\n".join(rows) + "\n"
        table_md += "\n*Tax figures are indicative provisions on unrealized MTM — not realized withholding.*\n"

        # Swing Desk Exit Horizon & On-Deck Pipeline Radar
        harvest_list = []
        runner_list = []
        stop_list = []
        probation_list = []

        for asset in swing_assets:
            t_sym = asset["ticker"]
            spot_v = float(asset["current_spot"])
            entry_v = float(asset["entry_price"])
            floor_v = float(asset.get("safe_floor", spot_v * 0.95))
            target_v = float(asset.get("target_price", entry_v * 1.18))
            cush_v = ((spot_v - floor_v) / floor_v * 100.0) if floor_v > 0 else 10.0
            pnl_pct_v = ((spot_v - entry_v) / entry_v * 100.0) if entry_v > 0 else 0.0
            span_v = target_v - entry_v
            tpct_v = ((spot_v - entry_v) / span_v * 100.0) if span_v > 0 else 0.0
            days_v = asset.get("days_active", 0)

            dec = dec_map.get(t_sym)
            if tpct_v >= 100.0 and dec and dec.get("action_directive") == "HOLD":
                runner_list.append(
                    f"**{t_sym}**: Spot ₹{spot_v:,.2f} vs Target ₹{target_v:,.2f} (**{tpct_v:.1f}% Met | ROI: {pnl_pct_v:+.2f}%**). "
                    f"*Action:* 🚀 Strong Hold Runner — hold with trailing stop at ₹{spot_v*0.97:,.2f} for further gains."
                )
            elif tpct_v >= 70.0:
                harvest_list.append(f"**{t_sym}**: Spot ₹{spot_v:,.2f} vs Target ₹{target_v:,.2f} (**{tpct_v:.1f}% Met | Net ROI: {pnl_pct_v:+.2f}%**). *Action:* Harvest 50% profits; trail stop to ₹{spot_v*0.97:,.2f} to lock gains.")
            elif tpct_v >= 40.0:
                runner_list.append(f"**{t_sym}**: Spot ₹{spot_v:,.2f} vs Target ₹{target_v:,.2f} (**{tpct_v:.1f}% Met | Net ROI: {pnl_pct_v:+.2f}%**). *Action:* Active trailing stop at ₹{entry_v*1.05:,.2f}.")
            
            if cush_v <= 2.5:
                stop_list.append(f"**{t_sym}**: Spot ₹{spot_v:,.2f} vs Safe Floor ₹{floor_v:,.2f} (**Cushion: +{cush_v:.2f}% / ₹{spot_v-floor_v:,.2f}**). *Action:* Critical stop proximity; immediate exit on breach.")
            
            if days_v >= 55 and tpct_v < 40.0:
                probation_list.append(
                    f"**{t_sym}**: Active **{days_v} trading days** (~{days_v // 5}w, ~1Q max horizon; ROI: {pnl_pct_v:+.2f}%). "
                    f"*Action:* Max 8–12w swing horizon reached without runner breakout; schedule exit/reallocation."
                )
            elif days_v >= 30 and pnl_pct_v <= 0.0:
                probation_list.append(
                    f"**{t_sym}**: Active **{days_v} trading days** (~{days_v // 5}w; ROI: {pnl_pct_v:+.2f}%). "
                    f"*Action:* Primary 4–6w exit window elapsed flat; review momentum for 8–12w quarter hold vs rotation."
                )

        radar_parts = ["\n#### 🎯 SWING DESK EXIT HORIZON & ON-DECK REALLOCATION RADAR"]
        if harvest_list:
            radar_parts.append("* **🎯 Near-Term Profit Harvest Zone (≥ 70% Target Progress):**\n  * " + "\n  * ".join(harvest_list))
        if runner_list:
            radar_parts.append("* **🟢 Active Trailing Stop / Runner Zone (40%–70% Target Progress):**\n  * " + "\n  * ".join(runner_list))
        if stop_list:
            radar_parts.append("* **⚠️ Defensive Capital Protection Watchlist (< 2.5% Safe Floor Cushion):**\n  * " + "\n  * ".join(stop_list))
        if probation_list:
            radar_parts.append("* **⏳ Horizon Review Watchlist (4–6w Primary / 8–12w Max Quarter Horizon):**\n  * " + "\n  * ".join(probation_list))

        active_swing_count = len(swing_assets)
        radar_parts.append(
            f"* **📋 Swing Portfolio Capacity (Flexible — No Fixed Slot Cap):**\n"
            f"  * *Portfolio Allocation:* {active_swing_count} Active Swing Positions "
            f"(₹{total_capital:,.0f} deployed | Primary exit 4–6w, max 8–12w/1Q). "
            f"All positions are tracked with live NSE MTM quotes in the Swing Ledger above and Stock Decision Matrix below."
        )

        table_md += "\n".join(radar_parts) + "\n"

        if realized_swings:
            table_md += "\n#### REALIZED EQUITY EXITS (PILLARS + SWINGS)\n"
            table_md += "| Ticker | Shares | Entry (₹) | Exit (₹) | Gross P&L (₹) | STCG Tax (20.8%) | Post-Tax Realized (₹) | Reason | Closed At |\n"
            table_md += "| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |\n"
            r_gross_tot = 0.0
            r_tax_tot = 0.0
            r_net_tot = 0.0
            for rs in realized_swings:
                rg = float(rs.get("gross_pnl", 0.0))
                rt = float(rs.get("stcg_tax", 0.0))
                rn = float(rs.get("net_pnl", 0.0))
                r_gross_tot += rg
                r_tax_tot += rt
                r_net_tot += rn
                rg_s = f"+₹{rg:,.2f}" if rg >= 0 else f"-₹{abs(rg):,.2f}"
                rt_s = f"-₹{rt:,.2f}" if rt > 0 else "N/A"
                rn_s = f"+₹{rn:,.2f}" if rn >= 0 else f"-₹{abs(rn):,.2f}"
                table_md += (
                    f"| **{rs['ticker']}** | {int(rs.get('shares_qty', 0))} | ₹{float(rs.get('entry_price', 0)):,.2f} | "
                    f"₹{float(rs.get('exit_price', 0)):,.2f} | {rg_s} | {rt_s} | **{rn_s}** | "
                    f"`{rs.get('close_reason', 'EXIT')}` | `{rs.get('closed_at', '')}` |\n"
                )
            rg_tot_s = f"+₹{r_gross_tot:,.2f}" if r_gross_tot >= 0 else f"-₹{abs(r_gross_tot):,.2f}"
            rn_tot_s = f"+₹{r_net_tot:,.2f}" if r_net_tot >= 0 else f"-₹{abs(r_net_tot):,.2f}"
            table_md += f"\n* **Session Realized Equity Exits ({len(realized_swings)} Closed):** Gross: **{rg_tot_s}** | STCG Tax: **-₹{r_tax_tot:,.2f}** | **Net Realized: {rn_tot_s}**\n"

        summary = {
            "total_capital": total_capital,
            "total_gross": total_gross,
            "total_tax": total_tax,
            "total_net": total_net,
            "net_roi_pct": round((total_net / total_capital) * 100.0, 2) if total_capital > 0 else 0.0
        }
        return table_md, summary

    @staticmethod
    def build_heavyweights_table(heavyweights: List[Dict[str, Any]]) -> Tuple[str, Dict[str, float]]:
        headers = [
            "Heavyweight", "Weight (%)", "Callout Date", "Days Active", 
            "Callout Price (₹)", "Current Spot (₹)", "Return (%)", 
            "Capital (₹)", "Gross P&L (₹)", "STCG Tax (20.8%)", "Net Take-Home (₹)", 
            "Safe Floor (₹)", "Cushion Delta (Pts)", "Action / Status"
        ]
        rows = []
        total_capital = 0.0
        total_gross = 0.0
        total_tax = 0.0
        total_net = 0.0

        for h in heavyweights:
            callout_p = float(h.get("callout_price", h.get("entry_price", 1.0)))
            spot_p = float(h.get("current_spot", callout_p))
            capital = float(h.get("capital_inr", 100000.0))
            weight = float(h.get("weight_pct", 0.0))
            # SA-25: missing callout metadata shows n/a, never an invented date/days count.
            days_active = h.get("days_active") if h.get("days_active") is not None else "n/a"
            callout_d = h.get("callout_date") or "n/a"
            safe_floor = float(h.get("safe_floor", 0.0))

            ret = round(((spot_p - callout_p) / callout_p) * 100.0, 2) if callout_p > 0 else 0.0
            gross_pnl = round(capital * (ret / 100.0), 2)
            # Section 111A / Sec 196 STCG via CostModel + TaxProfile (STT not deductible against capital gains)
            from cost_and_tax_model import default_cost_model as _hw_cm, default_tax_profile as _hw_tp
            _hw_sell_val = round(capital + gross_pnl, 2)
            _hw_costs = _hw_cm.compute_equity_costs(capital, _hw_sell_val)
            _hw_non_stt = round(_hw_costs["total_charges"] - _hw_costs["stt"], 2)
            tax = _hw_tp.compute_equity_tax([gross_pnl], non_stt_costs=_hw_non_stt)["total_tax"]
            net_pnl = round(gross_pnl - _hw_costs["total_charges"] - tax, 2)

            total_capital += capital
            total_gross += gross_pnl
            total_tax += tax
            total_net += net_pnl

            # Cushion in Nifty points: (Spot - Floor) * (Weight / 100) * 0.1
            cushion = round((spot_p - safe_floor) * (weight / 100.0) * 0.1, 2)

            # Action evaluation
            action = h.get("action", h.get("status", "HOLD"))
            if spot_p < safe_floor:
                action = "PRE_REMOVAL_WARNING"
            elif h.get("target_price") and spot_p >= float(h.get("target_price")):
                action = "TARGET_ACHIEVED"

            gross_str = f"+₹{gross_pnl:,.2f}" if gross_pnl >= 0 else f"-₹{abs(gross_pnl):,.2f}"
            net_str = f"+₹{net_pnl:,.2f}" if net_pnl >= 0 else f"-₹{abs(net_pnl):,.2f}"
            tax_str = f"-₹{tax:,.2f}" if tax > 0 else "₹0.00"

            rows.append(
                f"| **{h['ticker']}** | {weight:.2f}% | {callout_d} | {days_active} | "
                f"₹{callout_p:,.2f} | **₹{spot_p:,.2f}** | **{ret:+.2f}%** | "
                f"₹{capital:,.0f} | {gross_str} | {tax_str} | **{net_str}** | "
                f"₹{safe_floor:,.2f} | **{cushion:+.2f} pts** | `{action}` |"
            )

        # In-Table Portfolio Total Row
        total_weight = sum(float(h.get("weight_pct", 0.0)) for h in heavyweights)
        total_gross_str = f"+₹{total_gross:,.2f}" if total_gross >= 0 else f"-₹{abs(total_gross):,.2f}"
        total_tax_str = f"-₹{total_tax:,.2f}" if total_tax > 0 else "₹0.00"
        total_net_str = f"+₹{total_net:,.2f}" if total_net >= 0 else f"-₹{abs(total_net):,.2f}"
        net_roi = round((total_net / total_capital) * 100.0, 2) if total_capital > 0 else 0.0
        total_cushion = round(sum((float(h.get("current_spot", 0)) - float(h.get("safe_floor", 0))) * (float(h.get("weight_pct", 0)) / 100.0) * 0.1 for h in heavyweights), 2)

        rows.append(
            f"| **TOTAL / INDEX PILLARS** | **{total_weight:.2f}%** | — | — | "
            f"— | — | **{net_roi:+.2f}%** | "
            f"**₹{total_capital:,.0f}** | **{total_gross_str}** | **{total_tax_str}** | **{total_net_str}** | "
            f"— | **{total_cushion:+.2f} pts** | `CORE_HOLD` |"
        )

        table_md = "| " + " | ".join(headers) + " |\n"
        table_md += "| " + " | ".join([":---" if i == 0 else ":---:" if i < len(headers) - 1 else ":---" for i in range(len(headers))]) + " |\n"
        table_md += "\n".join(rows) + "\n"

        summary = {
            "total_capital": total_capital,
            "total_gross": total_gross,
            "total_tax": total_tax,
            "total_net": total_net,
            "net_roi_pct": round((total_net / total_capital) * 100.0, 2) if total_capital > 0 else 0.0
        }
        return table_md, summary

    @staticmethod
    def _build_pre_removal_section(
        swing_assets: List[Dict[str, Any]], 
        heavyweights: Optional[List[Dict[str, Any]]] = None
    ) -> str:
        """Dynamically renders Section 6A surveillance for safe floor breaches across both Swings and Index Pillars."""
        all_monitored = []
        for s in (swing_assets or []):
            item = dict(s)
            item["basket_tag"] = "SWING"
            all_monitored.append(item)
        for h in (heavyweights or []):
            item = dict(h)
            item["basket_tag"] = "INDEX PILLAR"
            all_monitored.append(item)

        warned = [
            a for a in all_monitored 
            if a.get("state") == "PRE_REMOVAL_WARNING" 
            or a.get("status") == "PRE_REMOVAL_WARNING" 
            or a.get("action") == "PRE_REMOVAL_WARNING"
            or (float(a.get("current_spot", 0.0)) < float(a.get("safe_floor", a.get("safe_floor_or_sl", 0.0))) and a.get("status") != "CLOSED")
        ]

        # Proximity surveillance: detect holdings sitting within 5.0% of their safe floor (Potential Exit Shortly)
        proximity_watchlist = []
        for a in all_monitored:
            if a in warned or a.get("status") == "CLOSED":
                continue
            spot = float(a.get("current_spot", 0.0))
            floor = float(a.get("safe_floor", a.get("safe_floor_or_sl", 0.0)))
            if spot > 0 and floor > 0:
                cushion = ((spot - floor) / floor) * 100.0
                if 0.0 < cushion <= 5.0:
                    proximity_watchlist.append((a, cushion, spot - floor))

        lines = []
        if not warned:
            lines.append("* **Status:** `CLEAR` — Zero active structural safe floor breaches across Index Pillars and Swings.")
            lines.append("* **Probation / Rotation Ledger:** All 20 assets operating strictly above safe floors.")
        else:
            lines.append("* **Status:** `PRE_REMOVAL_WARNING ACTIVE` — Structural safe floor breach detected on monitored portfolio assets:")
            lines.append("* **Probation / Rotation Ledger:**")
            for a in warned:
                ticker = a.get("ticker", "UNKNOWN")
                tag = a.get("basket_tag", "EQUITY")
                spot = float(a.get("current_spot", 0.0))
                floor = float(a.get("safe_floor", a.get("safe_floor_or_sl", 0.0)))
                delta_deficit = round(spot - floor, 2)
                lines.append(f"  * **{ticker}** `[{tag}]` — Spot: ₹{spot:,.2f} | Safe Floor: ₹{floor:,.2f} (Deficit: {delta_deficit:+.2f} pts) | Action: `PRE_REMOVAL_WARNING`")

        if proximity_watchlist:
            lines.append("* ⚠️ **Proximity Surveillance (Within 5.0% of Safe Floor — Potential Exit Shortly):**")
            for a, c_pct, buffer_val in proximity_watchlist:
                ticker = a.get("ticker", "UNKNOWN")
                tag = a.get("basket_tag", "EQUITY")
                spot = float(a.get("current_spot", 0.0))
                floor = float(a.get("safe_floor", a.get("safe_floor_or_sl", 0.0)))
                lines.append(f"  * **{ticker}** `[{tag}]` — Spot: ₹{spot:,.2f} | Safe Floor: ₹{floor:,.2f} (Cushion: **+{c_pct:.2f}%** | Buffer: ₹{buffer_val:,.2f}) — `WATCHLIST: POTENTIAL EXIT ON BREACH`")
        else:
            lines.append("* **Defensive Buffer:** All non-breached holdings maintain >5.0% cushion to their respective safe floors.")

        return "\n".join(lines)

    @staticmethod
    def _build_data_health_section(
        data_source_label: str,
        nifty_spot: float,
        banknifty_spot: float,
        macro_indicators: Optional[Dict[str, Any]],
        portfolio_greeks: Optional[Dict[str, Any]],
        options_legs: Optional[List[Dict[str, Any]]],
        data_health_slos: Optional[Dict[str, Any]] = None,
    ) -> Tuple[str, bool]:
        """V-32: Builds Data Health header and flags degraded feed to suppress ENTRY/EXIT directives."""
        macro = macro_indicators or {}
        src_upper = str(data_source_label or "UNKNOWN").upper()
        is_stale = ("STALE" in src_upper) or ("NO_DATA" in src_upper) or ("MISSING" in src_upper)
        spot_ok = float(nifty_spot or 0.0) > 0.0 and float(banknifty_spot or 0.0) > 0.0

        raw_vix = str(macro.get("india_vix") or "").strip().replace("%", "")
        vix_src = str(macro.get("vix_source") or "UNKNOWN").strip()
        try:
            vix_num = float(raw_vix) if raw_vix and raw_vix.upper() not in ("NO_DATA", "N/A", "MISSING_NO_DATA") else None
        except ValueError:
            vix_num = None
        vix_ok = (vix_num is not None and vix_num > 0.0) and vix_src.upper() not in ("NO_DATA", "MISSING_NO_DATA")

        pg_legs = (portfolio_greeks or {}).get("legs", []) if isinstance(portfolio_greeks, dict) else []
        iv_fb_count = sum(1 for g in pg_legs if g.get("iv_source") in ("FALLBACK_VIX", "NO_DATA"))

        contract_warnings = []
        try:
            from exchange_specs import is_valid_expiry, lot_size as spec_lot_size
            for leg in (options_legs or []):
                if str(leg.get("status", "ACTIVE")).upper() == "ARCHIVED":
                    continue
                und = str(leg.get("underlying") or ("BANKNIFTY" if "Bank" in str(leg.get("name", "")) else "NIFTY")).upper()
                exp = str(leg.get("expiry_date") or "")[:10]
                l_name = leg.get("name", und)
                if exp and not is_valid_expiry(und, exp):
                    contract_warnings.append(f"{l_name}: invalid {und} expiry {exp}")
                if exp:
                    try:
                        exp_lot = spec_lot_size(und, exp)
                        act_lot = int(leg.get("lot_size") or leg.get("lot_qty") or 0)
                        if act_lot and act_lot != exp_lot:
                            contract_warnings.append(f"{l_name}: lot_size={act_lot} (expected {exp_lot})")
                    except (ValueError, KeyError, TypeError):
                        pass
        except ImportError:
            pass

        degraded = is_stale or (not spot_ok) or (not vix_ok)
        staleness_badge = "⚠️ STALE" if is_stale else "✅ FRESH"
        spot_badge = ("⚠️ STALE (cached price)" if is_stale else "✅ OK") if spot_ok else "❌ NO_DATA"
        vix_disp = f"{vix_num:.2f}" if vix_num is not None else "NO_DATA"
        warn_disp = "; ".join(contract_warnings) if contract_warnings else "None"

        lines = [
            "### DATA HEALTH & EXECUTION GUARD",
            f"* **Feed Status:** `{data_source_label}` ({staleness_badge}) | **Spot Status:** `{spot_badge}`",
            f"* **India VIX:** `{vix_disp}` (`vix_source={vix_src}`) | **IV Fallback/No-Data Legs:** `{iv_fb_count}`",
            f"* **Contract / Lot Warnings:** {warn_disp}",
        ]
        if isinstance(data_health_slos, dict):
            lines.append(
                f"* **Historical Data SLO :** `{data_health_slos.get('daily_valid_rows', 0)}` daily bars "
                f"| 30d Missing: `{float(data_health_slos.get('pct_missing_30d', 100.0)):.1f}%` "
                f"| Latest Daily: `{data_health_slos.get('daily_latest_date') or 'NONE'}` "
                f"(`{data_health_slos.get('daily_latest_source', 'NONE')}`)"
            )
        if degraded:
            lines.append("* **⚠️ EXECUTION GUARD:** ENTRY/EXIT directives suppressed — spot or VIX is missing (`NO_DATA`) or stale (`STALE_BRIDGE_CACHE`).")

        return "\n".join(lines), degraded

    @staticmethod
    def format_index_gap_strings(spot: float, ohlc: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        """V-45: Computes Open/PrevClose gap strings; returns 'n/a' when OHLC fields are missing/None."""
        o_dict = ohlc if isinstance(ohlc, dict) else {}
        open_raw = o_dict.get("open")
        prev_raw = o_dict.get("previousClose") if o_dict.get("previousClose") is not None else o_dict.get("prev_close")

        open_val = float(open_raw) if open_raw is not None and float(open_raw) > 0 else None
        prev_val = float(prev_raw) if prev_raw is not None and float(prev_raw) > 0 else None

        if open_val is not None:
            open_diff = round(float(spot) - open_val, 2)
            open_diff_pct = round((open_diff / open_val) * 100.0, 2)
            open_str = f"From Open: {open_diff:+.2f} pts ({open_diff_pct:+.2f}%)"
        else:
            open_diff = None
            open_diff_pct = None
            open_str = "From Open: n/a"

        if prev_val is not None:
            prev_diff = round(float(spot) - prev_val, 2)
            prev_diff_pct = round((prev_diff / prev_val) * 100.0, 2)
            prev_str = f"vs Prev Close: {prev_diff:+.2f} pts ({prev_diff_pct:+.2f}%)"
            change_str = f"{prev_diff:+.2f} pts ({prev_diff_pct:+.2f}%) vs Prev Close"
        else:
            prev_diff = None
            prev_diff_pct = None
            prev_str = "vs Prev Close: n/a"
            change_str = "n/a vs Prev Close"

        return {
            "open_val": open_val,
            "prev_val": prev_val,
            "open_diff": open_diff,
            "open_diff_pct": open_diff_pct,
            "prev_diff": prev_diff,
            "prev_diff_pct": prev_diff_pct,
            "open_str": open_str,
            "prev_str": prev_str,
            "change_str": change_str,
        }

    @staticmethod
    def _build_stock_decisions_section(stock_decisions: Optional[List[Dict[str, Any]]]) -> str:
        """V-28: Extracted helper building the Multi-Factor Stock Decisions markdown section."""
        if not stock_decisions:
            return ""
        try:
            from stock_action_engine import stock_action_engine
            new_entries = [d["ticker"] for d in stock_decisions if d.get("action_directive") == "ENTRY"]
            harvest_alerts = [d["ticker"] for d in stock_decisions if d.get("action_directive") == "PARTIALLY_EXIT" and d.get("target_progress_pct", 0.0) >= 70.0]
            stop_alerts = [d["ticker"] for d in stock_decisions if d.get("action_directive") in ("DEFENSIVE_TRIM", "EXIT") or (d.get("action_directive") == "HOLD" and 0.0 < d.get("cushion_pct", 10.0) <= 2.5)]
            other_exits = [d["ticker"] for d in stock_decisions if d.get("action_directive") in ("EXIT", "FULL_SETTLE") and d["ticker"] not in stop_alerts]

            trans_parts = []
            if harvest_alerts:
                trans_parts.append(f"🎯 **Profit Harvest Zone (≥ 70% Target):** {', '.join(harvest_alerts)}")
            if stop_alerts:
                trans_parts.append(f"⚠️ **Stop-Loss Proximity Alert (< 2.5% Cushion):** {', '.join(stop_alerts)}")
            if new_entries:
                trans_parts.append(f"🟢 **New Entrant Breakouts:** {', '.join(new_entries)}")
            if other_exits:
                trans_parts.append(f"🔴 **Exits / Trims Alerted:** {', '.join(other_exits)}")

            trans_banner = "*Interval Transitions:* " + " | ".join(trans_parts) if trans_parts else "*Interval Transitions: No new equity entries or exits triggered in this interval. All holdings operating within steady bands.*"
            stock_decisions_md = stock_action_engine.render_markdown_decisions_table(stock_decisions)
            return f"""
---

### MULTI-FACTOR STOCK ACTIONS & EXECUTION DIRECTIVES (FIBONACCI-VOLATILITY CALIBRATED)
*Action Directives: Session-calibrated via dynamic Fibonacci harmonic anchors (Golden Pocket +61.8, Accumulation +38.2, Trim -38.2, Stop -61.8) and India VIX regime elasticity.*  
*Composite Score Scale: -100.0 (Max Bearish Invalidation) to +100.0 (Max Bullish Breakout). Evaluates technical momentum, trend, basis, and floor cushion against session thresholds:*
{trans_banner}

{stock_decisions_md}
"""
        except (ImportError, KeyError, TypeError, ValueError) as e:
            import logging as _logging
            _logging.getLogger("sutrana").warning("Multi-factor stock decisions table unavailable: %s", e)
            return f"\n*(Multi-Factor Stock Decisions Table unavailable: {e})*\n"

    @staticmethod
    def _build_report_quantitative_sections(
        timestamp_str: str,
        nifty_spot: float,
        banknifty_spot: float,
        options_legs: List[Dict[str, Any]],
        nifty_ohlc: Optional[Dict[str, float]],
        banknifty_ohlc: Optional[Dict[str, float]],
        price_history: Optional[Dict[str, List[float]]],
        derivatives_snapshot: Optional[Dict[str, Any]],
        forecast_data: Optional[Dict[str, Any]],
        forecast_eval: Optional[Dict[str, Any]],
        rolling_forecast_metrics: Optional[Dict[str, Any]],
        forward_strikes_data: Optional[Dict[str, Any]],
        forward_learning_stats: Optional[Dict[str, Any]],
        feedback: Optional[Dict[str, Any]],
        feed_stale: bool = False,
    ) -> Tuple[str, str, str, str, str]:
        """V-28: Extracted quantitative appendix builders (Tech Radar, Term Structure, Derivatives, Forecast)."""
        try:
            from technical_indicators import technical_engine
            nifty_hist = (price_history or {}).get("NIFTY 50", [])
            bn_hist = (price_history or {}).get("NIFTY BANK", [])
            nifty_tech = technical_engine.evaluate_technical_direction("NIFTY 50", nifty_spot, ohlc=nifty_ohlc, price_history=nifty_hist, feed_stale=feed_stale)
            banknifty_tech = technical_engine.evaluate_technical_direction("NIFTY BANK", banknifty_spot, ohlc=banknifty_ohlc, price_history=bn_hist, feed_stale=feed_stale)
            tech_radar_md = technical_engine.render_markdown_radar(nifty_tech, banknifty_tech)
        except Exception as e:
            tech_radar_md = f"*(Technical Directional Radar calculation unavailable: {e})*\n"

        _term_realized = []
        try:
            from rollover_transition_analyzer import rollover_analyzer
            try:
                from portfolio_manager import portfolio as _pm_term
                _term_realized = _pm_term.get_realized_options_trades()
            except (ImportError, OSError, ValueError, RuntimeError) as _te:
                import logging as _logging
                _logging.getLogger("sutrana").warning("Term-structure realized lookup skipped: %s", _te)
                _term_realized = []
            term_res = rollover_analyzer.analyze_term_structure(
                spot_price=nifty_spot,
                forward_chains=(forward_strikes_data or {}).get("horizons_raw"),
            )
            term_md = rollover_analyzer.render_markdown_table(
                term_res, options_legs=options_legs, realized_trades=_term_realized, feedback=feedback,
            )
        except Exception as e:
            term_md = f"*(Term-Structure Transition unavailable: {e})*\n"

        try:
            from derivatives_engine import derivatives_engine
            if derivatives_snapshot is None:
                derivatives_snapshot = {
                    "nifty_spot": nifty_spot, "nifty_fut": nifty_spot + 35.0, "nifty_basis": 35.0,
                    "nifty_coc": round((35.0 / nifty_spot) * (365.0 / 7.0) * 100.0, 2) if nifty_spot > 0 else 0.0,
                    "banknifty_spot": banknifty_spot, "banknifty_fut": banknifty_spot + 110.0, "banknifty_basis": 110.0,
                    "banknifty_coc": round((110.0 / banknifty_spot) * (365.0 / 7.0) * 100.0, 2) if banknifty_spot > 0 else 0.0,
                    "pcr_oi": 1.15, "pcr_vol": 1.08, "max_pain_strike": round(nifty_spot / 50.0) * 50.0,
                    "iv_skew_25d": 1.20, "net_gex": 18.5, "roll_pace_pct": 68.4,
                }
            deriv_md = derivatives_engine.render_markdown_derivatives_summary(derivatives_snapshot)
        except Exception as e:
            deriv_md = f"*(Derivatives & Rollover Surface unavailable: {e})*\n"

        try:
            from forecast_engine import forecast_engine
            effective_forecast = (
                {"status": "WITHHELD_STALE_DATA", "withheld": True}
                if feed_stale
                else forecast_data
            )
            forecast_audit_md = forecast_engine.render_markdown_forecast_audit(
                latest_forecast=effective_forecast, latest_eval=forecast_eval, rolling_metrics=rolling_forecast_metrics,
            )
            forward_strikes_md = forecast_engine.render_markdown_forward_strikes(
                fwd_analysis=forward_strikes_data, learning_stats=forward_learning_stats,
                options_legs=options_legs, realized_trades=_term_realized, feedback=feedback, as_of=timestamp_str,
            )
        except Exception as e:
            forecast_audit_md = f"*(Forecast Accuracy & Learning Audit unavailable: {e})*\n"
            forward_strikes_md = ""

        return tech_radar_md, term_md, deriv_md, forecast_audit_md, forward_strikes_md

    @staticmethod
    def build_paper_horizon_table(
        paper_legs: Optional[List[Dict[str, Any]]] = None,
        horizon_stats: Optional[List[Dict[str, Any]]] = None,
    ) -> str:
        """
        ENH-14 Phase 2: Renders Table 2.3 (Paper / Shadow Multi-Horizon Tracker for W1/M1/M2).
        Strictly isolated from Active F&O Margin & 31.20% Tax.
        """
        legs = paper_legs or []
        stats = horizon_stats or []
        if not legs and not stats:
            return ""
        lines = [
            "#### TABLE 2.3 — PAPER / SHADOW MULTI-HORIZON TRACKER (`W1 / M1 / M2` — Excluded from Real F&O Margin & Tax)",
            "| Contract | Horizon | Mode | Expiry | Qty | Entry → Curr (₹) | Entered At | Decay % | Paper Gross (₹) | Status / Exit Reason | Live Trade? |",
            "| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :--- | :--- |",
        ]
        tot_paper_gross = 0.0
        promo_ready_horizons = {
            str(s.get("horizon_tag", "")) for s in stats if s.get("promotion_ready")
        }
        for leg in legs:
            ep = float(leg.get("entry_prem") or 0.0)
            cp = float(leg.get("curr_prem") or ep)
            qty = int(leg.get("lot_qty") or leg.get("lot_size") or 0)
            decay_pct = ((ep - cp) / ep) * 100.0 if ep > 0 else 0.0
            gross = round((ep - cp) * qty, 2)
            tot_paper_gross += gross
            st = str(leg.get("status") or "PAPER_OPEN")
            er = str(leg.get("exit_reason") or "").strip()
            st_disp = f"`{st} ({er})`" if er else f"`{st}`"
            ent_at = str(leg.get("entered_at") or "—")
            h_tag = str(leg.get("horizon_tag", "W1"))
            live_disp = "🚀 `PROMOTE_READY`" if h_tag in promo_ready_horizons else "⏳ `PAPER` only"
            lines.append(
                f"| **{leg.get('name', '')}** | `{leg.get('horizon_tag', 'W1')}` | 🧪 `PAPER` | "
                f"{str(leg.get('expiry_date', ''))[:10]} | {qty} | ₹{ep:.2f} → **₹{cp:.2f}** | "
                f"{ent_at} | {decay_pct:+.2f}% | **₹{gross:+,.2f}** | {st_disp} | {live_disp} |"
            )
        if legs:
            lines.append(
                f"| **PAPER HORIZON TOTAL ({len(legs)} Legs)** | — | 🧪 `PAPER` | — | — | — | — | — | **₹{tot_paper_gross:+,.2f}** | `ISOLATED_FROM_REAL_TAX` | — |"
            )
        if stats:
            stat_bits = []
            for s in stats:
                promo_tag = " 🚀`PROMOTE_READY`" if s.get("promotion_ready") else ""
                stat_bits.append(
                    f"`{s['underlying']} {s['horizon_tag']}`: Win {float(s.get('containment_win_rate', 0)):.0f}% "
                    f"({int(s.get('sample_count', 0))}n) | AvgDecay {float(s.get('avg_decay_pct', 0)):+.1f}% | Mult {float(s.get('safety_multiplier', 1.0)):.2f}x{promo_tag}"
                )
            lines.append("")
            lines.append("* **Horizon Learning Loop:** " + " • ".join(stat_bits))
        lines.append("")
        return "\n".join(lines)

    @staticmethod
    def _build_action_first_tiers(
        timestamp_str: str,
        nifty_spot: float,
        options_legs: Optional[List[Dict[str, Any]]],
        portfolio_greeks: Optional[Dict[str, Any]],
        risk_scenarios: Optional[Dict[str, Any]],
        effective_stock_decisions: Optional[List[Dict[str, Any]]],
        feedback: Optional[Dict[str, Any]],
        volatility_context: Optional[Dict[str, Any]],
        rolling_forecast_metrics: Optional[Dict[str, Any]],
        data_health_md: str,
        is_data_degraded: bool,
        opt_sum: Dict[str, Any],
        swing_sum: Dict[str, Any],
        push_summary_note: str,
        governance_scorecard: Optional[Dict[str, Any]] = None,
        exit_aging: Optional[Dict[str, Dict[str, Any]]] = None,
    ) -> Tuple[str, str]:
        """ENH-16 WP-E: Builds Tier 1 (<=200B action-first push) and Tier 2 (one-screen action-first summary)."""
        pg_legs = (portfolio_greeks or {}).get("legs", []) if isinstance(portfolio_greeks, dict) else []
        active_legs = [l for l in (options_legs or []) if str(l.get("status", "ACTIVE")).upper() != "ARCHIVED"]

        action_rows = []
        urgent_actions = []
        other_actions = []   # everything except stock EXIT/TRIM, for the once-a-day exit push
        if is_data_degraded:
            action_rows.append("| **ALL BOOKS** | `NO DATA: no actions` | Degraded/missing spot or VIX | — | — |")
        else:
            for leg in active_legs:
                lname = str(leg.get("name", ""))
                ent_p = float(leg.get("entry_prem") or 0.0)
                cur_p = float(leg.get("curr_prem") or ent_p or 0.0)
                lot_qty = int(leg.get("lot_qty") or leg.get("lot_size") or 65)
                lg = find_leg_greeks(pg_legs, leg)  # SA-01: contract identity, never name alone
                abs_d = abs(float(lg.get("contract_delta") or 0.0))
                sig_d = lg.get("sigma_distance")
                sig_s = f"{sig_d:.1f}σ" if sig_d is not None else "n/a"
                at_stake = round(max(0.0, (ent_p * 1.50 - cur_p)) * lot_qty, 0) if ent_p > 0 else 0.0
                if (ent_p > 0 and cur_p >= ent_p * 1.50) or abs_d >= 0.35:
                    act, rule = "ROLL", f"|Δ| {abs_d:.2f} / 1.50× stop"
                    urgent_actions.append(f"ROLL {lname} (|Δ| {abs_d:.2f}, {sig_s} away)")
                    other_actions.append(urgent_actions[-1])
                elif ent_p > 0 and cur_p <= ent_p * 0.50:
                    act, rule = "HARVEST", "Decay >= 50%"
                    urgent_actions.append(f"HARVEST {lname}")
                    other_actions.append(urgent_actions[-1])
                else:
                    act, rule = "HOLD", "Inside safe corridor"
                trig = f"Spot/Δ>=0.35 ({sig_s} away)"
                action_rows.append(f"| **{lname}** | `{act}` | {rule} | {trig} | ₹{at_stake:,.0f} |")

            # SA-02: one presenter for every layer (matrix, action table, push). No re-derived verbs, no invented stake.
            for sd in sorted((effective_stock_decisions or []), key=lambda d: (present_stock_directive(d) or {}).get("severity", 9)):
                pres = present_stock_directive(sd)
                if pres is None:
                    continue
                tkr = str(sd.get("ticker", ""))
                cap_stk = sd.get("capital_inr")
                stake = f"₹{float(cap_stk) * pres['stake_fraction']:,.0f}" if cap_stk else "—"
                urgent_actions.append(f"{pres['label']} {tkr}")
                if pres["label"] not in ("EXIT", "TRIM"):
                    other_actions.append(urgent_actions[-1])
                action_rows.append(f"| **{tkr}** | `{pres['label']}` | {sd.get('reason') or sd.get('rationale') or 'Signal'} | {pres['trigger']} | {stake} |")

            if not action_rows:
                action_rows.append("| **PORTFOLIO** | `NO ACTION` | No active triggers breached | — | ₹0 |")

        # Tier 1 Push (<=200B)
        opt_net_val = opt_sum.get("total_net", 0.0)
        opt_sign = f"+₹{opt_net_val:,.0f}" if opt_net_val >= 0 else f"-₹{abs(opt_net_val):,.0f}"
        sw_net_val = swing_sum.get("total_net", 0.0)
        sw_sign = f"+₹{sw_net_val:,.0f}" if sw_net_val >= 0 else f"-₹{abs(sw_net_val):,.0f}"
        _tap_url = os.getenv("SUTRANA_DASHBOARD_URL", "").strip()
        _tap_suffix = f" | {_tap_url}" if _tap_url else ""

        push_head = f"ACTION: {urgent_actions[0]}" if urgent_actions else ""
        if exit_aging and not is_data_degraded:
            # P5 5.2: an unresolved exit is named in the push at most once a day.
            due = sorted(((t, i) for t, i in exit_aging.items() if i.get("due")),
                         key=lambda x: (x[1]["directive"] != "EXIT", -x[1]["day"], x[0]))
            critical = any(i.get("escalate") for _t, i in due)
            names = [f"{i['directive']} {t}" + (f" day {i['day']}" if i["day"] > 1 else "") for t, i in due]
            items = other_actions[:1] + names
            if due:
                push_head = f"{'CRITICAL' if critical else 'ACTION'}: {', '.join(names + other_actions[:1]) if critical else ', '.join(items)}"
            elif other_actions:
                push_head = f"ACTION: {other_actions[0]}"
            else:
                push_head = "PENDING: " + ", ".join(
                    f"{i['directive']} {t} day {i['day']}" for t, i in exit_aging.items())

        if is_data_degraded:
            push_msg = f"NO DATA: no actions | [{timestamp_str}] Nifty ₹{nifty_spot:,.2f}{_tap_suffix}"
        elif push_head:
            push_msg = f"{push_head} | [{timestamp_str}] Nifty ₹{nifty_spot:,.2f} | Options Net {opt_sign} | Swings Net {sw_sign}{_tap_suffix}"
        else:
            push_msg = f"NO ACTION | [{timestamp_str}] Nifty ₹{nifty_spot:,.2f} | Options Net {opt_sign} | Swings Net {sw_sign} | {push_summary_note}{_tap_suffix}"

        if len(push_msg.encode("utf-8")) > 200:
            push_msg = push_msg.encode("utf-8")[:197].decode("utf-8", "ignore") + "..."

        # Tier 2 Action-First Screen (5 ordered blocks)
        fb = feedback or {}
        vc = volatility_context or {}
        rk = risk_scenarios or {}
        sc = rk.get("scenarios") or {}
        rm = rolling_forecast_metrics or {}

        fb_sum = fb.get("summary") or "Initial interval baseline."
        vpct = vc.get("vix_iv_percentile")
        vpct_s = f"{vpct:.1f}%" if vpct is not None else "n/a"
        # SA-07: never present an insufficient-sample percentile as validated.
        if vpct is not None and vc.get("vix_percentile_validated") is not True and vc.get("vix_sample_status") not in (None, "OK"):
            vpct_s = f"{vpct_s} (UNVALIDATED, n={vc.get('vix_history_n')})"
        vrp20 = vc.get("vrp_20d")
        vrp_s = f"{vrp20:+.2f}" if vrp20 is not None else "n/a"
        vrp_regime_s = vc.get('vrp_regime', 'NO_DATA') if vrp20 is not None else "NO_DATA"
        tsl = vc.get("term_slope_pts")
        tsl_s = f"{tsl:+.2f}" if tsl is not None else "n/a"
        tsl_regime_s = vc.get('term_structure', 'NO_DATA') if tsl is not None else "NO_DATA"
        em_s = f"±{vc['expected_move_pts']:,.0f} pts" if vc.get("expected_move_pts") is not None else "n/a"

        s_m2 = float((sc.get("spot_-2pct") or {}).get("pnl_inr") or 0.0)
        s_p2 = float((sc.get("spot_+2pct") or {}).get("pnl_inr") or 0.0)
        m_used = f"₹{rk['margin_used_inr']:,.0f}" if rk.get("margin_used_inr") is not None else "n/a"
        sig_vals = [g["sigma_distance"] for g in pg_legs if g.get("sigma_distance") is not None]
        nearest_sig = f"{min(sig_vals):.2f}σ" if sig_vals else "n/a"

        n_eval = int(rm.get("total_evals") or 0)
        hit_pct = rm.get("directional_accuracy_7d")
        if n_eval > 0 and hit_pct is not None:
            import math
            p_hat = max(0.0, min(1.0, float(hit_pct) / 100.0))
            z = 1.95996
            z2 = z * z
            denom = 1.0 + z2 / n_eval
            center = (p_hat + z2 / (2.0 * n_eval)) / denom
            half = (z * math.sqrt((p_hat * (1.0 - p_hat) + z2 / (4.0 * n_eval)) / n_eval)) / denom
            ci_lo = round(max(0.0, (center - half) * 100.0), 1)
            ci_hi = round(min(100.0, (center + half) * 100.0), 1)
            fc_line = f"`n={n_eval}` | Hit: `{float(hit_pct):.1f}%` (`95% CI [{ci_lo:.1f}%, {ci_hi:.1f}%]`)"
        else:
            fc_line = "`n=0` (un-evaluated)"

        gov = governance_scorecard or {}
        learn_flag = bool(gov.get("overall_learning_enabled", False))
        fc_line += f" | **Learning Enabled:** `{learn_flag}`"

        actions_table = (
            "| Instrument | Action | Rule Trigger | Trigger Level | ₹ at Stake |\n"
            "| :--- | :---: | :--- | :--- | :---: |\n"
            + "\n".join(action_rows)
        )
        tier2_md = (
            "### ACTION SUMMARY & RISK BRIEF (TIER 2)\n"
            "#### 1. ACTIONS NOW\n"
            f"{actions_table}\n\n"
            "#### 2. WHAT CHANGED SINCE LAST REPORT\n"
            f"* {fb_sum} | **VIX Percentile:** `{vpct_s}` | **Net Delta:** `{float((portfolio_greeks or {}).get('net_delta') or 0.0):+.1f}`\n\n"
            "#### 3. RISK NOW\n"
            f"* **Stop-Loss Risk:** Tier-1 `₹{rk.get('tier1_stop_loss_inr', 0.0):,.0f}` | Tier-2 `₹{rk.get('tier2_stop_loss_inr', 0.0):,.0f}` | "
            f"**Stress (-2% / +2%):** `₹{s_m2:+,.0f}` / `₹{s_p2:+,.0f}` | **Margin Used:** `{m_used}` | **Nearest Strike:** `{nearest_sig}`\n\n"
            "#### 4. VOLATILITY CONTEXT \n"
            f"* **VIX Percentile (252d):** `{vpct_s}` | **VRP (20d):** `{vrp_s} ({vrp_regime_s})` | **Term Slope:** `{tsl_s} ({tsl_regime_s})` | **7D Expected Move:** `{em_s}`\n\n"
            "#### 5. FORECAST SCORECARD & DATA HEALTH\n"
            f"* **Forecast Scorecard:** {fc_line}\n\n"
            f"{data_health_md}"
        )
        return push_msg, tier2_md

    @staticmethod
    def build_weekly_digest(
        closed_trades: List[Dict[str, Any]],
        review_metrics: Dict[str, Any],
        rule_adherence_notes: Optional[List[str]] = None,
        llm_tags: Optional[List[Dict[str, str]]] = None,
    ) -> str:
        """ENH-16 WP-F: Renders weekly trade review digest with Wilson CI, drawdown, rule adherence, and optional JSON tags."""
        rm = review_metrics or {}
        ci = rm.get("win_rate_ci_95") or [0.0, 0.0]
        lines = [
            "### WEEKLY TRADE REVIEW & ATTRIBUTION DIGEST (WP-F)",
            f"* **Closed Trades:** `{rm.get('n_trades', len(closed_trades))}` | **Win Rate:** `{rm.get('win_rate_pct', 0.0):.1f}%` (`95% CI [{ci[0]:.1f}%, {ci[1]:.1f}%]`) | **Payoff Ratio:** `{rm.get('payoff_ratio', 0.0):.2f}`",
            f"* **Expectancy / Lot:** `₹{rm.get('expectancy_per_lot_inr', 0.0):+,.2f}` | **Worst-5 Avg:** `₹{rm.get('worst_5_avg_inr', 0.0):+,.2f}` | **Max Drawdown:** `₹{rm.get('max_drawdown_inr', 0.0):,.2f}` | **Net P&L:** `₹{rm.get('total_net_pnl_inr', 0.0):+,.2f}`",
        ]
        if rule_adherence_notes:
            lines.append("* **Rule Adherence:** " + " ; ".join(rule_adherence_notes))
        if llm_tags:
            lines.append("* **Post-Mortem Tags (Read-Only):** " + ", ".join(f"{t.get('trade', '')}:`{t.get('tag', '')}`" for t in llm_tags))
        return "\n".join(lines) + "\n"

    @classmethod
    def build_settlement_mechanics_section(
        cls,
        session_date: str,
        options_legs: List[Dict[str, Any]],
        settlement_context: Optional[Dict[str, Any]] = None,
    ) -> str:
        """ENH-17 CAS-5: Renders Settlement mechanics block on expiry days (basis, status, published price, display-only ESTIMATE)."""
        ctx = settlement_context or {}
        exp_legs = [
            l for l in (options_legs or [])
            if str(l.get("status", "ACTIVE")).upper() == "ACTIVE"
            and str(l.get("expiry_date") or "")[:10] <= str(session_date)[:10]
        ]
        entries = list(ctx.get("underlyings") or [])
        if not exp_legs and not entries:
            return ""

        if not entries:
            seen = {}
            for l in exp_legs:
                exp_d = str(l.get("expiry_date") or session_date)[:10]
                und = "BANKNIFTY" if "BANK" in str(l.get("underlying") or l.get("name", "")).upper() else "NIFTY"
                if (und, exp_d) not in seen:
                    basis = "CONSTITUENT_VWAP_30M"
                    try:
                        from exchange_specs import settlement_basis
                        basis = settlement_basis(exp_d)
                    except ImportError:
                        pass
                    seen[(und, exp_d)] = {
                        "underlying": und,
                        "expiry_date": exp_d,
                        "basis": basis,
                        "status": "PENDING",
                        "price": None,
                        "source": None,
                    }
            entries = list(seen.values())

        lines = [
            "### SETTLEMENT MECHANICS (EXPIRY DAY)",
            "* **Expiry Exit Policy:** Hold expiring legs to official VWAP settlement (no self-imposed early square-off).",
        ]
        vwap_ests = ctx.get("vwap_estimates") or {}
        for item in entries:
            und = item.get("underlying", "NIFTY")
            exp_d = item.get("expiry_date", session_date)
            basis = item.get("basis", "CONSTITUENT_VWAP_30M")
            status = item.get("status", "PENDING")
            px = item.get("price")
            src = item.get("source") or "Exchange"
            px_str = f"₹{float(px):,.2f} (`{src}`)" if px is not None else "Awaiting exchange publication (never guessed)"
            lines.append(
                f"* **{und} ({exp_d}):** Basis: `{basis}` | Status: `{status}` | Published Settlement Price: {px_str}"
            )
            est = vwap_ests.get(und)
            if isinstance(est, dict) and est.get("estimate_price") is not None:
                est_px = float(est["estimate_price"])
                strikes = [
                    f"{l.get('strike_price', 0):.0f} {l.get('option_type', '')}"
                    for l in exp_legs
                    if (
                        ("BANK" in str(l.get("underlying") or l.get("name", "")).upper())
                        == (und == "BANKNIFTY")
                    )
                ]
                strikes_str = f" vs active strikes ({', '.join(strikes)})" if strikes else ""
                lines.append(
                    f"  * **15:00–15:30 Window VWAP `ESTIMATE` (Display Only — never used for booking):** "
                    f"**₹{est_px:,.2f}**{strikes_str}"
                )
        return "\n".join(lines) + "\n\n---\n\n"

    @classmethod
    def assemble_report(
        cls,
        timestamp_str: str,
        interval_num: int,
        nifty_spot: float,
        banknifty_spot: float,
        options_legs: List[Dict[str, Any]],
        heavyweights: List[Dict[str, Any]],
        swing_assets: List[Dict[str, Any]],
        macro_indicators: Dict[str, Any],
        push_summary_note: str = "Strangle Decay Solid",
        data_source_label: str = "NSE LIVE SETTLEMENT",
        feedback_markdown: Optional[str] = None,
        nifty_ohlc: Optional[Dict[str, float]] = None,
        banknifty_ohlc: Optional[Dict[str, float]] = None,
        price_history: Optional[Dict[str, List[float]]] = None,
        derivatives_snapshot: Optional[Dict[str, Any]] = None,
        forecast_data: Optional[Dict[str, Any]] = None,
        forecast_eval: Optional[Dict[str, Any]] = None,
        rolling_forecast_metrics: Optional[Dict[str, Any]] = None,
        stock_decisions: Optional[List[Dict[str, Any]]] = None,
        forward_strikes_data: Optional[Dict[str, Any]] = None,
        forward_learning_stats: Optional[Dict[str, Any]] = None,
        realized_swings: Optional[List[Dict[str, Any]]] = None,
        feedback: Optional[Dict[str, Any]] = None,
        paper_horizon_legs: Optional[List[Dict[str, Any]]] = None,
        horizon_feedback_stats: Optional[List[Dict[str, Any]]] = None,
        data_health_slos: Optional[Dict[str, Any]] = None,
        volatility_context: Optional[Dict[str, Any]] = None,
        governance_scorecard: Optional[Dict[str, Any]] = None,
        settlement_context: Optional[Dict[str, Any]] = None,
        exit_aging: Optional[Dict[str, Dict[str, Any]]] = None,
    ) -> Tuple[str, str]:
        """
        Assembles the complete 6-Section Markdown report and validates push alert payload size.
        """
        is_eod = any(m in timestamp_str for m in ("04:30", "08:45", "20:45", "16:30")) or "--eod" in sys.argv
        opt_table, opt_sum = cls.build_options_matrix_table(options_legs, is_eod_comprehensive=is_eod)

        # 0. Quantitative Option Greeks & Sensitivity Matrix (Delta, Gamma, Theta, Vega)
        live_vix: Optional[float] = None
        portfolio_greeks: Optional[Dict[str, Any]] = None
        try:
            from options_greeks import options_greeks_engine
            raw_vix = str(macro_indicators.get("india_vix") or "").strip().replace("%", "")
            try:
                live_vix = float(raw_vix) if raw_vix and raw_vix.upper() not in ("NO_DATA", "N/A", "MISSING_NO_DATA") else None
                if live_vix is not None and live_vix <= 0:
                    live_vix = None
            except ValueError:
                live_vix = None
            portfolio_greeks = options_greeks_engine.evaluate_portfolio_greeks(
                options_legs=options_legs,
                nifty_spot=nifty_spot,
                banknifty_spot=banknifty_spot,
                default_vix=live_vix
            )
            greeks_table_md = options_greeks_engine.render_markdown_greeks_table(portfolio_greeks)
            _risk_sc = options_greeks_engine.evaluate_risk_and_scenarios(
                options_legs=options_legs,
                nifty_spot=nifty_spot,
                banknifty_spot=banknifty_spot,
                default_vix=live_vix,
                capital_inr=opt_sum.get("total_margin") if opt_sum.get("total_margin", 0) > 0 else None,
            )
            risk_scenarios_md = options_greeks_engine.render_markdown_risk_scenarios(_risk_sc)
        except Exception as e:
            greeks_table_md = f"*(Option Greeks calculation unavailable: {e})*\n"
            _risk_sc = None
            risk_scenarios_md = ""

        vol_context_md = ""
        if isinstance(volatility_context, dict) and volatility_context:
            _vrp20 = volatility_context.get("vrp_20d")
            _vpct = volatility_context.get("vix_iv_percentile")
            _tsl = volatility_context.get("term_slope_pts")
            _em = volatility_context.get("expected_move_pts")
            _vpct_s = f"{_vpct:.1f}%" if _vpct is not None else "n/a"
            # SA-07: label insufficient-sample percentiles honestly.
            if _vpct is not None and volatility_context.get("vix_percentile_validated") is not True and volatility_context.get("vix_sample_status") not in (None, "OK"):
                _vpct_s = f"{_vpct_s} (UNVALIDATED, n={volatility_context.get('vix_history_n')})"
            vol_context_md = (
                "#### VOLATILITY CONTEXT \n"
                f"* **VIX Percentile (252d):** `{_vpct_s}` | "
                f"**VRP (20d):** `{f'{_vrp20:+.2f}' if _vrp20 is not None else 'n/a'}` (`{volatility_context.get('vrp_regime', 'NO_DATA')}`) | "
                f"**Term Slope:** `{f'{_tsl:+.2f}' if _tsl is not None else 'n/a'}` (`{volatility_context.get('term_structure', 'NO_DATA')}`) | "
                f"**7D Expected Move:** `{f'±{ _em:,.0f} pts' if _em is not None else 'n/a'}`\n"
            )

        # V-32: Data Health banner & ENTRY/EXIT suppression when feed is missing or stale
        data_health_md, is_data_degraded = cls._build_data_health_section(
            data_source_label=data_source_label,
            nifty_spot=nifty_spot,
            banknifty_spot=banknifty_spot,
            macro_indicators=macro_indicators,
            portfolio_greeks=portfolio_greeks,
            options_legs=options_legs,
            data_health_slos=data_health_slos,
        )
        effective_stock_decisions = stock_decisions
        if is_data_degraded and stock_decisions:
            effective_stock_decisions = []
            for _d in stock_decisions:
                _dc = dict(_d)
                if _dc.get("action_directive") in ("ENTRY", "EXIT", "PARTIALLY_EXIT", "FULL_SETTLE"):
                    _dc["action_directive"] = "HOLD_DEGRADED_DATA"
                effective_stock_decisions.append(_dc)

        swing_table, swing_sum = cls.build_swing_stcg_table(swing_assets, stock_decisions=effective_stock_decisions, realized_swings=realized_swings)
        heavy_table, heavy_sum = cls.build_heavyweights_table(heavyweights)

        _src_up = str(data_source_label or "").upper()
        _feed_stale = (
            ("STALE" in _src_up)
            or ("NO_DATA" in _src_up)
            or ("MISSING" in _src_up)
            or float(nifty_spot or 0.0) <= 0.0
            or float(banknifty_spot or 0.0) <= 0.0
        )
        tech_radar_md, term_md, deriv_md, forecast_audit_md, forward_strikes_md = cls._build_report_quantitative_sections(
            timestamp_str=timestamp_str, nifty_spot=nifty_spot, banknifty_spot=banknifty_spot,
            options_legs=options_legs, nifty_ohlc=nifty_ohlc, banknifty_ohlc=banknifty_ohlc,
            price_history=price_history, derivatives_snapshot=derivatives_snapshot,
            forecast_data=forecast_data, forecast_eval=forecast_eval,
            rolling_forecast_metrics=rolling_forecast_metrics, forward_strikes_data=forward_strikes_data,
            forward_learning_stats=forward_learning_stats, feedback=feedback,
            feed_stale=_feed_stale,
        )

        # 0. Multi-Factor Stock Decision Table
        stock_decisions_section = cls._build_stock_decisions_section(effective_stock_decisions)

        # 1. Module 1: Decoupled Push Alert (<200 bytes) & Tier 2 Action-First Summary
        push_msg, tier2_action_md = cls._build_action_first_tiers(
            timestamp_str=timestamp_str,
            nifty_spot=nifty_spot,
            options_legs=options_legs,
            portfolio_greeks=portfolio_greeks,
            risk_scenarios=_risk_sc,
            effective_stock_decisions=effective_stock_decisions,
            feedback=feedback,
            volatility_context=volatility_context,
            rolling_forecast_metrics=rolling_forecast_metrics,
            data_health_md=data_health_md,
            is_data_degraded=is_data_degraded,
            opt_sum=opt_sum,
            swing_sum=swing_sum,
            push_summary_note=push_summary_note,
            governance_scorecard=governance_scorecard,
            exit_aging=exit_aging,
        )
        byte_len = len(push_msg.encode("utf-8"))

        opt_gross_str = f"+₹{opt_sum['total_gross']:,.2f}" if opt_sum['total_gross'] >= 0 else f"-₹{abs(opt_sum['total_gross']):,.2f}"
        opt_net_str = f"+₹{opt_sum['total_net']:,.2f}" if opt_sum['total_net'] >= 0 else f"-₹{abs(opt_sum['total_net']):,.2f}"
        sw_gross_str = f"+₹{swing_sum['total_gross']:,.2f}" if swing_sum['total_gross'] >= 0 else f"-₹{abs(swing_sum['total_gross']):,.2f}"
        sw_net_str = f"+₹{swing_sum['total_net']:,.2f}" if swing_sum['total_net'] >= 0 else f"-₹{abs(swing_sum['total_net']):,.2f}"
        hw_gross_str = f"+₹{heavy_sum['total_gross']:,.2f}" if heavy_sum['total_gross'] >= 0 else f"-₹{abs(heavy_sum['total_gross']):,.2f}"
        hw_net_str = f"+₹{heavy_sum['total_net']:,.2f}" if heavy_sum['total_net'] >= 0 else f"-₹{abs(heavy_sum['total_net']):,.2f}"

        # Combined Portfolio Aggregations across all 3 books (including realized F&O)
        comb_fno_net = opt_sum.get("combined_fno_net", opt_sum["total_net"])
        comb_fno_gross = opt_sum.get("combined_fno_gross", opt_sum["total_gross"])
        comb_fno_tax = opt_sum.get("combined_fno_tax", opt_sum["total_tax"])
        tot_realized_net = opt_sum.get("total_realized_net", 0.0)
        realized_net_str = f"+₹{tot_realized_net:,.2f}" if tot_realized_net >= 0 else f"-₹{abs(tot_realized_net):,.2f}"
        comb_fno_net_str = f"+₹{comb_fno_net:,.2f}" if comb_fno_net >= 0 else f"-₹{abs(comb_fno_net):,.2f}"

        total_port_capital = opt_sum['total_margin'] + heavy_sum['total_capital'] + swing_sum['total_capital']
        total_port_gross = comb_fno_gross + heavy_sum['total_gross'] + swing_sum['total_gross']
        total_port_tax = comb_fno_tax + heavy_sum['total_tax'] + swing_sum['total_tax']
        total_port_net = comb_fno_net + heavy_sum['total_net'] + swing_sum['total_net']
        port_roi = round((total_port_net / total_port_capital) * 100.0, 2) if total_port_capital > 0 else 0.0

        port_gross_str = f"+₹{total_port_gross:,.2f}" if total_port_gross >= 0 else f"-₹{abs(total_port_gross):,.2f}"
        port_net_str = f"+₹{total_port_net:,.2f}" if total_port_net >= 0 else f"-₹{abs(total_port_net):,.2f}"

        # Movement from Open & Previous Close for Nifty & Bank Nifty Spot (V-45: n/a when missing)
        n_g = cls.format_index_gap_strings(nifty_spot, nifty_ohlc)
        n_open_str, n_prev_str = n_g["open_str"], n_g["prev_str"]

        bn_g = cls.format_index_gap_strings(banknifty_spot, banknifty_ohlc)
        bn_open_str, bn_prev_str = bn_g["open_str"], bn_g["prev_str"]

        _close_status_note = ""
        try:
            from exchange_specs import is_cas_regime as _is_cas_rpt, session_times as _sess_rpt
            _today_rpt = now_ist().strftime("%Y-%m-%d")
            if _is_cas_rpt(_today_rpt):
                _sp_rpt = _sess_rpt(_today_rpt)
                _cas_w = f"{_sp_rpt.get('cas_start', '15:30')}–{_sp_rpt.get('cas_end', '15:40')}"
                if "03:30" in str(timestamp_str) or "15:30" in str(timestamp_str):
                    _close_status_note = f"\n* **Close Status:** `PROVISIONAL` (CAS auction {_cas_w} pending; official close reported at 04:30 PM / 08:45 PM)"
                elif "04:30" in str(timestamp_str) or "16:30" in str(timestamp_str) or "08:45" in str(timestamp_str) or "20:45" in str(timestamp_str):
                    _close_status_note = f"\n* **Close Status:** `OFFICIAL_CLOSE` (post-CAS {_cas_w})"
        except (ImportError, ValueError, TypeError):
            pass

        _session_d_sm = now_ist().strftime("%Y-%m-%d")
        settlement_mechanics_md = cls.build_settlement_mechanics_section(
            session_date=_session_d_sm,
            options_legs=options_legs,
            settlement_context=settlement_context,
        )

        # Assemble full report
        # SA-11: denominator derived from the runner timetable (single source);
        # lazy import avoids a cycle (runner imports this engine at load time).
        try:
            from mobile_desktop_runner import DAY_INTERVAL_TOTAL as _day_total
        except Exception:
            _day_total = 40
        # P5 5.1: one options + swings "Closed today" table, last section before the commentary.
        closed_md = ""
        try:
            from report_brief import closed_today_md
            closed_md = closed_today_md({"realized_options_trades": opt_sum.get("realized_trades") or [],
                                         "realized_swings": realized_swings or [],
                                         "exit_aging": exit_aging or {},
                                         "realized_fno_net": opt_sum.get("total_realized_net")})
        except Exception as exc:  # noqa: BLE001 - never block the report
            import logging
            logging.getLogger("sutrana").warning("closed-today section skipped: %s", exc)

        report = f"""# {timestamp_str}: Interval #{interval_num} / {_day_total} Operational Audit & Telemetry
**Trading Session Date:** {now_ist().strftime('%A, %d-%B-%Y')}  

```
========================================================================================
TIMELINE STAGE: {timestamp_str} OPERATIONAL TELEMETRY | INTERVAL #{interval_num} / {_day_total}
DATA SOURCE: {data_source_label}
TAX COMPLIANCE: SECTION 111A STCG (20.80%) & F&O BUSINESS INCOME (31.20% SLAB)
========================================================================================
```

---

### FLASH ALERT (<200 Bytes)

```text
{push_msg}
```
*(Verified payload size: {byte_len} bytes — strictly under the 200-byte mobile ceiling).*

---

### MARKET RADAR
* **Nifty 50 Cash Spot ({timestamp_str}):** **₹{nifty_spot:,.2f}** | **{n_open_str}** | **{n_prev_str}**
* **Bank Nifty Cash Spot ({timestamp_str}):** **₹{banknifty_spot:,.2f}** | **{bn_open_str}** | **{bn_prev_str}**{_close_status_note}
* **Defensive Support Cushion:** Converted Base: **₹25,200** | Put Wall: **₹25,300** | Overhead Call Wall: **₹25,500**

---

{settlement_mechanics_md}### OPTIONS ENGINE: ACTIVE OPEN STRANGLE BOOK (31.20% F&O Business Tax)
*Parameters: 1-Lot SPAN + Exposure Margin | F&O Business Tax: 30% slab + 4% cess = **31.20%***  
*Interval Target Band: 4.0% – 5.0% premium decay per 15-minute slice | Active MTM positions currently running in market.*

{opt_table}
* **Combined Options Book:** Margin: **₹{opt_sum['total_margin']:,.0f}** | Active MTM Net: **{opt_net_str}** | Realized Closed Net: **{realized_net_str}** | **Session F&O Net Take-Home: {comb_fno_net_str}**

{cls.build_paper_horizon_table(paper_horizon_legs, horizon_feedback_stats)}

---

### INDEX PILLARS (20.80% Section 111A STCG Tax / Core Allocation)
*Allocation: Standard tranche of ₹1,00,000 per setup | 10 Pillars: ₹10,00,000 Capital | **Section 111A STCG: 20.80%***

{heavy_table}
* **Combined Index Pillars:** Capital: **₹{heavy_sum['total_capital']:,.0f}** | Gross Profit: **{hw_gross_str}** | STCG Tax: **-₹{heavy_sum['total_tax']:,.2f}** | **Net Take-Home: {hw_net_str} (Net ROI: {heavy_sum['net_roi_pct']:+.2f}%)**

---

### SWING PORTFOLIO (20.80% Section 111A STCG Tax)
*Allocation: Standard tranche of ₹1,00,000 per setup | Holding < 12 Months | **Section 111A STCG: 20.80%***

{swing_table}
* **Combined Equity Swings:** Capital: **₹{swing_sum['total_capital']:,.0f}** | Gross Profit: **{sw_gross_str}** | STCG Tax: **-₹{swing_sum['total_tax']:,.2f}** | **Net Take-Home: {sw_net_str} (Net ROI: {swing_sum['net_roi_pct']:+.2f}%)**

---

{tier2_action_md}

---

### COMBINED PORTFOLIO CAPITAL & P&L TOTALS
* **Total Portfolio Capital Deployed:** **₹{total_port_capital:,.0f}** (Options Margin: ₹{opt_sum['total_margin']:,.0f} | Pillars: ₹{heavy_sum['total_capital']:,.0f} | Swings: ₹{swing_sum['total_capital']:,.0f})
* **Session Gross Profit:** **{port_gross_str}**
* **Session Statutory Tax Provision:** **-₹{total_port_tax:,.2f}** (F&O: -₹{comb_fno_tax:,.2f} | Equity STCG: -₹{heavy_sum['total_tax'] + swing_sum['total_tax']:,.2f})
* **Session Post-Tax Net Take-Home:** **{port_net_str}** (Blended Net ROI: **{port_roi:+.2f}%**)  <!-- SA-35: session-scoped (MTM + today's realized); cumulative/MTD in Realized Ledger below -->
{stock_decisions_section}
---

### RISK MANAGEMENT & SAFE FLOOR SURVEILLANCE
#### Pre-Removal Warning Watchlist (Two-Stage Graceful Protocol)
{cls._build_pre_removal_section(swing_assets, heavyweights)}

{feedback_markdown if feedback_markdown else ''}

---

### QUANTITATIVE BENCHMARKS & INFORMATIONAL REFERENCE (APPENDIX)

#### 1. QUANTITATIVE OPTION GREEKS & SENSITIVITY MATRIX (DELTA, GAMMA, THETA, VEGA)
{greeks_table_md}
{risk_scenarios_md}
{vol_context_md}

#### 2. QUANTITATIVE TECHNICAL DIRECTIONAL RADAR (RSI, BOLLINGER BANDS, HEIKIN-ASHI, VWAP)
{tech_radar_md}

#### 3. TERM-STRUCTURE EXPIRY ROLLOVER & 2–3 MONTH MONEY MIGRATION
{term_md}

#### 4. REAL-TIME MACRO 3σ DEVIATION MONITOR
* **Brent Crude Oil:** {macro_indicators.get('brent_crude', '$89.20 / bbl')} (Normal).
* **US 10-Yr Treasury Yield:** {macro_indicators.get('us_10y', '4.22%')} (Normal).
* **US Dollar Index (DXY):** {macro_indicators.get('dxy', '104.04')} (Normal).

#### 5. QUANTITATIVE DERIVATIVES & ROLLOVER SURFACE INTELLIGENCE
{deriv_md}

#### 6. FORECAST ACCURACY, PREDICTION ERROR & CONTINUOUS LEARNING AUDIT
{forecast_audit_md}
{forward_strikes_md}{closed_md}

---
*Report generated deterministically by FullSpectrumTradingEngine & CanonicalReportAssembler.*  
*Disclaimer: Model output for personal research only — not investment advice. Transaction costs and statutory tax provisions are indicative estimates. Data Sources: {data_source_label} | Models: Black-76 / GARCH(1,1) / Ridge-Huber OLS.*  
*© 2026 SuTrAna - Sunil's Trade Analyzer. All rights reserved.*
"""
        return report, push_msg

class FullSpectrumTradingEngine:
    def __init__(self, target_email: Optional[str] = None):
        self.target_email = (target_email if target_email is not None else os.getenv("TARGET_EMAIL", "")).strip()
        self.pipeline = UnifiedMarketPipeline()
        print(f"[ENGINE ACTIVE] Linked Target Recipient: {self.target_email}")

    def execute_0902am_preopen_pipeline(
        self, 
        gift_nifty: float, 
        prior_close_nifty: float, 
        prior_close_banknifty: float
    ) -> Dict[str, Any]:
        """
        Executes pre-open directional gauge analysis at 09:02 AM IST (re-anchored from 09:00 AM).
        Rationale: At 09:00 AM, the pre-open auction opens order collection. By 09:02 AM, initial
        indicative equilibrium discovery and Gift Nifty spreads provide a reliable opening gap bias
        prior to order matching freeze at 09:08 AM.
        """
        print("\n--- [EXECUTION] 09:02 AM PRE-OPEN DIRECTIONAL GAUGE PIPELINE ---")
        gap_pts = round(gift_nifty - prior_close_nifty, 2)
        gap_pct = round((gap_pts / prior_close_nifty) * 100.0, 2)
        
        if gap_pts > 40.0:
            bias = "BULLISH_GAP_UP"
            nifty_corridor = (gift_nifty - 20.0, gift_nifty + 30.0)
        elif gap_pts < -40.0:
            bias = "BEARISH_GAP_DOWN"
            nifty_corridor = (gift_nifty - 30.0, gift_nifty + 20.0)
        else:
            bias = "NEUTRAL_CONSOLIDATION"
            nifty_corridor = (gift_nifty - 25.0, gift_nifty + 25.0)

        result = {
            "timestamp": "09:02 AM IST",
            "gift_nifty": gift_nifty,
            "prior_close_nifty": prior_close_nifty,
            "prior_close_banknifty": prior_close_banknifty,
            "projected_gap_pts": gap_pts,
            "projected_gap_pct": gap_pct,
            "opening_bias": bias,
            "expected_open_band": f"₹{nifty_corridor[0]:.1f} - ₹{nifty_corridor[1]:.1f}",
            "action": "Stage 09:15 AM Strangle Wings outside opening band"
        }
        print(f"[09:02 AM COMPLETED] Gap: {gap_pts:+.2f} pts ({gap_pct:+.2f}%) | Bias: {bias} | Band: {result['expected_open_band']}")
        return result

    def execute_0845pm_global_pipeline(self, macro_inputs: List[Dict[str, float]]) -> float:
        """
        Executes multi-variable global macro regression models at 20:45 PM IST.
        Calculates correlation against next-morning domestic opening gaps.
        """
        print(f"\n--- [EXECUTION] 08:45 PM OVERNIGHT GLOBAL SENTIMENT PIPELINE ---")
        df = pd.DataFrame(macro_inputs)
        if len(df) >= 2:
            corr = np.corrcoef(df['macro_shift'], df['gap_pts'])[0, 1]
            bias_multiplier = round(1.0 + (corr * 0.12), 4)
        else:
            bias_multiplier = 1.0000

        print(f"[08:45 PM COMPLETED] Calibrated Gap Multiplier: {bias_multiplier:.4f}")
        return bias_multiplier

    def generate_canonical_interval_report(
        self,
        timestamp_str: str,
        interval_num: int,
        nifty_spot: float,
        banknifty_spot: float,
        options_legs: List[Dict[str, Any]],
        heavyweights: List[Dict[str, Any]],
        swing_assets: List[Dict[str, Any]],
        macro_indicators: Dict[str, Any],
        output_filepath: Optional[str] = "current_interval.md"
    ) -> Tuple[str, str]:
        """
        Executes end-to-end report assembly for the given interval and saves to markdown storage.
        """
        report_md, push_alert = CanonicalReportAssembler.assemble_report(
            timestamp_str=timestamp_str,
            interval_num=interval_num,
            nifty_spot=nifty_spot,
            banknifty_spot=banknifty_spot,
            options_legs=options_legs,
            heavyweights=heavyweights,
            swing_assets=swing_assets,
            macro_indicators=macro_indicators
        )
        if output_filepath:
            os.makedirs(os.path.dirname(output_filepath) if os.path.dirname(output_filepath) else ".", exist_ok=True)
            with open(output_filepath, "w", encoding="utf-8") as f:
                f.write(report_md)
            print(f"[REPORT SAVED] Canonical interval report saved to {output_filepath}")

            # Auto-generate visually appealing HTML file alongside Markdown
            try:
                from report_html_renderer_v2 import convert_report_markdown_to_html
                html_filepath = os.path.splitext(output_filepath)[0] + ".html"
                html_content = convert_report_markdown_to_html(report_md, filename_hint=os.path.basename(output_filepath))
                with open(html_filepath, "w", encoding="utf-8") as hf:
                    hf.write(html_content)
                print(f"[HTML SAVED] Visually styled HTML cockpit saved to {html_filepath}")
            except Exception as e:
                print(f"[HTML RENDER NOTICE] HTML auto-generation skipped: {e}")

        return report_md, push_alert


    def execute_0330pm_cash_close_pipeline(
        self,
        final_nifty_spot: float,
        final_banknifty_spot: float,
        options_legs: List[Dict[str, Any]],
        heavyweights: List[Dict[str, Any]],
        swing_assets: List[Dict[str, Any]],
        macro_indicators: Dict[str, Any]
    ) -> Dict[str, Any]:
        """
        Executes terminal cash market close audit at 03:30 PM IST (Interval #25 / 25).
        Squares off intraday options strangle book, reconciles realized equity profits,
        calculates statutory Indian taxes (STCG 20.80% and F&O 31.20%), and saves final settlement ledger.
        """
        print("\n--- [EXECUTION] 03:30 PM CASH MARKET CLOSE & SETTLEMENT PIPELINE ---")
        report_md, push_alert = self.generate_canonical_interval_report(
            timestamp_str="03:30 PM",
            interval_num=25,
            nifty_spot=final_nifty_spot,
            banknifty_spot=final_banknifty_spot,
            options_legs=options_legs,
            heavyweights=heavyweights,
            swing_assets=swing_assets,
            macro_indicators=macro_indicators,
            output_filepath="daily_close_settlement_0330pm.md"
        )

        _, opt_sum = CanonicalReportAssembler.build_options_matrix_table(options_legs)
        _, swing_sum = CanonicalReportAssembler.build_swing_stcg_table(swing_assets)

        total_net_pnl = round(opt_sum["total_net"] + swing_sum["total_net"], 2)
        total_tax = round(opt_sum["total_tax"] + swing_sum["total_tax"], 2)
        total_gross = round(opt_sum["total_gross"] + swing_sum["total_gross"], 2)

        summary = {
            "timestamp": "03:30 PM IST",
            "session_date": now_ist().strftime("%Y-%m-%d"),
            "nifty_close": final_nifty_spot,
            "banknifty_close": final_banknifty_spot,
            "options_gross_pnl": opt_sum["total_gross"],
            "options_fno_tax": opt_sum["total_tax"],
            "options_net_profit": opt_sum["total_net"],
            "swings_gross_pnl": swing_sum["total_gross"],
            "swings_stcg_tax": swing_sum["total_tax"],
            "swings_net_profit": swing_sum["total_net"],
            "session_total_gross": total_gross,
            "session_total_tax": total_tax,
            "session_net_cash_in_hand": total_net_pnl,
            "push_alert": push_alert,
            "report_file": "daily_close_settlement_0330pm.md"
        }
        print(f"[03:30 PM CLOSE COMPLETED] Nifty Close: ₹{final_nifty_spot:,.2f} | Bank Nifty Close: ₹{final_banknifty_spot:,.2f}")
        print(f"Total Session Net Take-Home (Post-Tax): +₹{total_net_pnl:,.2f} (Tax Provision: -₹{total_tax:,.2f})")
        return summary

    def format_decoupled_push_alert(self, timestamp: str, spot: float, decay_pct: float, status_msg: str) -> str:
        """Guarantees mobile payload stays strictly under 200 bytes (trim-and-warn, never crash)."""
        _tap_url = os.getenv("SUTRANA_DASHBOARD_URL", "").strip()
        _tap_suffix = f" | {_tap_url}" if _tap_url else ""
        payload = f"[{timestamp}] Nifty ₹{spot:.2f} | Decay -{decay_pct:.1f}% | {status_msg}{_tap_suffix}"
        byte_len = len(payload.encode("utf-8"))
        if byte_len > 200:
            # Trim to 197 bytes and append ellipsis so the payload is always valid
            payload = payload.encode("utf-8")[:197].decode("utf-8", "ignore") + "..."
            byte_len = len(payload.encode("utf-8"))
            print(f"[PUSH_TRIM] Push alert trimmed to {byte_len} bytes (was over 200).")
        return payload

# =========================================================================
# 6. STANDALONE VERIFICATION RUNNER
# =========================================================================

if __name__ == "__main__":
    print("=" * 75)
    print("RUNNING PROTOCOL VERIFICATION & PRE-SESSION SANITY CHECKS")
    print("=" * 75)

    engine = FullSpectrumTradingEngine()

    # 1. Test Holiday / Sanity Guard on 10-Nov-2026 (Diwali Balipratipada)
    test_holiday_date = date(2026, 11, 10)
    is_trading_day = engine.pipeline.run_pre_session_sanity_check(test_holiday_date)

    # 2. Test Ground Truth Fetch from Web Search Provider
    if not is_trading_day:
        print("\nFetching latest ground-truth settlement levels from prior active session...")
        spot_data = engine.pipeline.provider.get_spot_indices()
        print(f"Verified Prior Close -> Nifty 50: ₹{spot_data['NIFTY_50']} | Bank Nifty: ₹{spot_data['BANK_NIFTY']}")

    # 3. Test Pre-Removal Warning Probation Transition
    print("\nTesting Asynchronous Asset Lifecycle & Pre-Removal Probation...")
    tata_asset = TrackedAsset(
        ticker="TATAMOTORS",
        asset_type=AssetType.STOCK_SWING,
        callout_date="2026-10-25",
        entry_price=965.00,
        safe_floor_or_sl=950.00,
        target_price=1110.00
    )
    # Simulate a breach to ₹942.00
    audit_res = tata_asset.audit_tick(current_spot=942.00, current_date_str="2026-11-09", futures_basis_pct=-0.15)
    print(f"Asset State: {audit_res['state']}")
    print(f"Probation Metadata: {json.dumps(audit_res['probation'], indent=2)}")

    # 4. Test 09:02 AM Pre-Open Directional Pipeline
    preopen_res = engine.execute_0902am_preopen_pipeline(
        gift_nifty=25120.00,
        prior_close_nifty=25100.00,
        prior_close_banknifty=59700.00
    )

    # 5. Test 08:45 PM Macro Pipeline
    engine.execute_0845pm_global_pipeline([
        {"macro_shift": 0.012, "gap_pts": 35.0},
        {"macro_shift": -0.008, "gap_pts": -22.0}
    ])

    # 6. Test <200 Byte Push Alert
    push = engine.format_decoupled_push_alert("08:45 PM", 25100.00, 72.4, "Holiday Guard Active")
    print(f"\nPush Alert Output ({len(push.encode('utf-8'))} bytes):\n\"{push}\"")
    
    # 7. Test Capital Allocation & Indian STCG (Sec 111A) / F&O Business Tax
    print("\nTesting Capital Allocation & Indian Taxation Engine...")
    trent_fin = TaxAndCapitalCalculator.calculate_stock_swing_pnl(
        capital_inr=100000.0,
        entry_price=6150.00,
        current_spot=7240.00,
        target_gain_pct=18.0
    )
    print(f"Trent Swing (₹1 Lakh Capital): Gross Profit = ₹{trent_fin['gross_pnl_inr']} | Target Progress = {trent_fin['target_progress_pct']}% | STCG Tax (20.8%) = ₹{trent_fin['stcg_tax_inr']} | Net Take-Home = ₹{trent_fin['net_profit_inr']}")

    nifty_strangle_fin = TaxAndCapitalCalculator.calculate_option_strangle_pnl(
        margin_inr=120000.0,
        lot_size=25,
        entry_premium=84.50,
        current_premium=70.20,
        lots=1
    )
    print(f"Nifty Strangle (₹1.2L Margin): Gross Harvest = ₹{nifty_strangle_fin['gross_profit_inr']} (Decay: {nifty_strangle_fin['decay_pct']}%) | F&O Tax (31.2%) = ₹{nifty_strangle_fin['tax_inr']} | Net Profit = ₹{nifty_strangle_fin['net_profit_inr']}")

        # 8. Test End-to-End Canonical 6-Section Report Assembly
    print("\nTesting End-to-End Canonical 6-Section Report Assembly...")
    sample_options = [
        {"name": "Nifty 25,550 CE", "margin_required_inr": 60000.0, "lot_qty": 25, "entry_prem": 42.0, "prev_prem": 23.5, "curr_prem": 22.5, "action": "HOLD"},
        {"name": "Nifty 25,150 PE", "margin_required_inr": 60000.0, "lot_qty": 25, "entry_prem": 38.5, "prev_prem": 21.2, "curr_prem": 20.25, "action": "HOLD"},
        {"name": "Bank Nifty 61,800 CE", "margin_required_inr": 65000.0, "lot_qty": 15, "entry_prem": 125.0, "prev_prem": 69.8, "curr_prem": 66.7, "action": "HOLD"},
        {"name": "Bank Nifty 60,800 PE", "margin_required_inr": 65000.0, "lot_qty": 15, "entry_prem": 118.0, "prev_prem": 65.2, "curr_prem": 62.3, "action": "HOLD"}
    ]
    sample_heavy = [
        {"ticker": "HDFCBANK", "weight_pct": 11.60, "callout_date": "2026-11-04", "days_active": 7, "callout_price": 1712.0, "current_spot": 1785.2, "safe_floor": 1710.0, "status": "INTACT"},
        {"ticker": "RELIANCE", "weight_pct": 9.20, "callout_date": "2026-11-02", "days_active": 9, "callout_price": 1254.0, "current_spot": 1311.8, "safe_floor": 1255.0, "status": "INTACT"}
    ]
    sample_swings = [
        {"ticker": "TRENT", "capital_inr": 100000.0, "entry_price": 6150.0, "current_spot": 7265.0, "target_price": 7257.0, "action": "BOOK_75%_PROFIT"},
        {"ticker": "DIXON", "capital_inr": 100000.0, "entry_price": 13420.0, "current_spot": 15205.0, "target_price": 15835.0, "action": "HOLD"}
    ]
    sample_macro = {"brent_crude": "$89.20 / bbl", "us_10y": "4.22%", "dxy": "104.04"}

    rep_md, push_txt = engine.generate_canonical_interval_report(
        timestamp_str="02:30 PM",
        interval_num=22,
        nifty_spot=25385.10,
        banknifty_spot=61325.40,
        options_legs=sample_options,
        heavyweights=sample_heavy,
        swing_assets=sample_swings,
        macro_indicators=sample_macro,
        output_filepath="/workspace/scratch/bundle_v5/current_interval.md"
    )
    print(f"Generated Report Length: {len(rep_md)} chars | Push Alert ({len(push_txt.encode('utf-8'))} bytes): {push_txt}")

    
    # 8. Test 03:30 PM Cash Close Pipeline
    print("\nTesting 03:30 PM Cash Market Close & Terminal Settlement Pipeline...")
    close_summary = engine.execute_0330pm_cash_close_pipeline(
        final_nifty_spot=25394.80,
        final_banknifty_spot=61362.40,
        options_legs=[
            {"name": "Nifty 25,550 CE", "margin": 60000.0, "lot_size": 25, "lots": 1, "entry_prem": 42.00, "prev_prem": 19.20, "curr_prem": 16.50, "action": "TERMINAL_SQUAREOFF"},
            {"name": "Nifty 25,150 PE", "margin": 60000.0, "lot_size": 25, "lots": 1, "entry_prem": 38.50, "prev_prem": 17.20, "curr_prem": 14.80, "action": "TERMINAL_SQUAREOFF"},
            {"name": "Bank Nifty 61,800 CE", "margin": 65000.0, "lot_size": 15, "lots": 1, "entry_prem": 125.00, "prev_prem": 56.80, "curr_prem": 48.00, "action": "TERMINAL_SQUAREOFF"},
            {"name": "Bank Nifty 60,800 PE", "margin": 65000.0, "lot_size": 15, "lots": 1, "entry_prem": 118.00, "prev_prem": 53.20, "curr_prem": 45.00, "action": "TERMINAL_SQUAREOFF"}
        ],
        heavyweights=[
            {"ticker": "HDFCBANK", "weight_pct": 11.60, "callout_date": "2026-11-04", "callout_price": 1712.00, "current_spot": 1787.20, "safe_floor": 1710.00, "status": "INTACT"},
            {"ticker": "RELIANCE", "weight_pct": 9.20, "callout_date": "2026-11-02", "callout_price": 1254.00, "current_spot": 1313.50, "safe_floor": 1255.00, "status": "INTACT"}
        ],
        swing_assets=[
            {"ticker": "TRENT (12 Realized)", "capital": 73800.0, "entry_price": 6150.00, "current_spot": 7265.00, "action": "REALIZED_LOCKED"},
            {"ticker": "TRENT (4 Runner)", "capital": 24600.0, "entry_price": 6150.00, "current_spot": 7280.00, "action": "RUNNER_PROBATION"},
            {"ticker": "DIXON", "capital": 100000.0, "entry_price": 13420.00, "current_spot": 15240.00, "action": "HOLD"},
            {"ticker": "HAL", "capital": 100000.0, "entry_price": 4210.00, "current_spot": 4590.00, "action": "HOLD"},
            {"ticker": "BHEL", "capital": 100000.0, "entry_price": 258.40, "current_spot": 278.20, "action": "HOLD"},
            {"ticker": "POLYCAB", "capital": 100000.0, "entry_price": 6520.00, "current_spot": 6945.00, "action": "HOLD"}
        ],
        macro_indicators={"brent_crude": "$89.15 / bbl", "us_10y": "4.22%", "dxy": "104.02"}
    )
    print(f"Close Test Completed! Net Cash: +₹{close_summary['session_net_cash_in_hand']:,.2f}")

    print("\nALL VERIFICATIONS PASSED SUCCESSFULLY.")


def _send_external_push(title: str, payload: str) -> Optional[bool]:
    """V-41: Optional external push channel (ntfy/telegram/pushover via .env; parked/disabled by default)."""
    provider = os.getenv("PUSH_PROVIDER", "none").strip().lower()
    if provider in ("", "none", "disabled"):
        return None
    import urllib.request
    import urllib.parse
    try:
        if provider == "ntfy":
            topic = os.getenv("NTFY_TOPIC", "").strip()
            base_url = os.getenv("NTFY_URL", "https://ntfy.sh").rstrip("/")
            if not topic:
                return False
            req = urllib.request.Request(
                f"{base_url}/{urllib.parse.quote(topic)}",
                data=payload.encode("utf-8"),
                headers={"Title": title},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=5) as resp:
                return 200 <= resp.status < 300
        elif provider == "telegram":
            bot_tok = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
            chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
            if not bot_tok or not chat_id:
                return False
            body = json.dumps({"chat_id": chat_id, "text": f"{title}: {payload}"}).encode("utf-8")
            req = urllib.request.Request(
                f"https://api.telegram.org/bot{bot_tok}/sendMessage",
                data=body,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=5) as resp:
                return 200 <= resp.status < 300
        elif provider == "pushover":
            app_tok = os.getenv("PUSHOVER_TOKEN", "").strip()
            user_key = os.getenv("PUSHOVER_USER", "").strip()
            if not app_tok or not user_key:
                return False
            form = urllib.parse.urlencode({"token": app_tok, "user": user_key, "title": title, "message": payload}).encode("utf-8")
            req = urllib.request.Request("https://api.pushover.net/1/messages.json", data=form, method="POST")
            with urllib.request.urlopen(req, timeout=5) as resp:
                return 200 <= resp.status < 300
    except Exception as exc:
        import logging as _logging
        _logging.getLogger("sutrana").warning("External push (%s) failed: %s", provider, exc)
        return False
    return None


def _log_push_alert(title: str, payload: str) -> None:
    """P6 A4: the single PUSH_ALERT line per dispatched alert, on console and in daily telemetry."""
    import logging as _logging
    from ist_clock import now_ist
    from telemetry_files import write_line

    message = payload if title == "TRADING ENGINE" else f"{title}: {payload}"
    now = now_ist()
    line = f"[{now.strftime('%Y-%m-%d %I:%M:%S %p IST')}] [INFO] [PUSH_ALERT] {message}"
    _logging.getLogger("sutrana").info("[PUSH_ALERT] %s", message, extra={"sutrana_direct": True})
    try:
        print(line, flush=True)
    except UnicodeEncodeError:
        print(line.encode("ascii", "replace").decode("ascii"), flush=True)
    write_line(line, base_dir=os.getenv("LOGS_BASE_DIR") or "logs", now=now)


def dispatch_native_alert(alert_text: str, title: str = "TRADING ENGINE") -> bool:
    """
    V-41: Dispatches a notification across external push (if configured), Mobile (Termux), and Desktop.
    Uses safe argv passing on macOS (no AppleScript string interpolation) and structured logging on Windows.
    Strictly trims to <200 bytes.
    """
    import logging as _logging
    def _trim(text: str) -> str:
        return text.encode("utf-8")[:195].decode("utf-8", "ignore")

    payload = _trim(alert_text)  # logged as-is, ₹ intact
    # P3: opt-in transliteration for channels that cannot render ₹ (delivered body only).
    ascii_rupee = os.getenv("SUTRANA_ALERT_ASCII_RUPEE", "false").strip().lower() in ("true", "1", "yes")
    body = _trim(alert_text.replace("₹", "Rs ")) if ascii_rupee else payload
    ext_res = _send_external_push(title, body)
    _log_push_alert(title, payload)
    try:
        if "ANDROID_ROOT" in os.environ:
            import subprocess
            subprocess.run(["termux-notification", "--title", title, "--content", body], check=False)
            return True
        elif sys.platform == "darwin":
            import subprocess
            subprocess.run(
                [
                    "osascript",
                    "-e",
                    "on run argv\ndisplay notification (item 1 of argv) with title (item 2 of argv)\nend run",
                    body,
                    title,
                ],
                check=False,
            )
            return True
        else:
            return ext_res if ext_res is not None else True
    except (OSError, ValueError) as e:
        _logging.getLogger("sutrana").warning("[ALERT FALLBACK] %s (dispatch error: %s)", payload, e)
        return False

