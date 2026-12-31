"""Derivative-data gate run before every defensive exit / rollover.

Decides HOLD, EXIT or ROLL for a short option leg from the live option chain
(OI change, premium change, IV, OI walls). Active by default; set
SUTRANA_ROLL_GATE=false to restore the previous roll rules.

Fail-safe: when the chain cannot be trusted (missing strike, other expiry, stale)
the gate returns LEGACY and the previous rules apply, so a stop is never
suppressed because data is missing. Every decision is appended to
logs/roll_gate_<date>.jsonl. Thresholds are untested starting points.
"""
import json
import math
import os
from typing import Any, Dict, List, Optional

from options_greeks import OptionGreeksEngine
from ist_clock import now_ist

DELTA_ACT = 0.40          # at or above: act unless fresh writing supports the leg
NEAR_EM = 0.5             # strike closer than this many expected moves: act
NEW_STRIKE_DELTA = 0.20   # highest delta accepted for a replacement strike
MIN_CREDIT = 10.0         # lowest premium (Rs) worth rolling into
CONFIRM = 2               # consecutive adverse readings needed to act
MAX_CHAIN_AGE_MIN = 20.0
MIN_OI_CHANGE_PCT = 1.0   # smaller OI changes are treated as noise
RISK_FREE = 0.065


def enabled() -> bool:
    return os.getenv("SUTRANA_ROLL_GATE", "true").strip().lower() not in ("0", "false", "no", "off")


def _num(v: Any) -> float:
    try:
        return float(v or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _log_path() -> str:
    base = os.getenv("SUTRANA_ROLL_GATE_LOG_DIR") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs")
    return os.path.join(base, f"roll_gate_{now_ist():%Y-%m-%d}.jsonl")


def _prior(leg_key: str) -> Optional[Dict[str, Any]]:
    last = None
    try:
        with open(_log_path(), encoding="utf-8") as fh:
            for line in fh:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if row.get("leg") == leg_key:
                    last = row
    except OSError:
        return None
    return last


def record(decision: Dict[str, Any]) -> None:
    try:
        path = _log_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(decision) + "\n")
    except OSError:
        pass


def classify_flow(oi_change: float, oi: float, prem_change: float) -> str:
    """Read one strike from the short seller's side."""
    if oi <= 0 or abs(oi_change) * 100.0 / oi < MIN_OI_CHANGE_PCT or prem_change == 0:
        return "NEUTRAL"
    if oi_change > 0:
        return "WRITING" if prem_change < 0 else "LONG_BUILDUP"
    return "SHORT_COVERING" if prem_change > 0 else "LONG_UNWINDING"


def _chain_age_minutes(stamp: Optional[str]) -> Optional[float]:
    if not stamp:
        return None
    try:
        from datetime import datetime
        then = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
        now = now_ist()
        if then.tzinfo is None:
            now = now.replace(tzinfo=None)
        elif now.tzinfo is None:
            then = then.replace(tzinfo=None)
        return (now - then).total_seconds() / 60.0
    except ValueError:
        return None


def wide_rows(chain: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """One row per (expiry, strike) with ce_*/pe_* fields.

    The bridge stores one row per option side ({strike, option_type, oi, ltp, change_oi});
    rows that are already in the wide form are passed through.
    """
    merged: Dict[Any, Dict[str, Any]] = {}
    for r in chain or []:
        if not isinstance(r, dict):
            continue
        key = (str(r.get("expiry") or "")[:10], _num(r.get("strike")))
        row = merged.setdefault(key, {"expiry": key[0], "strike": key[1]})
        side = str(r.get("option_type") or "").lower()
        if side in ("ce", "pe"):
            for field in ("oi", "ltp", "change_oi"):
                row[f"{side}_{field}"] = r.get(field)
        else:
            row.update({k: v for k, v in r.items() if k not in ("expiry", "strike")})
    return list(merged.values())


STARVE_AFTER = 5
_STARVED_REASONS = ("no usable chain row", "option chain is stale")


def note_outcome(decision: Dict[str, Any]) -> tuple:
    """Track consecutive unusable-chain outcomes for the day.

    Returns (level for the per-leg line, starvation warning or None).
    """
    now = now_ist()
    path = os.path.join(os.path.dirname(_log_path()), f"roll_gate_starve_{now:%Y-%m-%d}.json")
    state = {"count": 0, "warned": False, "repeated": False}
    try:
        with open(path, encoding="utf-8") as fh:
            state.update(json.load(fh))
    except (OSError, ValueError, TypeError):
        pass
    starved = decision.get("action") == "LEGACY" and str(decision.get("reason", "")).startswith(_STARVED_REASONS)
    state["count"] = state["count"] + 1 if starved else 0
    warning = None
    if state["count"] >= STARVE_AFTER:
        late = now.hour >= 15
        if not state["warned"] or (late and not state["repeated"]):
            state["warned"] = True
            state["repeated"] = state["repeated"] or late
            warning = (f"[ROLL_GATE_STARVED] chain unusable for {state['count']} consecutive gate checks "
                       f"(last: {decision.get('reason')}) - check bridge budget / MCP chain source")
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(state, fh)
    except OSError:
        pass
    return ("DEBUG" if state["count"] > 3 else "INFO"), warning


def pick_new_strike(rows: List[Dict[str, Any]], opt: str, spot: float, old_strike: float,
                    t_years: float, iv: float, qty_min_credit: float = MIN_CREDIT) -> Optional[Dict[str, Any]]:
    """Nearest further-OTM strike with low delta and enough credit, preferably beyond the OI wall."""
    side = opt.lower()
    further = (lambda k: k > old_strike and k > spot) if opt == "CE" else (lambda k: k < old_strike and k < spot)
    wall = max(rows, key=lambda r: _num(r.get(f"{side}_oi")), default=None)
    wall_k = _num(wall.get("strike")) if wall and _num(wall.get(f"{side}_oi")) > 0 else 0.0
    ok = []
    for r in rows:
        k, ltp = _num(r.get("strike")), _num(r.get(f"{side}_ltp"))
        if not further(k) or ltp < qty_min_credit:
            continue
        sigma, src = OptionGreeksEngine.calculate_implied_volatility_with_source(spot, k, t_years, RISK_FREE, ltp, opt)
        sigma = sigma if src == "SOLVED" else iv
        d1 = (math.log(spot / k) + (RISK_FREE + 0.5 * sigma * sigma) * t_years) / (sigma * math.sqrt(t_years))
        nd = 0.5 * (1.0 + math.erf(d1 / math.sqrt(2.0)))
        delta = nd if opt == "CE" else 1.0 - nd
        if delta <= NEW_STRIKE_DELTA:
            beyond = not wall_k or (k >= wall_k if opt == "CE" else k <= wall_k)
            ok.append({"strike": k, "ltp": ltp, "delta": round(delta, 3), "beyond_wall": beyond})
    if not ok:
        return None
    ok.sort(key=lambda c: (not c["beyond_wall"], abs(c["strike"] - spot)))
    return ok[0]


def decide(leg: Dict[str, Any], spot: float, chain: List[Dict[str, Any]], chain_stamp: Optional[str],
           dte_days: float, delta: Optional[float], emergency: bool, fallback_iv: float,
           leg_key: str) -> Dict[str, Any]:
    """Return {action: HOLD|EXIT|ROLL|LEGACY, reason, ...}. Does not touch the book."""
    opt = str(leg.get("option_type", "")).upper()
    strike = _num(leg.get("strike_price"))
    out: Dict[str, Any] = {"at": now_ist().isoformat(timespec="seconds"), "leg": leg_key, "spot": spot,
                           "action": "LEGACY", "reason": "", "new_strike": None, "new_prem": None,
                           "flow": None, "streak": 0, "emergency": emergency, "delta": delta}

    expiry = str(leg.get("expiry_date") or "")[:10]
    all_rows = wide_rows(chain)
    rows = [r for r in all_rows if r["expiry"] == expiry]
    age = _chain_age_minutes(chain_stamp)
    side = opt.lower()
    row = next((r for r in rows if abs(_num(r.get("strike")) - strike) < 0.01), None)
    if not expiry or not rows or row is None or _num(row.get(f"{side}_oi")) <= 0 or _num(row.get(f"{side}_ltp")) <= 0:
        have = ", ".join(sorted({r["expiry"] for r in all_rows if r["expiry"]})) or "none"
        out["reason"] = (f"no usable chain row for this strike and expiry (leg {expiry or 'unknown'}; "
                         f"chain expiries: {have}; rows for leg expiry: {len(rows)})")
        return out
    if age is None or age > MAX_CHAIN_AGE_MIN:
        out["reason"] = "option chain is stale or has no timestamp"
        return out

    ltp = _num(row.get(f"{side}_ltp"))
    prior = _prior(leg_key)
    recent = bool(prior) and (_chain_age_minutes(prior.get("at")) or 1e9) <= 2 * MAX_CHAIN_AGE_MIN
    new_reading = not (recent and prior.get("chain_stamp") == chain_stamp)
    prev_ltp = _num(prior.get("ltp")) if recent else _num(leg.get("prev_prem"))
    if not new_reading:
        flow = prior.get("flow") or "NEUTRAL"
    else:
        flow = classify_flow(_num(row.get(f"{side}_change_oi")), _num(row.get(f"{side}_oi")),
                             ltp - prev_ltp if prev_ltp > 0 else 0.0)

    t_years = max(dte_days, 0.25) / 365.0
    iv, src = OptionGreeksEngine.calculate_implied_volatility_with_source(spot, strike, t_years, RISK_FREE, ltp, opt)
    if src != "SOLVED":
        iv = fallback_iv
    expected_move = spot * iv * math.sqrt(t_years)
    distance = (strike - spot) if opt == "CE" else (spot - strike)
    em = distance / expected_move if expected_move > 0 else 0.0
    d = abs(delta) if delta is not None else None

    adverse = flow in ("SHORT_COVERING", "LONG_BUILDUP") or bool(d is not None and d >= DELTA_ACT and flow != "WRITING")
    streak = (int(prior.get("streak", 0)) if recent else 0)
    if new_reading:
        streak = streak + 1 if adverse else 0
    out.update(flow=flow, streak=streak, ltp=ltp, iv=round(iv, 4), em_distance=round(em, 2),
               chain_stamp=chain_stamp, dte=dte_days)

    if emergency:
        why = "emergency (strike breached or premium 2x)"
    elif distance <= 0 or em < NEAR_EM:
        why = f"strike only {em:.2f} expected moves away"
    elif d is not None and d >= DELTA_ACT and flow != "WRITING":
        why = f"delta {d:.2f} without supporting writing"
    elif streak >= CONFIRM:
        why = f"{flow.replace('_', ' ').lower()} on {streak} consecutive readings"
    else:
        out.update(action="HOLD", reason=f"{flow.replace('_', ' ').lower()}, {em:.2f} expected moves away")
        return out

    new = pick_new_strike(rows, opt, spot, strike, t_years, iv)
    if new:
        out.update(action="ROLL", new_strike=new["strike"], new_prem=new["ltp"],
                   reason=f"{why}; {new['strike']:.0f} {opt} at delta {new['delta']:.2f} pays Rs {new['ltp']:.2f}"
                          + ("" if new["beyond_wall"] else " (inside the OI wall)"))
        return out
    # "No candidate" only means EXIT if the chain actually reaches the low-delta zone.
    edge = max(_num(r.get("strike")) for r in rows) if opt == "CE" else min(_num(r.get("strike")) for r in rows)
    reach = (edge - spot) if opt == "CE" else (spot - edge)
    if reach < 1.0 * expected_move:
        out["reason"] = f"{why}; chain too narrow to choose a new strike"
        return out
    out.update(action="EXIT", reason=f"{why}; no further strike pays Rs {MIN_CREDIT:.0f} at delta <= {NEW_STRIKE_DELTA}")
    return out
