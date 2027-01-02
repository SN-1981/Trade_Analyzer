"""Phone-first sections of the one-minute report that carry the full report's useful content.

Every section reads data the engine already produced and returns "" when it has none.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Tuple

from report_priority_layer import (_E, _INK, _MUT, _NEG, _POS, _WARN, _c, _card, _category, _col, _inr, _n, _num, _pc)

WATCH_PCT = 5.0


def _table(rows: List[str]) -> str:
    return f'<table width="100%" cellpadding="0" cellspacing="0" border="0">{"".join(rows)}</table>'


def _row(left: str, right: str, sub: str = "", bg: str = "") -> str:
    style = f"padding:5px 6px;border-bottom:1px solid #f1f5f9;font-size:13px;{f'background:{bg};' if bg else ''}"
    small = f'<div style="font-size:11px;color:{_MUT};">{sub}</div>' if sub else ""
    return f'<tr><td valign="top" style="{style}">{left}{small}</td><td valign="top" align="right" style="{style}">{right}</td></tr>'


def split_advisories(D: Dict[str, Any], kpis: Any) -> List[Tuple[str, str]]:
    """Take warnings the engine does not execute out of the action list.

    Only CRITICAL (or booked/failed) directives stay as actions. Returns (leg, text) for the rest.
    """
    raw = ((kpis or {}).get("inter_interval_feedback") or {}).get("options_directives") or []
    advice: Dict[str, str] = {}
    for d in raw:
        kind, rec = str(d.get("type", "")), str(d.get("recommendation", ""))
        if str(d.get("severity")) == "CRITICAL" or "HARVEST" in kind:
            continue
        if rec.startswith("PROACTIVE") or rec.startswith("HOLD "):
            advice[str(d.get("leg"))] = re.sub(r"^PROACTIVE DEFENSE: |\s*Do NOT wait for ITM breach\.", "", rec)
    D["dirs"] = [x for x in D["dirs"] if x[0] not in advice]
    return list(advice.items())


def headline(D, Q) -> str:
    orders = [q for q in Q if q[0] <= 3 and q[1] != "Expiry today"]
    bias = D["regime"].replace("_", " ").lower() if D["regime"] != "n/a" else ""
    legs = [q for q in orders if q[2].startswith(("Nifty", "Bank Nifty"))]
    parts = [f"{len(orders)} order{'s' if len(orders) != 1 else ''} to act on" if orders else "Nothing to trade"]
    if D["opt"] and not legs:
        parts.append(f"hold all {len(D['opt'])} option legs")
    if bias:
        parts.append(f"bias {bias} ({D['score']:+.0f} of 100)")
    return (f'<div style="font-size:15px;font-weight:800;margin:0 0 12px;padding:10px 12px;background:#eff6ff;'
            f'border-radius:8px;">{_E("; ".join(parts))}.</div>')


def levels(D, kpis) -> str:
    """One price ladder per index: short strikes, roll triggers, OI walls, max pain and spot."""
    k = kpis or {}
    snap = k.get("derivatives_snapshot") or {}
    wall = D["x"].get("wall")
    cards = []
    for name, key, pre in (("Nifty", "nifty", "nifty"), ("Bank Nifty", "bank", "banknifty")):
        spot = float(k.get(pre + "_spot") or D[key][0] or 0.0)
        legs = [r for r in D["opt"] if r[0].startswith(name)]
        if not spot or not legs:
            continue
        lv: List[Tuple[float, str, str, str, str]] = []  # price, label, sub, note, background
        for r in legs:
            m = re.search(r"([\d,]+) (CE|PE)$", r[0])
            if not m:
                continue
            strike, typ = _num(m.group(1)), m.group(2)
            net = _num(r[10])
            now = r[5].split("→")[-1].strip()
            lv.append((strike, f"<b>Short {typ}</b>", f"{_E(r[1])} · now {_E(now)}", _c(net, _inr(net), True), "#f8fafc"))
            t = re.search(r"Spot ([≤≥]) ₹([\d,]+)", r[11])
            if t:
                lv.append((_num(t.group(2)), f'<span style="color:{_WARN};">Roll {typ} here</span>', "", "", "#fffbeb"))
        if name == "Nifty" and wall:
            lv += [(_num(wall[2]), "Call wall (heaviest OI)", "", "", ""), (_num(wall[1]), "Put wall (heaviest OI)", "", "", "")]
        pain = float(snap.get("max_pain_strike" if name == "Nifty" else "bn_max_pain") or 0.0)
        if pain:
            lv.append((pain, "Max pain", "", "", ""))
        lv.append((spot, f'<b style="color:#ffffff;">{name.upper()} NOW</b>', "", "", _INK))
        rows = []
        for price, label, sub, note, bg in sorted(lv, key=lambda x: -x[0]):
            is_spot = bg == _INK
            price_txt = f'<b style="color:#ffffff;">{price:,.2f}</b>' if is_spot else f"{price:,.0f}"
            gap = "" if is_spot else f'<span style="font-size:11px;color:{_MUT};"> {price - spot:+,.0f}</span>'
            rows.append(_row(f"{price_txt}{gap} &nbsp;{label}", note, sub, bg))
        cards.append(_card(f"{name}: where you stand", _table(rows)))
    return "".join(cards)


def watch_stocks(D, H, kpis) -> str:
    """The price that matters for each stock that is close to one."""
    k = kpis or {}
    assets = {a.get("ticker"): a for a in (k.get("heavyweights") or []) + (k.get("swing_assets") or [])}
    interim = (k.get("interim_directives") or {}).get("tickers") or {}
    found: List[Tuple[float, str, float, float, str]] = []
    for h in H:
        a = assets.get(h["t"]) or {}
        row = D["mat"].get(h["t"])
        price = float(a.get("current_spot") or (_num(row[2]) if row else 0.0))
        if not price:
            continue
        floor = float(a.get("safe_floor") or (D["floor"].get(h["t"]) or (0.0,))[0])
        stop = re.search(r"Stop ₹([\d,.]+)", h["led"])
        line, what = (_num(stop.group(1)), "trailing stop") if stop else (floor, "safe floor")
        standing = str(h["t"]).upper() in interim
        if not line and not standing:
            continue
        room = (price / line - 1) * 100 if line else float("inf")
        if standing or stop or room <= WATCH_PCT or _category(h["dirv"]) == "EXIT":
            found.append((room, h["t"], price, line, what))
    if not found:
        return ""
    rows = []
    ranked = sorted(found)
    # The 8 closest to their line, plus any with a standing EXIT/TRIM from an earlier day.
    shown = ranked[:8] + [f for f in ranked[8:] if str(f[1]).upper() in interim]
    for room, t, price, line, what in shown:
        tone = _NEG if room < 0 else (_WARN if room <= 3 else _POS)
        state = "below" if room < 0 else "above"
        right = f'<b style="color:{tone};">{abs(room):.1f}% {state}</b>' if line else ""
        sub = f"{what} ₹{line:,.2f}" if line else ""
        since = interim.get(str(t).upper())
        if since:
            note = (f"since directive: {float(since['ret_pct']):+.1f}% (interim) · "
                    f"{_E(str(since['directive']).replace('_', ' ').title())} since {_E(str(since['since']))}")
            sub = f"{sub}<br>{note}" if sub else note
        rows.append(_row(f"<b>{_E(t)}</b> ₹{price:,.2f}", right, sub))
    add = sorted((h for h in H if "ACCUM" in h["dirv"].upper()), key=lambda h: -h["score"])[:3]
    foot = (f'<div style="font-size:12px;margin-top:8px;">Strongest to add (optional): '
            f'{_E(", ".join(h["t"] for h in add))}.</div>') if add else ""
    return _card("Stock lines to watch", _table(rows) + foot)


def market_read(D, kpis, advice) -> str:
    k = kpis or {}
    rows = []
    for n, sig, _skew in D["tech"]:
        rows.append(_row(f"<b>{_E(n)}</b>", _E(re.sub(r"\s*\(.*", "", sig)), _E((re.search(r"\((.*)\)", sig) or [None, ""])[1].replace("`", ""))))
    snap = k.get("derivatives_snapshot") or {}
    if snap.get("pcr_oi"):
        rows.append(_row("Put/call ratio", f"Nifty {snap['pcr_oi']:.2f} · Bank {float(snap.get('bn_pcr_oi') or 0):.2f}"))
    if D["opt"]:
        if D["theta"]:
            rows.append(_row("Time decay you earn", f"{_inr(D['theta'])} a day"))
        vega = float((k.get("options_greeks") or {}).get("total_vega_inr") or 0.0)
        if vega:
            rows.append(_row("If volatility rises 1 point", _c(vega, _inr(vega), True)))
        if D["sl1"]:
            rows.append(_row("Loss at first stop", _c(-1, _inr(-D["sl1"]), True)))
    if D["mv"]:
        rows.append(_row("Expected 7-day move", f"±{D['mv']:,.0f} points"))
    note = ""
    hit = (k.get("rolling_forecast_metrics") or {}).get("directional_accuracy_7d")
    if hit is not None:
        note += (f'<div style="font-size:12px;color:{_MUT};margin-top:8px;">Forecast direction has been right {float(hit):.0f}% '
                 f'of the time over 7 days. Weigh the bias accordingly.</div>')
    acc = k.get("intraday_accuracy") or {}
    if acc.get("graded"):
        note += (f'<div style="font-size:12px;color:{_MUT};margin-top:8px;">Today\'s direction: '
                 f'{int(acc["hits"])}/{int(acc["graded"])} intervals ({100.0 * acc["hits"] / acc["graded"]:.0f}%)</div>')
    learned = (k.get("learning_state") or {}).get("line")
    if learned:
        note += f'<div style="font-size:12px;color:{_MUT};margin-top:8px;">Engine learning: {_E(str(learned))}.</div>'
    sector = (k.get("sector_breadth") or {}).get("line")
    if sector:
        note += f'<div style="font-size:12px;color:{_MUT};margin-top:8px;">Sectors: {_E(str(sector))}.</div>'
    if advice:
        items = "".join(f"<div>{_E(_n(text))}</div>" for _leg, text in advice)
        note += (f'<div style="font-size:12px;margin-top:8px;padding:8px 10px;background:#f8fafc;border-radius:6px;">'
                 f'<b>Engine is watching (no order)</b>{items}</div>')
    return _card("Market read", _table(rows) + note) if rows or note else ""


def since_last(kpis) -> str:
    f = (kpis or {}).get("inter_interval_feedback") or {}
    if not f.get("has_prior"):
        return ""
    bits = [f"Nifty {float(f.get('delta_nifty') or 0):+,.0f}", f"Bank Nifty {float(f.get('delta_bnifty') or 0):+,.0f}"]
    for label, key in (("swings", "delta_swings_net"), ("options", "delta_opt_net")):
        v = f.get(key)
        if isinstance(v, (int, float)):
            bits.append(f'{label} <span style="color:{_col(v)};">{_inr(v)}</span>')
    return f'<div style="font-size:12px;margin-top:8px;">Since {_E(str(f.get("prev_timestamp", "last report")))}: {" · ".join(bits)}</div>'


def closed_today_rows(kpis) -> Tuple[List[Dict[str, Any]], Dict[str, float]]:
    """Today's option and swing closes, with a total that ties to the booked figures.

    F&O tax is levied on the aggregate, so it is shared across the winning legs.
    """
    k = kpis or {}
    opts = [t for t in (k.get("realized_options_trades") or []) if isinstance(t, dict)]
    gross = [float(t.get("gross_pnl") or 0.0) for t in opts]
    net_total = k.get("realized_fno_net")
    if net_total is None:
        taxes = [float(t.get("fno_tax") or 0.0) for t in opts]
    else:
        tax_total = max(0.0, round(sum(gross) - float(net_total), 2))
        winners = sum(g for g in gross if g > 0)
        taxes = [round(tax_total * g / winners, 2) if g > 0 and winners > 0 else 0.0 for g in gross]
        if winners > 0:   # rounding remainder goes to the last winner
            last = max(i for i, g in enumerate(gross) if g > 0)
            taxes[last] = round(taxes[last] + tax_total - sum(taxes), 2)
    rows = [dict(name=str(t.get("leg_name") or ""), book="Option", entry=float(t.get("entry_prem") or 0.0),
                 exit=float(t.get("exit_prem") or 0.0), reason=str(t.get("close_reason") or ""),
                 source="", dates=str(t.get("closed_at") or "")[11:16], tax=tax, net=round(g - tax, 2)) for t, g, tax in zip(opts, gross, taxes)]
    for t in (k.get("realized_swings") or []):
        if isinstance(t, dict):
            since, at = str(t.get("directive_date") or ""), str(t.get("closed_at") or "")[11:16]
            rows.append(dict(name=str(t.get("ticker") or ""),
                             book="Pillar" if t.get("asset_type") == "HEAVYWEIGHT" else "Swing",
                             source=str(t.get("exit_source") or ""), dates=f"{since} → {at}" if since else at, entry=float(t.get("entry_price") or 0.0),
                             exit=float(t.get("exit_price") or 0.0), reason=str(t.get("close_reason") or ""),
                             tax=float(t.get("stcg_tax") or 0.0), net=float(t.get("net_pnl") or 0.0)))
    total = {key: round(sum(r[key] for r in rows), 2) for key in ("tax", "net")}
    return rows, total


def closed_today_md(kpis) -> str:
    """Markdown section for the full report."""
    rows, total = closed_today_rows(kpis)
    head = "\n\n---\n\n### CLOSED TODAY (OPTIONS + PILLARS + SWINGS)\n"
    pending = "".join(
        f"\nPending exit (still open in the local ledger): **{t}** (day {i.get('day', 1)}). "
        f"After you sell: `python portfolio_manager.py remove --ticker {t} --price <fill>`\n"
        for t, i in sorted(((kpis or {}).get("exit_aging") or {}).items())
        if i.get("directive") == "EXIT" and t not in {r["name"] for r in rows})
    if not rows:
        return head + "Nothing closed today.\n" + pending
    lines = ["| Instrument | Book | Entry → Exit | Exit Source | Reason | Directive → Closed (IST) | Tax (est.) | Net (post-tax) |",
             "| :--- | :--- | :---: | :--- | :--- | :---: | :---: | :---: |"]
    lines += [f"| {r['name']} | {r['book']} | ₹{r['entry']:,.2f} → ₹{r['exit']:,.2f} | {r['source'] or '—'} | {r['reason']} | {r['dates'] or '—'} | "
              f"₹{r['tax']:,.2f} | {_inr(r['net'], 2)} |" for r in rows]
    lines.append(f"| TOTAL | — | — | — | — | — | ₹{total['tax']:,.2f} | {_inr(total['net'], 2)} |")
    return head + "\n".join(lines) + "\n" + pending


def closed_today(kpis) -> str:
    """Brief card. "" only when the interval JSON does not carry the closed-trade keys."""
    k = kpis or {}
    if "realized_options_trades" not in k and "realized_swings" not in k:
        return ""
    rows, total = closed_today_rows(k)
    if not rows:
        return _card("Closed today", f'<div style="font-size:13px;">Nothing closed today.</div>')
    body = [_row(f"<b>{_E(r['name'])}</b> · {r['book']}", _c(r["net"], _inr(r["net"], 2), True),
                 f"₹{r['entry']:,.2f} → ₹{r['exit']:,.2f} · {_E(r['reason'])} · tax ₹{r['tax']:,.2f}") for r in rows]
    body.append(_row("<b>TOTAL</b>", _c(total["net"], _inr(total["net"], 2), True), f"tax ₹{total['tax']:,.2f}"))
    return _card("Closed today", _table(body))


def paper_book(kpis) -> str:
    """Paper (shadow) strangle legs. Short premium, so a falling price is a gain."""
    legs = []
    for p in ((kpis or {}).get("paper_horizon_book") or []):
        entry = float(p.get("entry_prem") or 0.0)
        if entry > 0:
            curr = float(p["curr_prem"] if p.get("curr_prem") is not None else entry)
            legs.append(((entry - curr) / entry * 100.0, entry, curr, p))
    if not legs:
        return ""
    rows = [_row(f"<b>{_E(str(p.get('horizon_tag', '')))}</b> {_E(str(p.get('name', '')))}",
                 _c(mtm, _pc(mtm), True),
                 f"₹{entry:,.2f} → ₹{curr:,.2f} · {_E(str(p.get('status') or 'PAPER_OPEN').replace('_', ' '))}")
            for mtm, entry, curr, p in legs]
    moves = [leg[0] for leg in legs]
    note = (f'<div style="font-size:12px;color:{_MUT};margin-top:8px;">{len(legs)} paper leg{"s" if len(legs) != 1 else ""}: '
            f'best {_pc(max(moves))}, worst {_pc(min(moves))}; excluded from realized P&amp;L.</div>')
    return _card("Paper tracker", _table(rows) + note)


def pending_exits(D) -> str:
    """One line after the close listing exits still open."""
    aging = D.get("aging") or {}
    if not aging or D["mn"] < 15 * 60 + 30:
        return ""
    items = ", ".join(f"{t} (day {i['day']})" for t, i in sorted(aging.items(), key=lambda x: -x[1]["day"]))
    return _card("Pending exits", f'<div style="font-size:13px;">{_E(items)}</div>')


def desk_record(kpis) -> str:
    """P8: "Desk call record: 3/5 hits today (last: HIT)". "" until a call is graded."""
    try:
        r = (kpis or {}).get("llm_track_record") or {}
        if int(r.get("graded") or 0) <= 0:
            return ""
        pull = "0" if (kpis or {}).get("llm_calibration_warning") else "-12px"
        return (f'<div style="font-size:12px;margin:{pull} 0 20px;">Desk call record: '
                f'{int(r["hits"])}/{int(r["graded"])} hits today (last: {_E(str(r.get("last")))})</div>')
    except (AttributeError, KeyError, TypeError, ValueError):
        return ""


def calibration_banner(kpis) -> str:
    """P8: shown outside the collapsed card, so it is seen without opening the commentary."""
    text = (kpis or {}).get("llm_calibration_warning")
    if not text:
        return ""
    return f'<div style="font-size:13px;font-weight:800;margin:-12px 0 20px;">⚠️ {_E(str(text))}</div>'


def commentary(md_text: str, kpis=None) -> str:
    """The model's desk commentary, collapsed. "" when the report has none."""
    parts = re.split(r"^### STRATEGIC DESK COMMENTARY[^\n]*\n", md_text or "", flags=re.M)
    if len(parts) < 2 or not parts[-1].strip():
        return ""
    lines = []
    for line in parts[-1].strip().splitlines():
        line = re.sub(r"^\s*(?:[*-]\s+|#+\s*)", "", line).replace("**", "").replace("`", "").strip()
        if line and line != "---":
            lines.append(f'<div style="margin-bottom:6px;">{_E(line)}</div>')
    return ('<details style="margin-bottom:20px;"><summary style="font-size:14px;font-weight:800;padding:10px 0;cursor:pointer;">'
            f'Desk commentary (model)</summary><div style="font-size:13px;line-height:1.5;">{"".join(lines)}</div></details>'
            + calibration_banner(kpis) + desk_record(kpis))


def next_entries(D) -> str:
    rows = []
    for r in D.get("fwd") or []:
        if len(r) < 6 or "WATCHLIST" not in r[2] + r[-1]:
            continue
        rows.append(_row(f"<b>{_E(r[0])}</b> {_E(r[3])}", _E(r[4].split(" (")[0]), f"{_E(r[1])} · breakeven {_E(r[5])}"))
    if not rows:
        return ""
    note = f'<div style="font-size:11px;color:{_MUT};margin-top:6px;">Watchlist only. Nothing here has been entered.</div>'
    return _card("Next strangle ideas (Nifty)", _table(rows) + note)
