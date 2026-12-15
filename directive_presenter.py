"""
directive_presenter.py: the ONE place that decides how a stock directive is shown to the investor (SA-02).

Before this module the same decision had three vocabularies: the ledger state, the stock engine's directive
(plus a display label such as HARVEST_50%), and a third re-derived verb in the action table, which collapsed
PARTIALLY_EXIT into EXIT, invented a ₹100,000 stake and ignored DEFENSIVE_TRIM. Every layer now calls
``present_stock_directive`` so the matrix, the action table and the push alert cannot disagree.
"""
from __future__ import annotations

from typing import Any, Dict, Optional

# Share of the target at which a PARTIALLY_EXIT is presented as "harvest half" (single source for the rule).
HARVEST_TARGET_PROGRESS_PCT = 70.0


def present_stock_directive(sd: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Return how an actionable directive is presented, or None when no action is needed.

    Keys: label (push/table verb), stake_fraction (share of the position the action moves),
    trigger (why, in one short phrase), severity (1 = act first).
    """
    directive = str(sd.get("action_directive") or sd.get("action") or "HOLD").upper()
    prog = float(sd.get("target_progress_pct") or 0.0)
    cushion = sd.get("cushion_pct")
    score = float(sd.get("composite_score") or 0.0)
    if directive == "ENTRY":
        return dict(label="ENTER", stake_fraction=1.0, trigger=f"Score {score:+.0f}", severity=4)
    if directive in ("EXIT", "FULL_SETTLE"):
        trig = f"{float(cushion):+.1f}% to floor" if cushion is not None else str(sd.get("reason") or "Signal")
        return dict(label="EXIT", stake_fraction=1.0, trigger=trig, severity=1)
    if directive == "PARTIALLY_EXIT":
        harvest = prog >= HARVEST_TARGET_PROGRESS_PCT
        return dict(label="HARVEST 50%" if harvest else "PARTIAL EXIT", stake_fraction=0.5,
                    trigger=f"{prog:.0f}% of target met", severity=2)
    if directive == "DEFENSIVE_TRIM":
        trig = f"{float(cushion):+.1f}% above floor" if cushion is not None else "Near safe floor"
        return dict(label="TRIM", stake_fraction=1.0, trigger=trig, severity=3)
    return None
