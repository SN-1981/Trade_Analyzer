"""SA-15: typed ViewModel from the interval JSON for the priority layer.

build_view_model(kpis) converts the runner's interval_kpis dict (the same
dict serialised to current_interval.json) into the display-shaped dict
report_priority_layer.parse_report() produces -- table cells as
pre-formatted strings in the canonical markdown formats -- so every
_sec_* renderer produces byte-identical output from either source.

Contract: never raises; returns None unless the payload is recognisable
interval KPIs (caller falls back to markdown parsing). Stdlib only.
"""
from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any, Dict, List, Optional

import logging

_log = logging.getLogger("sutrana.report_view_model")

from exchange_specs import option_status, roll_trigger_level

from ist_clock import now_ist  # sweep: single IST clock

_LEDGER_KEYS = ("options_legs", "heavyweights", "swing_assets")


def _f(v: Any, default: float = 0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _f_pct(v: Any) -> float:
    """ROI values arrive as formatted text ('+3.45%'); float() alone reads them as 0."""
    return _f(v.replace("%", "").replace(",", "") if isinstance(v, str) else v)


def _inr(v: float) -> str:
    return ("+" if v >= 0 else "−") + "₹" + f"{abs(v):,.2f}"


def _pct(v: float) -> str:
    return ("+" if v >= 0 else "−") + f"{abs(v):.2f}%"


def _price(v: float) -> str:
    return f"₹{v:,.2f}"


def _expiry_disp(iso: str) -> str:
    try:
        return datetime.strptime(str(iso or "")[:10], "%Y-%m-%d").strftime("%d-%b-%Y")
    except (TypeError, ValueError):
        return str(iso or "")[:10]


def _entered_disp(iso_ts: str) -> str:
    try:
        return datetime.strptime(str(iso_ts or "")[:19], "%Y-%m-%d %H:%M:%S").strftime("%d-%b %H:%M")
    except (TypeError, ValueError):
        return str(iso_ts or "")[:16]


def _days_active(asset: Dict[str, Any]) -> int:
    v = asset.get("days_active")
    if v is None:
        return 0
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return 0


def _roll_trigger_text(name: str, strike: float, opt_type: str) -> str:
    if strike <= 0:
        m = re.search(r"(\d[\d,]+)\s*(?:CE|PE)", name.upper())
        strike = _f(m.group(1).replace(",", "")) if m else 0.0
    if strike <= 0:
        return "Roll trigger unavailable)"
    sign = "≥" if opt_type == "CE" else "≤"
    return f"Roll if Spot {sign} ₹{roll_trigger_level(name, strike, opt_type):,.0f} / Δ≥0.35)"


def _option_badge(leg: Dict[str, Any], greek: Optional[Dict[str, Any]]) -> str:
    """Canonical badge text (mirrors build_options_matrix_table precedence:
    EXPIRY_SETTLE > HARVEST_READY > NEW_ENTRY > HOLD_DECAY > WATCH_DEFENSE).
    NEW_ENTRY is time-relative; the VM cannot know 'now' honestly, so the
    status token falls back to HOLD_DECAY -- the markdown path remains
    authoritative for the detailed table, the priority layer needs the
    HARVEST/tier token + roll trigger, both preserved here."""
    entry = _f(leg.get("entry_prem"))
    curr = _f(leg.get("curr_prem"), entry)
    margin = _f(leg.get("min_margin_inr") or leg.get("margin"))
    tot_decay = ((entry - curr) / entry) * 100.0 if entry > 0 else 0.0
    net_pnl = (entry - curr) * _f(leg.get("lot_qty"), 1.0)
    opt_type = str(leg.get("option_type") or ("CE" if "CE" in str(leg.get("name") or "").upper() else "PE")).upper()
    trig = _roll_trigger_text(str(leg.get("name") or ""), _f(leg.get("strike_price")), opt_type)
    status = option_status(tot_decay, net_pnl, margin)
    icon = {"HARVEST_READY": "🟠", "HOLD_DECAY": "🟢"}.get(status, "🟡")
    return f"{icon} {status} ({trig}"


def _greek_row(leg: Dict[str, Any], greek: Optional[Dict[str, Any]]) -> List[str]:
    """Greeks-table cells in canonical markdown formats (12 cells).
    Priority layer reads: [0]name [3]IV [4]away [5]P(ITM) [6]P(touch)
    [7]delta [8]gamma [9]theta/day [11]vega -- layout mirrors
    options_greeks.render_markdown_greeks_table columns."""
    g = greek or {}
    name = str(leg.get("name") or g.get("name") or "")
    strike = _f(g.get("strike", leg.get("strike_price")))
    spot = _f(g.get("spot_ref"))
    return [
        name,
        f"{strike:,.0f}",
        _price(spot),
        f"{_f(g.get('iv_pct')):.1f}%",
        f"{_f(g.get('breakeven_distance_pts')):+,.0f} pts",
        f"{_f(g.get('prob_itm_expiry')) * 100:.1f}%",
        f"{_f(g.get('prob_touch')) * 100:.1f}%",
        f"{_f(g.get('contract_delta')):+.2f}",
        f"{_f(g.get('contract_gamma')):.4f}",
        f"₹{_f(g.get('contract_theta_daily')):+,.2f}",
        f"{_f(g.get('contract_vega_1pct')):+.2f}",
        str(g.get("risk_badge") or ""),
    ]


def build_view_model(kpis: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Interval-KPI dict -> priority-layer display dict, or None (fallback)."""
    try:
        if not isinstance(kpis, dict) or not any(k in kpis for k in _LEDGER_KEYS):
            return None
        legs = [l for l in (kpis.get("options_legs") or []) if isinstance(l, dict)]
        greeks_root = kpis.get("options_greeks") or {}
        greek_by_key: Dict[Any, Dict[str, Any]] = {}
        for gl in (greeks_root.get("legs") or []):
            if isinstance(gl, dict):
                greek_by_key[(str(gl.get("name") or ""), str(gl.get("expiry_date") or "")[:10])] = gl
                greek_by_key.setdefault((str(gl.get("name") or ""), ""), gl)

        def _greek_for(leg: Dict[str, Any]) -> Optional[Dict[str, Any]]:
            key = (str(leg.get("name") or ""), str(leg.get("expiry_date") or "")[:10])
            return greek_by_key.get(key) or greek_by_key.get((key[0], ""))

        opt_rows: List[List[str]] = []
        # The engine does not store tax on the leg: apportion the book's tax over
        # the winning legs, the same way the full report does.
        _leg_gross = lambda l: (_f(l.get("entry_prem")) - _f(l.get("curr_prem"), _f(l.get("entry_prem")))) * int(_f(l.get("lot_qty")) or 0)
        pos_gross = sum(max(0.0, _leg_gross(l)) for l in legs)
        book_tax = _f(kpis.get("options_tax"))
        for leg in legs:
            entry, prev = _f(leg.get("entry_prem")), _f(leg.get("prev_prem"))
            curr = _f(leg.get("curr_prem"), entry)
            qty = int(_f(leg.get("lot_qty")) or 0)
            margin = _f(leg.get("min_margin_inr") or leg.get("margin"))
            gross = (entry - curr) * qty
            tax = round(book_tax * gross / pos_gross, 2) if gross > 0 and pos_gross > 0 and book_tax > 0 else 0.0
            opt_rows.append([
                str(leg.get("name") or ""),
                _expiry_disp(str(leg.get("expiry_date") or "")),
                _entered_disp(leg.get("entered_at") or leg.get("updated_at") or ""),
                _price(margin) if margin else "—",
                str(qty),
                f"{_price(entry)} → {_price(curr)}",
                _pct(((prev - curr) / prev) * 100.0 if prev > 0 else 0.0),
                _pct(((entry - curr) / entry) * 100.0 if entry > 0 else 0.0),
                _inr(gross), _inr(tax), _inr(gross - tax),
                _option_badge(leg, _greek_for(leg)),
            ])
        opt_net = _f(kpis.get("options_net"))
        opt_rows_total = [
            "TOTAL / OPTIONS BOOK", "—", "—",
            _price(sum(_f(l.get("min_margin_inr")) for l in legs)),
            str(sum(int(_f(l.get("lot_qty"))) for l in legs)), "—",
            _pct(0.0), _pct(0.0),
            _inr(_f(kpis.get("options_gross"))), _inr(_f(kpis.get("options_tax"))),
            _inr(opt_net), "ACTIVE_STRANGLE",
        ]
        return _build_rest(kpis, legs, _greek_for, opt_rows, opt_rows_total, opt_net)
    except (TypeError, ValueError, KeyError) as e:
        # SA-43: specific exception handling - do not silently swallow programming defects
        _log.exception("build_view_model: data parsing error, falling back to markdown")
        return None


def _build_rest(kpis, legs, _greek_for, opt_rows, opt_rows_total, opt_net):
    """Heavyweights/swings/decisions/directives/paper/identity fields."""
    greeks_root = kpis.get("options_greeks") or {}
    fb = kpis.get("inter_interval_feedback") or {}

    closed_src = [t for t in (kpis.get("realized_options_trades") or []) if isinstance(t, dict)]
    closed_rows: List[List[str]] = []
    closed_pos = sum(max(0.0, _f(t.get("gross_pnl"))) for t in closed_src)
    closed_tax = _f(kpis.get("options_combined_tax")) - _f(kpis.get("options_tax")) if "options_combined_tax" in kpis else 0.0
    for t in closed_src:
        entry, exitp = _f(t.get("entry_prem")), _f(t.get("exit_prem"))
        qty = int(_f(t.get("lot_qty")) or 0)
        gross = _f(t.get("gross_pnl"), (entry - exitp) * qty)
        tax = round(closed_tax * gross / closed_pos, 2) if gross > 0 and closed_pos > 0 and closed_tax > 0 else 0.0
        reason = str(t.get("close_reason") or "")
        badge = f"🔄 ROLLED_OUT ({reason})" if "ROLL" in reason.upper() else f"🔴 EXIT ({reason})"
        closed_rows.append([
            str(t.get("leg_name") or t.get("name") or ""),
            _expiry_disp(str(t.get("expiry_date") or "")),
            str(qty),
            f"{_price(entry)} → {_price(exitp)}",
            _inr(gross), _inr(tax), _inr(gross - tax), badge,
            str(t.get("closed_at") or ""),
        ])
    closed_total_row = [
        f"SESSION CLOSED TOTAL ({len(closed_rows)} Legs)", "—", "—", "—",
        _inr(sum(_f(t.get("gross_pnl")) for t in closed_src)),
        _inr(closed_tax),
        _inr(sum(_f(t.get("net_pnl")) for t in closed_src)),
        "NET_OF_LOSS_TAX_31.2%", "—",
    ]

    hv_rows: List[List[str]] = []
    for a in (kpis.get("heavyweights") or []):
        if not isinstance(a, dict):
            continue
        entry = _f(a.get("entry_price") or a.get("callout_price"))
        spot = _f(a.get("current_spot"))
        ret = ((spot / entry) - 1.0) * 100.0 if entry > 0 else 0.0
        cap = _f(a.get("capital_inr"), 100000.0)
        gross = cap * ret / 100.0
        tax = _f(a.get("tax"))
        hv_rows.append([
            str(a.get("ticker") or ""), str(a.get("asset_type") or "HEAVYWEIGHT"),
            str(a.get("callout_date") or "n/a"), str(_days_active(a)),
            _price(_f(a.get("callout_price") or entry)), _price(spot),
            _pct(ret), _price(cap), _inr(gross), _inr(tax), _inr(gross - tax),
            _price(_f(a.get("safe_floor"))), f"{spot - _f(a.get('safe_floor')):+,.2f} pts",
            f"`{a.get('status') or a.get('action') or 'INTACT'}`",
        ])
    hv_total = [
        "TOTAL / INDEX PILLARS", "—", "—", "—", "—", "—",
        _pct(_f_pct(kpis.get("heavyweights_roi"))), _price(_f(kpis.get("heavyweights_capital"))),
        _inr(_f(kpis.get("heavyweights_gross"))), _inr(_f(kpis.get("heavyweights_tax"))),
        _inr(_f(kpis.get("heavyweights_net"))), "—", "—", "CORE_HOLD",
    ]

    sw_rows: List[List[str]] = []
    for a in (kpis.get("swing_assets") or []):
        if not isinstance(a, dict):
            continue
        entry, spot = _f(a.get("entry_price")), _f(a.get("current_spot"))
        cap = _f(a.get("capital_inr"), 100000.0)
        qty = int(cap / entry) if entry > 0 else 0
        target = _f(a.get("target_price")) or round(entry * 1.18, 2)
        prog = ((spot - entry) / (target - entry) * 100.0) if target > entry else 0.0
        gross = (spot - entry) * qty
        tax = _f(a.get("tax"))
        sw_rows.append([
            str(a.get("ticker") or ""), str(a.get("callout_date") or "n/a"),
            str(_days_active(a)), _price(cap), str(qty), _price(entry), _price(spot),
            f"{_price(target)} (+18%)", f"{prog:.1f}%",
            _inr(gross), _inr(tax), _inr(gross - tax),
            _pct(((spot / entry) - 1.0) * 100.0 if entry > 0 else 0.0),
            f"`{a.get('status') or a.get('action') or 'ACTIVE'}`",
        ])
    sw_total = [
        "TOTAL / SWING EQUITIES", "—", "—", _price(_f(kpis.get("swings_capital"))),
        "—", "—", "—", "—", "—",
        _inr(_f(kpis.get("swings_gross"))), _inr(_f(kpis.get("swings_tax"))),
        _inr(_f(kpis.get("swings_net"))), _pct(_f_pct(kpis.get("swings_roi"))), "ACTIVE_SWINGS",
    ]


    mat: Dict[str, List[str]] = {}
    for d in (kpis.get("stock_decisions") or []):
        if not isinstance(d, dict):
            continue
        tk = str(d.get("ticker") or "")
        if not tk:
            continue
        mat[tk] = [
            tk, str(d.get("asset_type") or ""), _price(_f(d.get("current_spot"))),
            f"{_f(d.get('cushion_pct')):+.1f}%", f"{_f(d.get('target_progress_pct')):.1f}% Met",
            f"{_f(d.get('composite_score')):+.1f}", f"`{d.get('action_directive') or ''}`",
            str(d.get("rationale") or ""), str(d.get("risk_bucket") or ""),
        ]

    dirs = [
        (str(d.get("leg") or ""), str(d.get("type") or ""),
         str(d.get("reason") or ""), str(d.get("recommendation") or ""))
        for d in (fb.get("options_directives") or []) if isinstance(d, dict)
    ]

    paper_rows: List[List[str]] = []
    for p in (kpis.get("paper_horizon_book") or []):
        if not isinstance(p, dict):
            continue
        paper_rows.append([
            str(p.get("name") or ""), str(p.get("horizon_tag") or ""),
            str(p.get("execution_mode") or "PAPER"), str(p.get("expiry_date") or "")[:10],
            str(int(_f(p.get("lot_qty")) or 0)),
            f"{_price(_f(p.get('entry_prem')))} → {_price(_f(p.get('curr_prem')))}",
            str(p.get("exit_reason") or ""),
        ])

    vc = kpis.get("volatility_context") or {}
    macro = kpis.get("macro_vix_regime") or {}
    sess = str(kpis.get("session_date") or "")
    dd = now_ist().date()
    for _fmt in ("%A, %d-%B-%Y", "%Y-%m-%d", "%d-%B-%Y"):
        try:
            dd = datetime.strptime(sess.strip()[:24], _fmt).date()
            break
        except (TypeError, ValueError):
            continue
    cap = _f(kpis.get("portfolio_total_capital"))
    net = _f(kpis.get("portfolio_total_net"))

    # Older JSON has no combined keys: keep the previous open-legs figures, and leave
    # the closed-trade totals to the markdown parse instead of overwriting them with 0.
    combined = kpis.get("options_combined_net")
    has = combined is not None
    fno = _f(combined) if has else opt_net
    total_net = net + (_f(combined) - opt_net) if has else net
    if has:
        closed_total_row[4] = _inr(_f(kpis.get("options_combined_gross")) - _f(kpis.get("options_gross")))
        closed_total_row[5] = _inr(_f(kpis.get("options_combined_tax")) - _f(kpis.get("options_tax")))
        closed_total_row[6] = _inr(_f(kpis.get("realized_fno_net")))

    return {
        "T": "",
        "time": str(kpis.get("timestamp") or ""),
        "n": int(_f(kpis.get("interval_num"))),
        "of": int(_f(kpis.get("day_interval_total")) or 0),
        "date": sess, "dd": dd.strftime("%d-%b"), "day": dd, "mn": 0,
        "dt": (dd.isoformat(), 0),
        "nifty": (_f(kpis.get("nifty_spot")), _f(kpis.get("nifty_change"))),
        "bank": (_f(kpis.get("banknifty_spot")), _f(kpis.get("banknifty_change"))),
        "flash": str(kpis.get("push_alert") or ""),
        "net": total_net, "roi": (total_net / cap * 100.0 if cap > 0 else 0.0), "cap": cap,
        "gross": _f(kpis.get("heavyweights_gross")) + _f(kpis.get("swings_gross")) + _f(kpis.get("options_combined_gross" if has else "options_gross")),
        "tax": _f(kpis.get("heavyweights_tax")) + _f(kpis.get("swings_tax")) + _f(kpis.get("options_combined_tax" if has else "options_tax")),
        "pil": _f(kpis.get("heavyweights_net")), "sw": _f(kpis.get("swings_net")),
        "fno": fno, "fno_open": opt_net, "fno_real": _f(kpis.get("realized_fno_net")),
        "dn": _f(greeks_root.get("notional_delta_inr")),
        "theta": _f(greeks_root.get("total_theta_daily_inr")), "sl1": 0.0,
        "vix": _f(macro.get("india_vix") if macro.get("india_vix") is not None else vc.get("india_vix")),
        "vixp": _f(vc.get("vix_iv_percentile") if vc.get("vix_iv_percentile") is not None else macro.get("vix_percentile")),
        "mv": _f(vc.get("expected_move_pts")),
        "score": _f((fb.get("composite_regime") or {}).get("composite_score")),
        "regime": str((fb.get("composite_regime") or {}).get("regime") or "n/a"),
        "pre": None, "floor": {},
        "opt": opt_rows, "closed": closed_rows, "pill": hv_rows, "swg": sw_rows,
        "pt": hv_total, "st": sw_total, "ot": opt_rows_total, "ct": closed_total_row if has else [],
        "mat": mat, "act": [], "paper": paper_rows,
        "greek": {r[0]: r for r in (_greek_row(l, _greek_for(l)) for l in legs)},
        "stress": {}, "spct": {}, "dirs": dirs, "tech": [],
        "x": {k: None for k in (
            "breadth", "mix", "cor", "der", "fib", "th", "wall", "brent", "us10",
            "dxy", "setl", "feed", "ivf", "warn", "slo", "heal", "score", "pring")},
    }

