from __future__ import annotations

from enum import Enum, auto


class TradeRisk(Enum):
    AGGRESSIVE = auto()      # ENTRY / PARTIALLY_ACCUMULATE
    CONSERVATIVE = auto()    # PARTIALLY_EXIT (>=70% target) or FULL_SETTLE (>=100% target)
    SAFE = auto()            # HOLD or DEFENSIVE_TRIM (cushion <=2.5% but not breached)


def classify_risk(result: dict) -> TradeRisk:
    """
    Given the dict returned by StockActionEngine.evaluate_asset(),
    return one of TradeRisk.AGGRESSIVE, .CONSERVATIVE, .SAFE.
    """
    action = result.get("action_directive") or result.get("action", "")
    # Aggressive entries
    if action in ("ENTRY", "PARTIALLY_ACCUMULATE"):
        return TradeRisk.AGGRESSIVE
    # Conservative profit‑taking
    if action in ("PARTIALLY_EXIT", "FULL_SETTLE"):
        return TradeRisk.CONSERVATIVE
    # Everything else – HOLD or DEFENSIVE_TRIM
    return TradeRisk.SAFE
