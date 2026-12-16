#!/usr/bin/env python3
"""
V-04 & V-05: Config-Driven Transaction Cost Model & Income-Tax Profile
=====================================================================
- Effective-dated STT rates (post 1-Apr-2026: 0.15% options sell, 0.05% futures sell,
  0.15% option exercise intrinsic, 0.10% equity delivery each side) + round-to-nearest-rupee rule.
- TaxProfile: F&O taxed on aggregate net business income (profits - losses - costs);
  Equity STCL set-off against STCG + LTCG 12.5% above Rs. 1.25L (Sec 111A/112A & Sec 196/198 ITA 2025).
"""

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP
import os
from typing import Any, Dict, List, Optional, Union
from ist_clock import now_ist  # sweep: single IST clock

STT_EFFECTIVE_2026 = date(2026, 4, 1)


def _to_date(val: Optional[Union[date, str]]) -> date:
    if isinstance(val, date):
        return val
    if isinstance(val, str) and len(val) >= 10:
        try:
            return datetime.strptime(val[:10], "%Y-%m-%d").date()
        except ValueError:
            pass
    return now_ist().date()


@dataclass
class CostModel:
    """Config-driven brokerage, STT, exchange, SEBI, stamp duty, and GST calculator."""

    brokerage_per_order: float = 20.0
    nse_opt_txn_rate: float = 0.0003503
    nse_fut_txn_rate: float = 0.0000173
    nse_eq_txn_rate: float = 0.0000297
    sebi_rate: float = 0.000001
    stamp_opt_buy_rate: float = 0.00003
    stamp_fut_buy_rate: float = 0.00002
    stamp_eq_delivery_buy_rate: float = 0.00015
    gst_rate: float = 0.18
    # Dated STT rates (default post 1-Apr-2026)
    stt_opt_sell_rate_2026: float = 0.0015
    stt_opt_sell_rate_pre2026: float = 0.0010
    stt_fut_sell_rate_2026: float = 0.0005
    stt_fut_sell_rate_pre2026: float = 0.0002
    stt_opt_exercise_rate: float = 0.0015
    stt_eq_delivery_rate: float = 0.0010

    def get_stt_rates(self, trade_date: Optional[Union[date, str]] = None) -> Dict[str, float]:
        d = _to_date(trade_date)
        post = d >= STT_EFFECTIVE_2026
        return {
            "opt_sell": self.stt_opt_sell_rate_2026 if post else self.stt_opt_sell_rate_pre2026,
            "fut_sell": self.stt_fut_sell_rate_2026 if post else self.stt_fut_sell_rate_pre2026,
            "opt_exercise": self.stt_opt_exercise_rate,
            "eq_delivery": self.stt_eq_delivery_rate,
        }

    def compute_fno_leg_costs(
        self,
        entry_prem: float,
        exit_prem: float,
        lot_qty: int,
        is_short: bool = True,
        instrument: str = "OPTIDX",
        trade_date: Optional[Union[date, str]] = None,
    ) -> Dict[str, float]:
        """Computes itemized F&O round-trip statutory costs with exchange STT rounding."""
        qty = max(0, int(lot_qty))
        buy_prem, sell_prem = (exit_prem, entry_prem) if is_short else (entry_prem, exit_prem)
        buy_val = max(0.0, float(buy_prem)) * qty
        sell_val = max(0.0, float(sell_prem)) * qty
        total_turnover = buy_val + sell_val

        rates = self.get_stt_rates(trade_date)
        is_fut = "FUT" in str(instrument).upper()
        stt_raw_exact = sell_val * (rates["fut_sell"] if is_fut else rates["opt_sell"])
        stt_raw = float(Decimal(str(stt_raw_exact)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
        stt = float(Decimal(str(stt_raw_exact)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))  # Exchange round-to-nearest-rupee rule

        brokerage = self.brokerage_per_order * (2 if exit_prem > 0 else 1)
        txn_rate = self.nse_fut_txn_rate if is_fut else self.nse_opt_txn_rate
        exchange_txn = round(total_turnover * txn_rate, 2)
        sebi = round(total_turnover * self.sebi_rate, 2)
        stamp = round(buy_val * (self.stamp_fut_buy_rate if is_fut else self.stamp_opt_buy_rate), 2)
        gst = round((brokerage + exchange_txn + sebi) * self.gst_rate, 2)
        total_charges = round(brokerage + stt + exchange_txn + sebi + stamp + gst, 2)

        return {
            "sell_turnover": round(sell_val, 2),
            "total_turnover": round(total_turnover, 2),
            "brokerage": round(brokerage, 2),
            "stt_raw": round(stt_raw, 2),
            "stt": stt,
            "exchange_txn": exchange_txn,
            "sebi": sebi,
            "stamp": stamp,
            "gst": gst,
            "total_charges": total_charges,
        }

    def compute_equity_costs(
        self,
        buy_value: float,
        sell_value: float,
        trade_date: Optional[Union[date, str]] = None,
    ) -> Dict[str, float]:
        """Computes delivery equity buy + sell statutory costs."""
        bv = max(0.0, float(buy_value))
        sv = max(0.0, float(sell_value))
        turnover = bv + sv
        rates = self.get_stt_rates(trade_date)
        stt_raw = turnover * rates["eq_delivery"]
        stt = float(round(stt_raw))
        exchange_txn = round(turnover * self.nse_eq_txn_rate, 2)
        sebi = round(turnover * self.sebi_rate, 2)
        stamp = round(bv * self.stamp_eq_delivery_buy_rate, 2)
        gst = round((exchange_txn + sebi) * self.gst_rate, 2)
        total_charges = round(stt + exchange_txn + sebi + stamp + gst, 2)
        return {
            "stt_raw": round(stt_raw, 2),
            "stt": stt,
            "exchange_txn": exchange_txn,
            "sebi": sebi,
            "stamp": stamp,
            "gst": gst,
            "total_charges": total_charges,
        }


@dataclass
class TaxProfile:
    """Config-driven Indian F&O and Equity Capital Gains tax profile (ITA 1961 & ITA 2025)."""

    regime: str = os.getenv("SUTRANA_TAX_REGIME", "new")
    marginal_rate: float = float(os.getenv("SUTRANA_MARGINAL_RATE", "0.30"))
    surcharge_rate: float = float(os.getenv("SUTRANA_SURCHARGE_RATE", "0.0"))
    cess_rate: float = float(os.getenv("SUTRANA_CESS_RATE", "0.04"))
    stcg_rate: float = 0.20
    ltcg_rate: float = 0.125
    ltcg_exemption_inr: float = 125000.0

    @property
    def fno_effective_rate(self) -> float:
        return round(self.marginal_rate * (1.0 + self.surcharge_rate) * (1.0 + self.cess_rate), 6)

    @property
    def stcg_effective_rate(self) -> float:
        return round(self.stcg_rate * (1.0 + self.surcharge_rate) * (1.0 + self.cess_rate), 6)

    @property
    def ltcg_effective_rate(self) -> float:
        return round(self.ltcg_rate * (1.0 + self.surcharge_rate) * (1.0 + self.cess_rate), 6)

    def compute_slab_tax(
        self,
        taxable_income: float,
        standard_deduction: float = 0.0,
        apply_rebate: bool = False,
        income_banded_surcharge: bool = False,
    ) -> Dict[str, Any]:
        """V-05: Computes annual income tax under 'new' (FY25-26/26-27) or 'old' slab regime with optional std deduction, Sec 87A rebate, and income-banded surcharge."""
        ded = max(0.0, float(standard_deduction or 0.0))
        inc = max(0.0, float(taxable_income or 0.0) - ded)
        reg = str(self.regime or "new").strip().lower()
        if reg == "old":
            slabs = [
                (250000.0, 0.00),
                (500000.0, 0.05),
                (1000000.0, 0.20),
                (float("inf"), 0.30),
            ]
        else:
            reg = "new"
            slabs = [
                (400000.0, 0.00),
                (800000.0, 0.05),
                (1200000.0, 0.10),
                (1600000.0, 0.15),
                (2000000.0, 0.20),
                (2400000.0, 0.25),
                (float("inf"), 0.30),
            ]

        base_tax = 0.0
        prev_limit = 0.0
        for limit, rate in slabs:
            if inc <= prev_limit:
                break
            chunk = min(inc, limit) - prev_limit
            base_tax += chunk * rate
            prev_limit = limit

        rebate_inr = 0.0
        if apply_rebate:
            if reg == "new" and inc <= 1200000.0:
                rebate_inr = min(base_tax, 60000.0)
            elif reg == "old" and inc <= 500000.0:
                rebate_inr = min(base_tax, 12500.0)
        tax_after_rebate = max(0.0, base_tax - rebate_inr)

        if income_banded_surcharge:
            if inc > 50000000.0:
                sur_rate = 0.25 if reg == "new" else 0.37
            elif inc > 20000000.0:
                sur_rate = 0.25
            elif inc > 10000000.0:
                sur_rate = 0.15
            elif inc > 5000000.0:
                sur_rate = 0.10
            else:
                sur_rate = 0.0
        else:
            sur_rate = self.surcharge_rate

        surcharge_inr = round(tax_after_rebate * sur_rate, 2)
        cess_inr = round((tax_after_rebate + surcharge_inr) * self.cess_rate, 2)
        total_tax = round(tax_after_rebate + surcharge_inr + cess_inr, 2)
        return {
            "regime": reg,
            "taxable_income": round(inc, 2),
            "standard_deduction": round(ded, 2),
            "base_tax": round(base_tax, 2),
            "rebate_inr": round(rebate_inr, 2),
            "surcharge_rate_applied": sur_rate,
            "surcharge_inr": surcharge_inr,
            "cess_inr": cess_inr,
            "total_tax": total_tax,
        }

    def compute_fno_aggregate_tax(
        self,
        leg_gross_pnls: List[float],
        total_costs: float = 0.0,
        other_income_inr: Optional[float] = None,
    ) -> Dict[str, Any]:
        """F&O business income: aggregate profits minus losses minus transaction costs."""
        gross_sum = round(sum(float(x or 0.0) for x in leg_gross_pnls), 2)
        taxable_income = round(max(0.0, gross_sum - float(total_costs or 0.0)), 2)
        if other_income_inr is not None:
            base_other = max(0.0, float(other_income_inr))
            tax_inr = round(
                self.compute_slab_tax(base_other + taxable_income)["total_tax"]
                - self.compute_slab_tax(base_other)["total_tax"],
                2,
            )
            eff_rate = round(tax_inr / taxable_income, 6) if taxable_income > 0 else 0.0
        else:
            eff_rate = self.fno_effective_rate
            tax_inr = round(taxable_income * eff_rate, 2)
        return {
            "gross_pnl": gross_sum,
            "total_costs": round(float(total_costs or 0.0), 2),
            "taxable_income": taxable_income,
            "effective_rate": eff_rate,
            "regime": self.regime,
            "tax_inr": tax_inr,
            "net_after_tax": round(gross_sum - float(total_costs or 0.0) - tax_inr, 2),
        }

    def compute_equity_tax(
        self,
        stcg_pnls: List[float],
        ltcg_pnls: Optional[List[float]] = None,
        non_stt_costs: float = 0.0,
    ) -> Dict[str, Any]:
        """
        Equity capital gains with STCL set-off vs STCG/LTCG and LTCG Rs. 1.25L exemption.
        STT is explicitly NOT deducted from capital gains per Sec 48 / Sec 111A/112A / Sec 196/198 ITA 2025.
        """
        net_stcg = sum(float(x or 0.0) for x in stcg_pnls) - float(non_stt_costs or 0.0)
        net_ltcg = sum(float(x or 0.0) for x in (ltcg_pnls or []))

        if net_stcg < 0.0 and net_ltcg > 0.0:
            offset = min(abs(net_stcg), net_ltcg)
            net_stcg += offset
            net_ltcg -= offset

        taxable_stcg = round(max(0.0, net_stcg), 2)
        taxable_ltcg = round(max(0.0, net_ltcg - self.ltcg_exemption_inr), 2)
        stcg_tax = round(taxable_stcg * self.stcg_effective_rate, 2)
        ltcg_tax = round(taxable_ltcg * self.ltcg_effective_rate, 2)
        total_tax = round(stcg_tax + ltcg_tax, 2)
        return {
            "taxable_stcg": taxable_stcg,
            "taxable_ltcg": taxable_ltcg,
            "stcg_tax": stcg_tax,
            "ltcg_tax": ltcg_tax,
            "total_tax": total_tax,
            "section_ref": "Sec 111A/112A (ITA 1961) / Sec 196/198 (Income-tax Act 2025)",
        }


default_cost_model = CostModel()
default_tax_profile = TaxProfile()
