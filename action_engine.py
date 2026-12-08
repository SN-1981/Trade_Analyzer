"""Canonical Action Card engine for SuTrAna trade automation reports.

Provides a single source of truth for action classification, card rendering,
and push‑alert generation.  All functions are pure and side‑effect‑free so they
can be imported safely without altering existing behaviour unless explicitly
wired into `trading_automation_engine.CanonicalReportAssembler`.

Exported symbols
----------------
build_action_card   – turn a leg dict + optional context into a canonical card dict
render_action_card_md – turn the card dict into a markdown table row
is_urgent_action    – decide whether a leg should raise an urgent push flag
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional


def build_action_card(
    leg: Dict[str, Any],
    context: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Create a canonical Action Card for a single option leg.

    Parameters
    ----------
    leg: dict
        Raw leg data as produced by the Kite MCP bridge (name, entry_prem,
        curr_prem, lot_qty, expiry_date, horizon_tag, status, delta, etc.).
    context: dict, optional
        Extra context such as portfolio greeks, sigma distances, etc.  If
        ``None`` an empty dict is used and the function falls back to safe
        defaults.

    Returns
    -------
    card: dict
        A plain‑data dict with the following keys:

        * ``name``           – underlying strike name (e.g. ``NIFTY 26000 CE``)
        * ``action``       – one of ``{ "ENTRY", "EXIT", "ROLL", "HARVEST", "HOLD" }``
        * ``reason``       – short human‑readable reason string
        * ``at_stake_inr``  – rounded gross P&L if the action were taken today
        * ``breakeven_inr`` – breakeven spot price for the position
        * ``pop``          – approximate probability of profit (0‑100)
        * ``delta``        – absolute delta (σ‑distance) if available
        * ``decay_pct``    – estimated daily decay % if premiums supplied
        * ``tax_adjusted_net`` – net after 31.2 % F&O tax (when applicable)
    """
    if context is None:
        context = {}
    pg_by_name: Dict[str, Any] = context.get("pg_by_name", {})
    leg_name: str = str(leg.get("name", ""))
    ent_p: float = float(leg.get("entry_prem") or 0.0)
    cur_p: float = float(leg.get("curr_prem") or ent_p or 0.0)
    lot_qty: int = int(leg.get("lot_qty") or leg.get("lot_size") or 65)
    lg: Dict[str, Any] = pg_by_name.get(leg_name, {})
    abs_d: float = abs(float(lg.get("contract_delta") or 0.0))
    sig_d: Optional[float] = lg.get("sigma_distance")
    sig_s: str = f"{sig_d:.1f}σ" if sig_d is not None else "n/a"
    # ---- action classification (mirrors _build_action_first_tiers logic) ----
    if ent_p > 0.0 and (cur_p >= ent_p * 1.50 or abs_d >= 0.35):
        action: str = "ROLL"
        reason: str = f"|Δ| {abs_d:.2f} / 1.50× stop"
        at_stake: float = round(max(0.0, (cur_p - ent_p * 1.50)) * lot_qty, 0)
    elif ent_p > 0.0 and cur_p <= ent_p * 0.50:
        action: str = "HARVEST"
        reason: str = "Decay >= 50%"
        # Gross cash realizable by closing the leg now at the current premium.
        at_stake: float = round(cur_p * lot_qty, 0)
    elif ent_p > 0.0 and cur_p <= ent_p * 0.70:
        # Intermediate profit‑take tier: harvest when ≥30% decay captured so
        # profitable legs can be exited earlier instead of being stuck at HOLD
        # until the full 50% threshold is met (ENH-17 follow‑through).
        action: str = "HARVEST"
        reason: str = "Decay >= 30%"
        at_stake: float = round(cur_p * lot_qty, 0)
    else:
        action: str = "HOLD"
        reason: str = "Inside safe corridor"
        at_stake: float = 0.0

    # Breakeven spot level: strike + entry premium for short CE, strike − entry premium for short PE.
    strike = float(leg.get("strike_price") or 0.0)
    name_upper = leg_name.upper()
    if ent_p > 0 and strike > 0:
        if "CE" in name_upper:
            breakeven: float = round(strike + ent_p, 2)
        elif "PE" in name_upper:
            breakeven: float = round(strike - ent_p, 2)
        else:
            breakeven: float = round(cur_p + ent_p, 2)
    else:
        breakeven: float = round(cur_p + ent_p, 2) if ent_p > 0 else 0.0
    pop: int = int(round(100.0 * (1.0 - abs_d) if abs_d <= 1.0 else 50.0))
    delta_abs: float = abs_d
    decay_pct: float = ((ent_p - cur_p) / ent_p * 100.0) if ent_p > 0 else 0.0
    # tax-adjusted net assuming 31.2 % F&O tax on gross
    tax_rate: float = 0.312
    gross: float = (ent_p - cur_p) * lot_qty if ent_p > cur_p else 0.0
    tax_adjusted_net: float = round(gross * (1.0 - tax_rate), 2) if gross else 0.0
    card: Dict[str, Any] = {
        "name": leg_name,
        "action": action,
        "reason": reason,
        "at_stake_inr": at_stake,
        "breakeven_inr": breakeven,
        "pop": pop,
        "delta": delta_abs,
        "decay_pct": decay_pct,
        "tax_adjusted_net": tax_adjusted_net,
    }
    return card


def render_action_card_md(card: Dict[str, Any]) -> str:
    """Render a canonical Action Card as a markdown table row.

    The produced row follows the same pipe‑delimited format used by
    ``_build_action_first_tiers`` so it can be dropped into an existing
    report without breaking layout.

    Parameters
    ----------
    card: dict
        Card dict as returned by :func:`build_action_card`.

    Returns
    -------
    row: str
        A single markdown pipe row, e.g.:

        ``| **NIFTY 26000 CE** | `ROLL` | |Δ| 0.45 / 1.50× stop | ₹12 345 |``
    """
    name: str = card.get("name", "")
    action: str = card.get("action", "HOLD")
    reason: str = card.get("reason", "")
    at_stake: Any = card.get("at_stake_inr", 0)
    pop: int = card.get("pop", 0)
    delta_abs: Any = card.get("delta", 0.0)
    # Keep it compact – one line per leg
    row = f"| **{name}** | `{action}` | {reason} | ₹{at_stake:,.0f} | POP {pop}% Δ{delta_abs:.2f} |"
    return row


def is_urgent_action(card: Dict[str, Any]) -> bool:
    """Return ``True`` when the card’s action should generate a push alert.

    Currently an action is considered urgent when it is a ``ROLL`` or
    ``HARVEST`` (i.e. the leg has moved outside the safe corridor).
    """
    return card.get("action") in ("ROLL", "HARVEST")