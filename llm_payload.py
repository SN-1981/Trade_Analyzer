"""SA-06: LLM payload builders (structured KPI JSON first, markdown extraction as fallback).

Pure functions, no I/O. Callers handle logging; llm_market_analyst wraps every call.
"""
from __future__ import annotations

import json
import math
import re
from typing import Any, Dict, List, Optional, Tuple

from exchange_specs import roll_trigger_level
from report_view_model import build_view_model

TRAILER = "[...SA-06 payload minimised"
_KPI_PREFACE = "Interval KPIs (JSON, amounts in INR):"

Coverage = Dict[str, Dict[str, int]]  # {"kept": {section: tokens}, "dropped": {...}}


# ------------------------------------------------------------------ budget
def est_tokens(text: str) -> int:
    """~4 ASCII chars per token; each non-ASCII char (₹, Δ, emoji) counts as one."""
    wide = sum(1 for c in text if ord(c) > 127)
    return wide + (len(text) - wide + 3) // 4


def budget_tokens(cap_chars: int) -> int:
    return max(1, cap_chars // 4)


def trailer(dropped: List[str], note: str = "per-row tables omitted") -> str:
    tail = f"; dropped: {', '.join(dropped)}" if dropped else ""
    return f"{TRAILER}: {note}{tail}...]"


def cap_lines(text: str, budget: int) -> str:
    """Whole lines from the top that fit the budget. Never cuts mid-line."""
    out: List[str] = []
    used = 0
    for line in text.splitlines():
        cost = est_tokens(line + "\n")
        if used + cost > budget:
            break
        out.append(line)
        used += cost
    return "\n".join(out)


def cap_words(text: str, budget: int) -> str:
    """For one-paragraph text (feedback summary): cut at a word boundary."""
    if est_tokens(text) <= budget:
        return text
    out: List[str] = []
    used = 0
    for word in re.split(r"(\s+)", text):
        cost = est_tokens(word)
        if used + cost > budget:
            break
        out.append(word)
        used += cost
    return "".join(out).rstrip() + "\n" + trailer([], "feedback truncated")


# ------------------------------------------------------------------ KPI path
def _num(v: Any) -> Optional[float]:
    try:
        f = float(str(v).replace(",", "").replace("%", "")) if isinstance(v, str) else float(v)
    except (TypeError, ValueError):
        return None
    return round(f, 2) if math.isfinite(f) else None


def _d(v: Any) -> Dict[str, Any]:
    return v if isinstance(v, dict) else {}


def _dicts(v: Any) -> List[Dict[str, Any]]:
    return [x for x in v if isinstance(x, dict)] if isinstance(v, list) else []


def _clean(obj: Any) -> Any:
    """Drop None / empty values so absent data is absent, not a zero."""
    if isinstance(obj, dict):
        out = {k: _clean(v) for k, v in obj.items()}
        return {k: v for k, v in out.items() if v not in (None, "", {}, [])}
    if isinstance(obj, list):
        return [x for x in (_clean(v) for v in obj) if x not in (None, "", {}, [])]
    if isinstance(obj, float) and not math.isfinite(obj):
        return None
    return obj


def _short(text: Any, limit: int = 170) -> str:
    s = str(text or "").strip()
    return s if len(s) <= limit else s[:limit].rsplit(" ", 1)[0] + "…"


def _underlying(leg: Dict[str, Any]) -> str:
    raw = f"{leg.get('underlying') or ''} {leg.get('name') or ''}".upper()
    return "BANKNIFTY" if "BANK" in raw else "NIFTY"


def _headline(k: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "time": k.get("timestamp"), "interval": k.get("interval_num"), "date": k.get("session_date"),
        "alert": k.get("push_alert"), "feed": k.get("data_source"),
        "STALE_DATA": True if k.get("data_is_stale") else None,
    }


def _pnl(k: Dict[str, Any], vm: Dict[str, Any]) -> Dict[str, Any]:
    def book(prefix: str) -> Dict[str, Any]:
        return {f: _num(k.get(f"{prefix}_{f}")) for f in ("capital", "gross", "tax", "net", "roi")}

    return {
        "combined": {"net": _num(vm.get("net")), "gross": _num(vm.get("gross")), "tax": _num(vm.get("tax")),
                     "capital": _num(vm.get("cap")), "roi_pct": _num(vm.get("roi"))},
        "pillars": book("heavyweights"),
        "swings": book("swings"),
        "options": {
            "open_net": _num(k.get("options_net")), "realized_net": _num(k.get("realized_fno_net")),
            "combined_gross": _num(k.get("options_combined_gross")),
            "combined_tax": _num(k.get("options_combined_tax")),
            "combined_net": _num(vm.get("fno")),
            "mtd_realized_net": _num(k.get("realized_mtd_net")),
            "cumulative_realized_net": _num(k.get("realized_cumulative_net")),
        },
        "swings_realized_trades": len(_dicts(k.get("realized_swings"))) or None,
    }


def _greeks(k: Dict[str, Any]) -> Dict[str, Any]:
    g = _d(k.get("options_greeks"))
    if not _dicts(k.get("options_legs")):
        return {"note": "no open option legs"}
    return {
        "net_delta_shares": _num(g.get("net_delta")), "nifty_delta": _num(g.get("nifty_delta")),
        "banknifty_delta": _num(g.get("banknifty_delta")),
        "notional_delta_inr": _num(g.get("notional_delta_inr")), "delta_status": g.get("delta_status"),
        "theta_per_day_inr": _num(g.get("total_theta_daily_inr")),
        "gamma": g.get("total_gamma"), "gamma_verdict": g.get("gamma_verdict"),
        "vega_per_vol_point_inr": _num(g.get("total_vega_inr")),
    }


def _actions(k: Dict[str, Any]) -> Dict[str, Any]:
    directives = _dicts(_d(k.get("inter_interval_feedback")).get("options_directives"))
    rank = {"CRITICAL": 0, "OPPORTUNITY": 1, "WARNING": 2}
    directives = sorted(directives, key=lambda d: rank.get(str(d.get("severity")), 3))
    legs = [{"leg": d.get("leg"), "severity": d.get("severity"), "type": d.get("type"),
             "do": _short(d.get("recommendation") or d.get("reason"))} for d in directives[:6]]
    stocks: Dict[str, List[str]] = {}
    for s in _dicts(k.get("stock_decisions")):
        act = str(s.get("action_directive") or "")
        if act:
            stocks.setdefault(act, []).append(str(s.get("ticker") or ""))
    # HOLD names carry no decision: a count is enough.
    grouped = {a: (len(t) if a == "HOLD" else ", ".join(t)) for a, t in stocks.items()}
    return {"options": legs or "no directives",
            "options_not_listed": len(directives) - len(legs) if len(directives) > 6 else None,
            "stocks": grouped}


def _market(k: Dict[str, Any], vm: Dict[str, Any]) -> Dict[str, Any]:
    fb = _d(k.get("inter_interval_feedback"))
    regime = _d(fb.get("composite_regime"))
    comp = _d(regime.get("components"))
    snap = _d(k.get("derivatives_snapshot"))
    vol = _d(k.get("volatility_context"))
    call_wall, put_wall = _num(comp.get("call_wall")), _num(comp.get("put_wall"))
    # Without a live chain the engine stores default PCR / max-pain values: do not present them.
    chain = bool(call_wall or put_wall)
    vix = _num(vm.get("vix"))
    return {
        "nifty": {"spot": _num(k.get("nifty_spot")), "change": k.get("nifty_change")},
        "banknifty": {"spot": _num(k.get("banknifty_spot")), "change": k.get("banknifty_change"),
                      "pcr": _num(snap.get("bn_pcr_oi")), "max_pain": _num(snap.get("bn_max_pain"))},
        "india_vix": vix or None,
        "vix_percentile": _num(vol.get("vix_iv_percentile")),
        "expected_move_pts": _num(vol.get("expected_move_pts")),
        "nifty_pcr": _num(snap.get("pcr_oi")) if chain else None,
        "nifty_max_pain": _num(snap.get("max_pain_strike")) if chain else None,
        "nifty_call_wall": call_wall or None, "nifty_put_wall": put_wall or None,
        "option_chain": None if chain else "unavailable",
        "regime": regime.get("regime"), "regime_score": _num(regime.get("composite_score")),
        "guidance": regime.get("action_guidance"),
    }


def _technicals(k: Dict[str, Any]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for key in ("nifty", "banknifty"):
        t = _d(_d(k.get("technical_indicators")).get(key))
        if not t:
            continue
        if t.get("rsi") is None:
            out[key] = "NO_DATA"
            continue
        bb, vwap = _d(t.get("bollinger")), _d(t.get("vwap"))
        out[key] = {
            "bias": t.get("bias_badge"), "rsi": _num(t.get("rsi")),
            "bb_percent_b": _num(bb.get("percent_b")), "bb_upper": _num(bb.get("upper_band")),
            "bb_lower": _num(bb.get("lower_band")),
            "heikin_ashi": _d(t.get("heikin_ashi")).get("signal"),
            "vwap_spread_pct": _num(vwap.get("diff_pct")), "vwap_is_proxy": True if vwap.get("is_proxy") else None,
            "skew": t.get("strangle_skew"),
        }
    return out


def _cushion_pct(asset: Dict[str, Any]) -> Optional[float]:
    spot, floor = _num(asset.get("current_spot")), _num(asset.get("safe_floor"))
    return round((spot - floor) / spot * 100.0, 2) if spot and floor else None


def _cushion(k: Dict[str, Any]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    by_ticker = {str(s.get("ticker")): _num(s.get("cushion_pct")) for s in _dicts(k.get("stock_decisions"))}
    for label, key in (("pillars", "heavyweights"), ("swings", "swing_assets")):
        rows = []
        for a in _dicts(k.get(key)):
            t = str(a.get("ticker") or "")
            c = by_ticker.get(t) if by_ticker.get(t) is not None else _cushion_pct(a)
            if c is not None:
                rows.append((c, t))
        rows.sort()
        if rows:
            out[label] = {"positions": len(rows), "below_floor": sum(1 for c, _ in rows if c < 0),
                          "thinnest_cushion_pct": {t: c for c, t in rows[:3]}}
    comp = _d(_d(_d(k.get("inter_interval_feedback")).get("composite_regime")).get("components"))
    out["heavyweight_flow"] = {"score": _num(comp.get("heavyweights_score")),
                               "regime": comp.get("heavyweights_regime")}
    return out


def _sectors(k: Dict[str, Any]) -> Optional[str]:
    line = _d(k.get("sector_breadth")).get("line")
    diverged = _d(k.get("inter_interval_feedback")).get("sector_breadth_divergence")
    return f"{line}{' | sectors do not confirm the composite score' if diverged else ''}" if line else None


def _signed(v: float, unit: str = "") -> str:
    return f"{'+' if v >= 0 else '-'}{unit}{abs(v):,.0f}" if abs(v) >= 100 else f"{'+' if v >= 0 else '-'}{unit}{abs(v):,.2f}"


def _since_prev(k: Dict[str, Any]) -> Optional[str]:
    prev = _d(k.get("prev_kpis"))
    if not prev or prev.get("session_date") != k.get("session_date"):
        return None
    g, pg = _d(k.get("options_greeks")), _d(prev.get("options_greeks"))
    pairs = (
        ("Total Net", k.get("portfolio_total_net"), prev.get("portfolio_total_net"), "₹", ""),
        ("Options open Net", k.get("options_net"), prev.get("options_net"), "₹", ""),
        ("Net Δ", g.get("net_delta"), pg.get("net_delta"), "", " shs"),
        ("notional Δ", g.get("notional_delta_inr"), pg.get("notional_delta_inr"), "₹", ""),
        ("Theta", g.get("total_theta_daily_inr"), pg.get("total_theta_daily_inr"), "₹", "/day"),
        ("Nifty", k.get("nifty_spot"), prev.get("nifty_spot"), "", " pts"),
        ("Bank Nifty", k.get("banknifty_spot"), prev.get("banknifty_spot"), "", " pts"),
    )
    parts = [f"{label} {_signed(a - b, unit)}{suffix}"
             for label, now, then, unit, suffix in pairs
             for a, b in [(_num(now), _num(then))] if a is not None and b is not None]
    return f"vs {prev.get('timestamp')}: " + "; ".join(parts) if parts else None


def _exemplars(k: Dict[str, Any], limit: int = 3) -> List[str]:
    """Up to `limit` rows: legs closest to their roll trigger first, then the biggest stock movers."""
    greeks = {str(g.get("name")): g for g in _dicts(_d(k.get("options_greeks")).get("legs"))}
    legs: List[Tuple[float, str]] = []
    for leg in _dicts(k.get("options_legs")):
        name = str(leg.get("name") or "")
        strike = _num(leg.get("strike_price")) or 0.0
        und = _underlying(leg)
        spot = _num(k.get("banknifty_spot" if und == "BANKNIFTY" else "nifty_spot")) or 0.0
        opt = str(leg.get("option_type") or ("CE" if "CE" in name.upper() else "PE")).upper()
        if strike <= 0 or spot <= 0:
            continue
        trigger = roll_trigger_level(und, strike, opt)
        room = trigger - spot if opt == "CE" else spot - trigger
        entry, curr = _num(leg.get("entry_prem")), _num(leg.get("curr_prem"))
        decay = f", decay {(entry - curr) / entry * 100:+.1f}%" if entry and curr is not None else ""
        delta = _num(_d(greeks.get(name)).get("contract_delta"))
        delta_s = f", delta {delta:+.2f}" if delta is not None else ""
        state = f"{room:,.0f} pts to" if room >= 0 else f"{-room:,.0f} pts PAST"
        legs.append((room / spot, f"{name}: premium {entry} -> {curr}{decay}{delta_s}, {state} roll trigger {trigger:,.0f}"))

    prev = _d(k.get("prev_kpis"))
    prev_spot = {str(a.get("ticker")): _num(a.get("current_spot"))
                 for key in ("heavyweights", "swing_assets") for a in _dicts(prev.get(key))}
    movers: List[Tuple[int, float, str]] = []
    for key in ("heavyweights", "swing_assets"):
        for a in _dicts(k.get(key)):
            t, spot = str(a.get("ticker") or ""), _num(a.get("current_spot"))
            base, label, has_prev = prev_spot.get(t), "since last interval", 1
            if not base or spot == base:
                base, label, has_prev = _num(a.get("entry_price") or a.get("callout_price")), "since entry", 0
            if spot and base:
                chg = (spot / base - 1.0) * 100.0
                movers.append((has_prev, abs(chg), f"{t}: {chg:+.2f}% {label}, spot {spot:,.2f}"))

    leg_lines = [s for _, s in sorted(legs)]
    mover_lines = [s for _, _, s in sorted(movers, reverse=True)]
    n_legs = min(len(leg_lines), limit - 1 if mover_lines else limit)
    return leg_lines[:n_legs] + mover_lines[:limit - n_legs]


REQUIRED_SECTIONS = ("headline", "pnl", "greeks")


def build_kpi_payload(kpis: Any, budget: int) -> Tuple[Optional[str], Coverage, str]:
    """(payload, coverage, reason). payload is None when the KPIs cannot be trusted."""
    coverage: Coverage = {"kept": {}, "dropped": {}}
    vm = build_view_model(kpis)
    if vm is None:
        return None, coverage, "KPIs unavailable"
    if _num(kpis.get("portfolio_total_net")) is None:
        return None, coverage, "no combined-total"
    if _dicts(kpis.get("options_legs")) and not _d(kpis.get("options_greeks")):
        return None, coverage, "no Greeks aggregate"

    builders = (  # priority order: what the four prompt bullets need comes first
        ("headline", lambda: _headline(kpis)), ("greeks", lambda: _greeks(kpis)),
        ("pnl", lambda: _pnl(kpis, vm)), ("actions", lambda: _actions(kpis)),
        ("technicals", lambda: _technicals(kpis)), ("market", lambda: _market(kpis, vm)),
        ("cushion", lambda: _cushion(kpis)), ("since_prev", lambda: _since_prev(kpis)),
        ("exemplars", lambda: _exemplars(kpis)),
        ("sectors", lambda: _sectors(kpis)),  # last: first to be dropped under budget pressure
    )
    doc: Dict[str, Any] = {}

    def render(d: Dict[str, Any]) -> str:
        return _KPI_PREFACE + "\n" + json.dumps(d, ensure_ascii=False, separators=(",", ":"), default=str)

    for name, build in builders:
        value = _clean(build())
        if value in (None, "", {}, []):
            continue
        cost = est_tokens(json.dumps({name: value}, ensure_ascii=False, separators=(",", ":"), default=str))
        if est_tokens(render({**doc, name: value})) <= budget:
            doc[name] = value
            coverage["kept"][name] = cost
        else:
            coverage["dropped"][name] = cost

    missing = [s for s in REQUIRED_SECTIONS if s not in doc]
    if missing:
        return None, coverage, f"required section(s) do not fit: {', '.join(missing)}"
    return render(doc) + "\n" + trailer(list(coverage["dropped"]), "structured KPIs"), coverage, ""


# ------------------------------------------------------------------ markdown path
_KEYWORDS = re.compile(r"Theta|Gamma|India VIX|\bPCR\b|Max Pain|Put Wall|Call Wall|Net Δ|Net Delta")
_TOTAL_ROWS = ("| **TOTAL", "| **SESSION")


def _block(lines: List[str], start: int) -> List[int]:
    """Indices from a heading up to the next divider or same/higher-level heading."""
    level = len(lines[start]) - len(lines[start].lstrip("#"))
    idx = [start]
    for i in range(start + 1, len(lines)):
        s = lines[i].strip()
        if s == "---" or (s.startswith("#") and len(s) - len(s.lstrip("#")) <= level):
            break
        if s and not s.startswith("```") and not s.startswith("*(Verified"):
            idx.append(i)
    return idx


def _units(lines: List[str]) -> List[Tuple[int, str, List[int]]]:
    """(priority, name, line indices). A unit is kept or dropped as a whole."""
    units: List[Tuple[int, str, List[int]]] = []
    heading = header_row = None
    for i, raw in enumerate(lines):
        s = raw.strip()
        u = s.upper()
        if s.startswith("#"):
            heading = i
            if i == 0 or s.startswith("# "):
                units.append((0, "title", [i]))
            elif "FLASH" in u:
                units.append((1, "flash", _block(lines, i)))
            elif "COMBINED PORTFOLIO" in u:
                units.append((2, "portfolio_totals", _block(lines, i)))
            elif "OPTION GREEKS" in u:
                block = _block(lines, i)
                table = [j for j in block if lines[j].startswith("|")]
                keep = table[:1] + [j for j in table if lines[j].startswith("| **TOTAL")]
                units.append((3, "greeks", [i] + keep + [j for j in block if lines[j].startswith("* ")]))
            elif "ACTION SUMMARY" in u:
                # Actions and risk only: "what changed" repeats the feedback summary, sent separately.
                block, skip = [], False
                for j in _block(lines, i):
                    if lines[j].startswith("#"):
                        skip = not any(t in lines[j].upper() for t in ("ACTION", "RISK NOW"))
                    if not skip:
                        block.append(j)
                units.append((4, "action_summary", block))
            elif "TECHNICAL DIRECTIONAL" in u:
                units.append((4, "technicals", _block(lines, i)))
            elif "MARKET RADAR" in u:
                units.append((7, "market_radar", _block(lines, i)))
            elif "DERIVATIVES" in u and "SURFACE" in u:
                block = _block(lines, i)
                first: List[int] = []
                for j in block[1:]:
                    if lines[j].startswith("|"):
                        first.append(j)
                    elif first:
                        break
                units.append((8, "derivatives", [i] + first))
        elif s.startswith("**Trading Session"):
            units.append((0, "title", [i]))
        elif s.startswith("|"):
            if i == 0 or not lines[i - 1].startswith("|"):
                header_row = i
            if s.startswith(_TOTAL_ROWS) and "PAPER" not in u and "GREEKS" not in u:
                label = s.split("**")[1] if "**" in s else "total"
                idx = [x for x in (heading, header_row, i) if x is not None]
                units.append((5, label.split("(")[0].strip().lower(), idx))
        elif s.startswith(("* **Combined", "**Total Portfolio", "**Aggregate", "* **Total Portfolio", "* **Aggregate")):
            units.append((2 if "Portfolio" in s or "Aggregate" in s else 5, "combined_line", [i]))
        elif s.startswith(("ACTION:", "NO ACTION")):
            units.append((1, "flash", [i]))
        elif _KEYWORDS.search(s):
            units.append((9, "keyword_lines", [i]))
    return units


def extract_markdown(md: str, budget: int) -> Tuple[str, Coverage]:
    lines = md.splitlines()
    costs = [est_tokens(x + "\n") for x in lines]
    chosen: set = set()
    used = 0
    coverage: Coverage = {"kept": {}, "dropped": {}}
    for _, name, idx in sorted(_units(lines), key=lambda u: u[0]):  # stable: document order within a priority
        new = [i for i in dict.fromkeys(idx) if i not in chosen]
        if not new:
            continue
        cost = sum(costs[i] for i in new)
        bucket = "kept" if used + cost <= budget else "dropped"
        if bucket == "kept":
            chosen.update(new)
            used += cost
        coverage[bucket][name] = coverage[bucket].get(name, 0) + cost
    body = "\n".join(lines[i] for i in sorted(chosen))
    return body + "\n" + trailer(list(coverage["dropped"])), coverage


def missing_essentials(payload: str, source: str) -> List[str]:
    """P3 guard: which essentials the extractor failed to carry over."""
    missing = []
    if not re.search(r"(?m)^#{1,4} ", payload):
        missing.append("section header")
    if not re.search(r"(?m)^(\| \*\*(TOTAL|SESSION)|\s*(\* )?\*\*(Combined|Total Portfolio|Aggregate))|Combined (Index|Equity|Options)", payload):
        missing.append("combined total")
    greeks = re.compile(r"PORTFOLIO GREEKS|Net Delta|Net Δ|Theta", re.I)
    if greeks.search(source) and not greeks.search(payload):
        missing.append("Greeks aggregate")
    return missing


# ------------------------------------------------------------------ cache key
def stable_form(text: str) -> str:
    """Payload minus clock times and interval numbers, so an unchanged market hashes the same."""
    s = re.sub(r'"interval":\s*\d+,?', "", text)
    s = re.sub(r"Interval #\d+ / \d+", "", s)
    return re.sub(r"\b\d{1,2}:\d{2}(:\d{2})?(\s?[AP]M)?\b", "", s)
