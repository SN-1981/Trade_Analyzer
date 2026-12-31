"""
report_priority_layer.py: the one-minute "priority layer" of the SuTrAna interval email.

Renders, above the detailed audit sections, the part an investor can act on in a minute:

    1. Hero: net result, sleeve bars, since-last-report strip, capital/tax table, push alert
    2. What to do: one action queue across shares AND options
    3. Shares and options together: exposure, roll-trigger ladders, combined stress table
    4. Market and engine state
    5. Engine checks: automatic cross-checks that flag contradictions in the report itself
    6. All N holdings, one rule set (N is computed, never hard-coded)
    7. Options book: entry time, 15m / day / since-entry decay, Greeks, directives, closed legs

Design rules:
    * Pure standard library (matches report_html_renderer_v2.py). No bs4, no pandas.
    * Never raises into the caller: ``render_priority_layer`` returns "" on any failure.
    * Reads the same markdown the detailed sections are built from, so both views agree by
      construction. Optional ``kpis`` (interval JSON) only supplies previous-report deltas.
      SA-15: when kpis is a recognisable interval payload, the typed ViewModel
      (report_view_model.build_view_model) supplies the display dict instead of
      markdown scraping; parse_report remains the fallback and the markdown
      path stays authoritative for text-scraped extras (state block, ladders).
    * Reuses the existing ``.tbl`` / ``.pill`` classes from report_html_renderer_v2's stylesheet.
"""
from __future__ import annotations

import html
import json
import logging
import os
import re
from datetime import date, datetime
from typing import Any, Dict, List, Optional, Tuple
from ist_clock import now_ist  # sweep: single IST clock

_log = logging.getLogger("sutrana.priority_layer")

# Tunables (override through kpis["priority_layer_config"] if ever needed).
WATCH_CUSHION_PCT = 5.0
DEFAULT_BANKS = frozenset({"HDFCBANK", "ICICIBANK", "AXISBANK", "KOTAKBANK", "SBIN"})

_INK, _MUT, _LINE, _POS, _NEG, _WARN = "#0f172a", "#64748b", "#e2e8f0", "#15803d", "#b91c1c", "#b45309"
_E = html.escape


# --------------------------------------------------------------------------- text helpers
def _n(s: Any) -> str:
    return re.sub(r"\s+", " ", str(s)).strip()


def _num(s: Any) -> float:
    m = re.search(r"-?[\d,]+(?:\.\d+)?", str(s).replace("₹", "").replace("−", "-"))
    return float(m.group().replace(",", "")) if m else 0.0


def _inr(v: float, d: int = 0) -> str:
    return ("+" if v >= 0 else "−") + "₹" + f"{abs(v):,.{d}f}"


def _pc(v: float, d: int = 1) -> str:
    return ("+" if v >= 0 else "−") + f"{abs(v):.{d}f}%"


def _col(v: float) -> str:
    return _NEG if v < 0 else _POS


def _clean_md(md: str) -> str:
    s = html.unescape(md)
    s = s.replace("**", "").replace("`", "")
    return re.sub(r"(?<!\*)\*(?!\*)", "", s)


def _split_row(line: str) -> List[str]:
    """Split a pipe-table row on '|' outside `code spans` (engine cells hold text like `... Met | Stop ₹13,264`)."""
    cells, buf, in_code = [], [], False
    for ch in line.strip().strip("|"):
        if ch == "`":
            in_code = not in_code
        if ch == "|" and not in_code:
            cells.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
    cells.append("".join(buf))
    return cells


_TABLE_RE = re.compile(r"((?:^[ \t]*\|.*\|[ \t]*\n?)+)", re.M)


def _md_tables(md: str) -> Dict[Tuple[str, str], List[List[str]]]:
    """Markdown pipe tables keyed by (first header, second header); first occurrence wins."""
    out: Dict[Tuple[str, str], List[List[str]]] = {}
    for blk in _TABLE_RE.findall(md):
        lines = [ln.strip() for ln in blk.strip().splitlines() if ln.strip()]
        if len(lines) < 3 or not re.match(r"^\|[\s:\-|]+\|$", lines[1]):
            continue
        rows = [[_n(_clean_md(c)) for c in _split_row(ln)] for ln in lines]
        hdr = rows[0]
        if len(hdr) >= 2:
            out.setdefault((hdr[0], hdr[1]), rows[2:])
    return out


def _category(label: str) -> str:
    u = label.upper()
    if "HARVEST" in u:
        return "HARVEST"
    if "PARTIAL" in u and "EXIT" in u:  # sell half, never the whole position
        return "PARTIAL"
    if "EXIT" in u:
        return "EXIT"
    if any(k in u for k in ("TRIM", "WATCH", "⚠")):
        return "DEFEND"
    return "HOLD"


# --------------------------------------------------------------------------- parsing
def parse_report(md: str, extra_text: str = "", title: str = "", session_date: str = "",
                 push_text: str = "") -> Dict[str, Any]:
    """Extract everything the priority layer needs from the interval markdown."""
    T = _n(_clean_md(md) + " " + extra_text)
    tabs = _md_tables(md)

    def pick(a: str, b: str) -> List[List[str]]:
        return next((v for (x, y), v in tabs.items() if x == a and y.startswith(b)), [])

    def after(key: str, width: int = 45) -> float:
        i = T.find(key)
        return _num(T[i + len(key):i + len(key) + width]) if i >= 0 else 0.0

    def rg(pat: str):
        m = re.search(pat, T)
        return m.groups() if m else None

    D: Dict[str, Any] = {"T": T}
    m = re.search(r"(\d\d:\d\d [AP]M): Interval #(\d+) / (\d+)", title + " " + T)
    D["time"], D["n"], D["of"] = (m.group(1), int(m.group(2)), int(m.group(3))) if m else ("12:00 PM", 0, 0)
    ds = session_date or (rg(r"Trading Session(?: Date)?:? ?(\w+, [\w-]+)") or ("",))[0]
    dm = re.search(r"\d\d-[A-Za-z]+-\d{4}", ds)
    try:
        dd = datetime.strptime(dm.group(), "%d-%B-%Y").date() if dm else now_ist().date()
    except ValueError:
        dd = now_ist().date()
    tm = D["time"]
    D["date"], D["dd"], D["day"] = ds, dd.strftime("%d-%b"), dd
    D["mn"] = (int(tm[:2]) % 12 + (12 if "PM" in tm else 0)) * 60 + int(tm[3:5])
    D["dt"] = (dd.isoformat(), D["mn"])
    for key, label in (("nifty", "Nifty 50"), ("bank", "Bank Nifty")):
        head = label + r" Cash (?:Spot|Settlement Close)(?: \([^)]*\))?:\s*₹?([\d,.]+)"
        ms = re.search(head, T)
        mp = re.search(head + r".*?vs Prev Close:\s*[+-]?[\d.,]+ pts \(([+-][\d.]+)%\)", T)
        D[key] = (_num(ms.group(1)) if ms else 0.0, float(mp.group(2)) if mp else 0.0)
    D["flash"] = _n(push_text)
    D["net"], D["roi"], D["cap"] = after("Aggregate Post-Tax Net Take-Home:"), after("Blended Net ROI:", 20), after("Total Portfolio Capital Deployed:")
    D["gross"], D["tax"] = after("Aggregate Gross Profit:"), after("Aggregate Statutory Tax Provision:")
    for k, pat in (("pil", r"Combined Index Pillars:.*?Net Take-Home: ([+\-]?₹?[\d,.]+)"),
                   ("sw", r"Combined Equity Swings:.*?Net Take-Home: ([+\-]?₹?[\d,.]+)")):
        mm = re.search(pat, T)
        D[k] = _num(mm.group(1)) if mm else 0.0
    D["fno"], D["fno_open"], D["fno_real"] = after("Session F&O Net Take-Home:"), after("Active MTM Net:"), after("Realized Closed Net:")
    D["dn"], D["theta"], D["sl1"] = after("₹-Notional Delta:"), after("Expected Theta Velocity:"), after("Tier-1")
    D["vix"], D["vixp"], D["mv"] = after("India VIX:", 12), after("VIX Percentile (252d):", 10), after("7D Expected Move:", 12)
    mm = re.search(r"Composite Directional Score: ([+-][\d.]+) / 100 Regime: (\w+)", T)
    D["score"], D["regime"] = (float(mm.group(1)), mm.group(2)) if mm else (0.0, "n/a")
    D["pre"] = rg(r"PRE-OPEN RECONCILIATION (\w+) \(CSS (\d+)%\) Error: ([+\-\d.]+) pts")
    D["floor"] = {a: (_num(b), _num(c)) for a, b, c in re.findall(
        r"([A-Z&]+) \[(?:SWING|HEAVYWEIGHT)\] — Spot: ₹[\d,.]+ \| Safe Floor: ₹([\d,.]+) \(Cushion: [+\d.]+% \| Buffer: ₹([\d,.]+)", T)}

    def totals(rows):
        return next((r for r in rows if r and r[0].startswith(("TOTAL", "SESSION"))), None)

    o_rows, c_rows = pick("Contract / Pair", "Expiry"), pick("Closed Contract", "Expiry")
    p_rows, s_rows = pick("Heavyweight", "Weight"), pick("Ticker", "Callout")
    D["opt"] = [r for r in o_rows if not r[0].startswith("TOTAL")]
    D["closed"] = [r for r in c_rows if not r[0].startswith("SESSION")]
    D["pill"] = [r for r in p_rows if not r[0].startswith("TOTAL")]
    D["swg"] = [r for r in s_rows if not r[0].startswith("TOTAL")]
    D["pt"], D["st"], D["ot"], D["ct"] = totals(p_rows), totals(s_rows), totals(o_rows), totals(c_rows)
    D["mat"] = {r[0]: r for r in pick("Ticker", "Type")}
    D["act"], D["paper"] = pick("Instrument", "Action"), pick("Contract", "Horizon")
    D["fwd"] = pick("Horizon", "Expiry (DTE)")
    D["greek"] = {r[0]: r for r in pick("Contract", "Strike") if not r[0].startswith("TOTAL")}
    D["stress"] = {r[0].replace("−", "-"): _num(r[1]) for r in pick("Scenario", "Est.")}
    D["spct"] = {r[0].replace("−", "-"): r[2] for r in pick("Scenario", "Est.") if len(r) > 2}
    D["dirs"] = []
    i = T.find("Strike Migration Directives")
    seg = T[i:T.find("Quantitative Directional", i)] if i >= 0 else ""
    for mm in re.finditer(r"(?:🎯|⚠️) ((?:Bank )?Nifty [\d,]+ (?:CE|PE)) \[(\w+)\]\s*:\s*(.*?)\s*Action:\s*(.*?)(?= (?:🎯|⚠️) |$)", seg):
        D["dirs"].append(mm.groups())
    D["tech"] = re.findall(r"🧭 (Nifty 50|Bank Nifty): (.*?\)) \| Skew: (\w+)", T)
    D["x"] = dict(
        breadth=rg(r"Breadth: (\d+)🟢 (\d+)🔴 \| Top: ([\w&]+) \(([+-][\d.]+)%\)"),
        mix=rg(r"(\d+) Entry • (\d+) Accum (\d+) Hold • (\d+) Trim/Exit (\d+) Agg • (\d+) Cons • (\d+) Safe"),
        cor=rg(r"INTRADAY TREND & CORRIDOR (.*?) Corridor: ([\d,]+ – [\d,]+) • RSI ([\d.]+)"),
        der=rg(r"Basis: ([+-][\d.]+) pts \(([+-][\d.]+)%\) PCR: ([\d.]+) • GEX: (\w+)"),
        fib=rg(r"Fibonacci Dynamic Thresholds: (.*?) • Vol Elasticity: ([\d.]+x)"),
        th=rg(r"Theta Velocity Audit: Interval Decay: ([+-][\d.]+)% .*?Verdict: (\w+)"),
        wall=rg(r"Converted Base: ₹([\d,]+) \| Put Wall: ₹([\d,]+) \| Overhead Call Wall: ₹([\d,]+)"),
        brent=rg(r"Brent Crude Oil: (\$[\d.]+ / bbl \(\w+\))"), us10=rg(r"US 10-Yr Treasury Yield: ([\d.]+% \(\w+\))"),
        dxy=rg(r"US Dollar Index \(DXY\): ([\d.]+ \(\w+\))"),
        setl=rg(r"(NIFTY \(\d{4}-\d\d-\d\d\)): Basis: (\w+) \| Status: (\w+)"),
        feed=rg(r"Feed Status: (\w+) \(([^)]*)\) \| Spot Status: (.*?) India VIX"),
        ivf=rg(r"IV Fallback/No-Data Legs: (\d+)"), warn=rg(r"Contract / Lot Warnings: (.*?) Historical"),
        slo=rg(r"Historical Data SLO\s*: (\d+) daily bars"),
        heal=rg(r"OTM Width Scale: ([\d.]+x) \| Escalation Override: (\w+)"),
        score=rg(r"Forecast Scorecard: (n=\d+)"), pring=rg(r"Pring Special K[^:]*: ([+-][\d.]+)% \| Regime: (\w+)"))
    return D


# --------------------------------------------------------------------------- leg history (sidecar JSON)
def _hist_load(path: Optional[str]) -> Dict[str, Any]:
    if path and os.path.isfile(path):
        try:
            with open(path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, dict):
                return data
        except (OSError, ValueError):
            _log.warning("leg history unreadable, starting fresh: %s", path)
    return {}


def _leg_key(hist: Dict[str, Any], contract: str, expiry: str, entry: float) -> str:
    base = f"{contract}|{expiry}"
    seen = hist.get(base, {}).get("px", entry)
    return base if abs(seen - entry) < 0.005 else f"{base}|{entry:.2f}"


def _hist_update(hist: Dict[str, Any], D: Dict[str, Any]) -> None:
    for r in D["opt"]:
        try:
            en, ltp = [_num(x) for x in r[5].split("→")]
        except ValueError:
            continue
        e = hist.setdefault(_leg_key(hist, r[0], r[1], en), {"ent": r[2], "obs": []})
        e.setdefault("px", en)
        obs = [o for o in e["obs"] if (o[0], o[1]) != tuple(D["dt"])]
        obs.append([D["dt"][0], D["dt"][1], ltp, D["time"]])
        e["obs"] = sorted(obs)[-400:]


def _apply_day_margin(hist: Dict[str, Any], D: Dict[str, Any]) -> None:
    """Keep today's peak options margin in the return base, so closing legs does not lift the return."""
    om = _num(D["ot"][3]) if D.get("ot") else 0.0
    seen = hist.setdefault("_margin", {})
    day = D["dt"][0]
    peak = seen[day] = max(float(seen.get(day, 0.0)), om)
    D["margin"] = peak
    if peak > om and D["cap"]:
        D["cap"] += peak - om
        D["roi"] = D["net"] / D["cap"] * 100


def _hist_save(path: Optional[str], hist: Dict[str, Any]) -> None:
    if not path:
        return
    tmp = f"{path}.{os.getpid()}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(hist, fh)
        os.replace(tmp, path)
    except OSError as exc:
        _log.warning("leg history not saved: %s", exc)


def _day_base(hist: Dict[str, Any], key: str, D: Dict[str, Any], entry: float) -> Optional[Tuple[float, str]]:
    e = hist.get(key)
    if not e:
        return None
    ob = [o for o in e["obs"] if (o[0], o[1]) <= tuple(D["dt"])]
    prev = [o for o in ob if o[0] < D["dt"][0]]
    if prev:
        return prev[-1][2], "vs prior close"
    if str(e["ent"]).startswith(D["dd"]):
        return entry, "since entry"
    return (ob[0][2], "vs " + ob[0][3]) if ob else None


# --------------------------------------------------------------------------- analysis
def holdings(D: Dict[str, Any]) -> List[Dict[str, Any]]:
    H: List[Dict[str, Any]] = []
    for r in D["pill"]:
        H.append(dict(t=r[0], g="Pillar", ret=_num(r[6]), cap=_num(r[7]), gross=_num(r[8]), net=_num(r[10]), led=r[13],
                      days=int(_num(r[3])), sub=f"Pillar · {r[1]} wt · floor {r[11]}"))
    for r in D["swg"]:
        entry, spot = _num(r[5]), _num(r[6])
        H.append(dict(t=r[0], g="Swing", ret=(spot / entry - 1) * 100 if entry else 0.0, cap=_num(r[3]), gross=_num(r[9]),
                      net=_num(r[11]), led=r[13], days=int(_num(r[2])),
                      sub=f"Swing · {r[5]} → {r[6]} · target {r[7].split(' ')[0]}"))
    for h in H:
        m = D["mat"].get(h["t"])
        h.update(prog=_num(m[4]) if m else 0.0, cush=_num(m[3]) if m else 0.0, score=_num(m[5]) if m else 0.0,
                 dirv=m[6] if m else "HOLD", why=m[7] if m else "", bucket=m[8] if m else "")
        h["mv"] = h["cap"] + h["gross"]
    return H


def build_actions(D: Dict[str, Any], P: Optional[Dict[str, Any]], H: List[Dict[str, Any]]):
    """Return (action queue, engine-check flags). Queue rows: (priority, label, instrument, text, kind)."""
    Q: List[Tuple[int, str, str, str, str]] = []
    F: List[str] = []
    ex = {x[0]: x[1] for x in D["act"] if len(x) > 1 and x[1].upper() in ("EXIT", "TRIM")}
    watch: List[str] = []
    listed = set()
    for h in H:
        c, u, fl = _category(h["dirv"]), h["dirv"].upper(), D["floor"].get(h["t"])
        if c == "EXIT":
            listed.add(h["t"])
            Q.append((0, "Exit", h["t"],
                      f"Engine directive is EXIT. {h['cush']:.1f}% from its safe floor. Net {_inr(h['net'])}. "
                      f"It stays listed until the sale is recorded: python portfolio_manager.py remove --ticker {h['t']}", "x"))
        elif c == "PARTIAL":
            Q.append((1, "Harvest half" if h["prog"] >= 70 else "Sell half", h["t"],
                      f"Engine says partial exit: sell 50%, not all. {h['prog']:.0f}% of target met, {h['cush']:.1f}% from its safe floor. Net {_inr(h['net'])} on the whole position.", "a"))
        elif c == "HARVEST":
            Q.append((1, "Harvest half", h["t"], f"{h['prog']:.0f}% of target met. Sell 50%, trail a stop under the rest. Locks about {_inr(h['net'] / 2)} net.", "a"))
        elif c == "DEFEND" and "TRIM" in u:
            Q.append((2, "Trim / stop", h["t"], f"{h['cush']:.1f}% above its floor" + (f" of ₹{fl[0]:,.2f} (₹{fl[1]:,.2f} buffer)" if fl else "") + ". Exit on breach.", "x"))
        elif c == "DEFEND":
            watch.append(f"{h['t']} {h['cush']:.1f}%")
        cats = {_category(h["led"]), c} | ({_category(ex[h["t"]])} if h["t"] in ex else set())
        if len(cats - {"DEFEND"}) > 1 and cats != {"HOLD", "DEFEND"}:
            F.append(f"{h['t']} carries conflicting labels: ledger “{h['led'].replace('_', ' ').title()}”, directive “{h['dirv'].replace('🎯 ', '')}”, push alert “{ex.get(h['t'], 'none')}”. The directive is treated as the source of truth.")
        if "ACCUM" in u and 0 < h["cush"] < WATCH_CUSHION_PCT:
            F.append(f"{h['t']} is rated an add but sits only {h['cush']:.1f}% above its safe floor. Add and stop signals disagree.")
    for t, v in ex.items():
        if _category(v) == "EXIT" and t not in listed and t not in {h["t"] for h in H}:
            Q.append((0, "Exit", t, "Exit call raised by the engine.", "x"))
    if watch:
        Q.append((4, "Watch", ", ".join(watch), f"Within {WATCH_CUSHION_PCT:.0f}% of safe floors. No action unless one breaks.", "w"))
    hold: List[str] = []
    for r in D["opt"]:
        m = re.search(r"[A-Z][A-Z_]{3,}", r[11])
        st = m.group() if m else ""
        tg = re.search(r"Roll if (.*?)\)", r[11])
        trig = re.search(r"Spot ([≤≥]) ₹([\d,]+)", r[11])
        if "HARVEST" in st:
            Q.append((1, "Harvest", r[0], f"{r[7]} of premium captured. Book it and roll closer.", "a"))
        elif ("DEFENSE" in st and st != "WATCH_DEFENSE") or st.startswith("ROLL"):
            Q.append((3, "Defend", r[0], "Under pressure. Roll if " + (tg.group(1) if tg else "trigger hit") + ".", "w"))
        else:
            hold.append(f"{r[0]} ({trig.group(1)}₹{trig.group(2)})" if trig else r[0])
    # A leg named by an engine directive is not also listed as a plain Hold.
    named = {d[0] for d in D["dirs"]}
    hold = [x for x in hold if x.split(" (")[0] not in named]
    expiring = 0
    for r in D["opt"]:
        try:
            expiring += datetime.strptime(r[1], "%d-%b-%Y").date() == D.get("day")
        except (ValueError, TypeError, IndexError):
            pass
    if hold and expiring:
        Q.append((3, "Expiry today", f"{len(hold)} option leg{'s' if len(hold) != 1 else ''}",
                  "Decide before the market closes: close or let settle. Roll triggers: " + ", ".join(hold) + ".", "w"))
    elif hold:
        Q.append((5, "Hold", f"{len(hold)} option leg{'s' if len(hold) != 1 else ''}", "No roll needed. Roll triggers: " + ", ".join(hold) + ".", "h"))
    seen: Dict[str, set] = {}
    for nm, tag, _why, act in D["dirs"]:
        k = (1, "Harvest", "a") if "HARVEST" in tag else (3, "Defend", "w")
        act = _n(act)
        i = next((j for j, q in enumerate(Q) if q[2] == nm), None)
        if i is None:
            Q.append((k[0], k[1], nm, act, k[2]))
        else:
            Q[i] = (Q[i][0], Q[i][1], nm, Q[i][3] + " Engine: " + act, Q[i][4])
        t = re.findall(r"(?:BANK)?NIFTY ([\d,]+) (CE|PE)", act.upper())
        if t:
            cur = re.search(r"([\d,]+) (CE|PE)$", nm)
            tgt = f"{t[-1][0]} {t[-1][1]}"
            seen.setdefault(nm, set()).add(tgt)
            if cur and cur.group(0) == tgt:
                F.append(f"{nm}: the engine’s roll target is the strike it already holds ({tgt}).")
    for nm, v in seen.items():
        if len(v) > 1:
            F.append(f"{nm}: the engine gives different roll targets in one report ({' vs '.join(sorted(v))}).")
    add = sorted((h for h in H if "ACCUM" in h["dirv"].upper()), key=lambda h: -h["score"])
    if add:
        buckets: Dict[str, int] = {}
        for h in add:
            buckets[h["bucket"].lower() or "unclassified"] = buckets.get(h["bucket"].lower() or "unclassified", 0) + 1
        Q.append((6, "Optional add", f"{len(add)} names in accumulation zone",
                  "Strongest: " + ", ".join(f"{h['t']} {h['score']:+.1f}" for h in add[:3]) + ". Action risks: " + ", ".join(f"{v} {k}" for k, v in buckets.items()) + ".", "a"))
    Q.sort(key=lambda q: q[0])
    for r in D["paper"]:
        m = re.search(r"(Bank Nifty|Nifty) ([\d,]+) (CE|PE) \((\d{4})-(\d\d)-(\d\d)\)", r[0])
        if not m or "→" not in r[5]:
            continue
        for o in D["opt"]:
            if o[0] == f"{m[1]} {m[2]} {m[3]}" and o[1].startswith(m[6]) and "→" in o[5]:
                a, b = _num(r[5].split("→")[1]), _num(o[5].split("→")[1])
                if a and b > 2 * a:
                    F.append(f"{o[0]} ({o[1]}) is quoted at ₹{b:,.2f} in the live book but ₹{a:,.2f} in the paper tracker at the same time. One of the two prices is for a different expiry; premium and theta may be overstated.")
    left = 0.0
    for r in D["opt"]:
        try:
            left += _num(r[5].split("→")[1]) * _num(r[4])
        except IndexError:
            continue
    if left > 0 and D["theta"] > left:
        F.append(f"Theta reads {_inr(D['theta'])}/day but only ₹{left:,.0f} of premium is left to decay. Treat theta as overstated.")
    if D["vixp"] == 0:
        F.append("India VIX percentile reads 0.0%. With a short history this is not meaningful; treat volatility context as unavailable.")
    if "+₹0/day" in D["T"] and D["theta"] > 0:
        F.append(f"Header KPI shows theta ₹0/day while the Greeks table shows {_inr(D['theta'])}/day.")
    if D["of"] and D["n"] > D["of"]:
        F.append(f"Interval counter reads {D['n']}/{D['of']}.")
    if P and P.get("day") and P["day"] != D["day"]:
        F.append("New session: realized F&O is scoped per session, so earlier sessions’ realized F&O results are not in this headline net.")
    return Q, F


# --------------------------------------------------------------------------- html primitives
def _card(title: str, body: str, sub: str = "") -> str:
    s = f'<div style="font-size:11px;color:{_MUT};font-weight:500;margin-top:2px;">{sub}</div>' if sub else ""
    return (f'<div style="background:#ffffff;border:1px solid {_LINE};border-radius:8px;margin-bottom:20px;overflow:hidden;">'
            f'<div style="padding:12px 16px;background:#f8fafc;border-bottom:1px solid {_LINE};font-size:14px;font-weight:800;color:{_INK};">{_E(title)}{s}</div>'
            f'<div style="padding:16px;">{body}</div></div>')


def _tbl(headers: List[str], rows: List[List[str]], right: Tuple[int, ...] = (), bold_last: bool = False,
         hi: Tuple[int, ...] = ()) -> str:
    ra = ' style="text-align:right"'
    th = "".join(f"<th{ra if i in right else ''}>{_E(h)}</th>" for i, h in enumerate(headers))
    body = []
    for ri, r in enumerate(rows):
        cls = "bold-row" if bold_last and ri == len(rows) - 1 else ("bg-alt" if ri in hi else "")
        tds = "".join(f"<td{ra if i in right else ''}>{c}</td>" for i, c in enumerate(r))
        body.append(f'<tr class="{cls}">{tds}</tr>')
    # SA-37: accessibility - ARIA table role
    return f'<div class="tbl-wrap"><table role="table" class="tbl"><thead><tr>{th}</tr></thead><tbody>{"".join(body)}</tbody></table></div>'


def _c(v: float, text: str, bold: bool = False) -> str:
    return f'<span style="color:{_col(v)};{"font-weight:700;" if bold else ""}">{text}</span>'


def _small(t: str) -> str:
    return f'<div style="font-size:10.5px;color:{_MUT};font-weight:500;white-space:normal;">{t}</div>'


def _pill(label: str, kind: str) -> str:
    cls = {"x": "danger", "a": "intact", "w": "accum", "h": "hold"}.get(kind, "hold")
    return f'<span class="pill {cls}">{_E(label)}</span>'


def _bar(frac: float, color: str) -> str:
    w = max(2, min(100, int(round(abs(frac) * 100))))
    return (f'<table width="100%" cellpadding="0" cellspacing="0" border="0" style="background:#f1f5f9;border-radius:5px;"><tr>'
            f'<td width="{w}%" height="10" style="background:{color};border-radius:5px;font-size:1px;line-height:1px;">&nbsp;</td>'
            f'<td style="font-size:1px;line-height:1px;">&nbsp;</td></tr></table>')


def _ladder(name: str, spot: float, lo: float, hi: float) -> str:
    p = min(100.0, max(0.0, (spot - lo) / (hi - lo) * 100.0)) if hi > lo else 50.0
    a, b = max(1, int(p)), max(1, 100 - int(p))
    return (f'<div style="margin:14px 0 4px;font-size:13px;"><b>{_E(name)}: {spot:,.0f}</b> '
            f'<span style="color:{_MUT};">{"put trigger breached" if spot <= lo else f"{(spot / lo - 1) * 100:.1f}% above put trigger"} · '
            f'{"call trigger breached" if spot >= hi else f"{(hi / spot - 1) * 100:.1f}% below call trigger"}</span></div>'
            f'<table width="100%" cellpadding="0" cellspacing="0" border="0"><tr>'
            f'<td width="{a}%" height="12" style="background:#e2e8f0;font-size:1px;">&nbsp;</td><td width="4" style="background:{_INK};font-size:1px;">&nbsp;</td>'
            f'<td width="{b}%" style="background:#e2e8f0;font-size:1px;">&nbsp;</td></tr></table>'
            f'<table width="100%" cellpadding="0" cellspacing="0" border="0" style="font-size:11px;color:{_MUT};"><tr>'
            f'<td>roll put ≤ {lo:,.0f}</td><td align="right">roll call ≥ {hi:,.0f}</td></tr></table>')


# --------------------------------------------------------------------------- sections
def _ledger(kpis) -> List[Tuple[str, float]]:
    k = kpis or {}
    return [(lbl, float(k[key])) for lbl, key in (("Options booked, month to date", "realized_mtd_net"),
                                                  ("Options booked, all time", "realized_cumulative_net"))
            if isinstance(k.get(key), (int, float))]


def _ledger_line(kpis) -> str:
    rows = _ledger(kpis)
    if not rows:
        return ""
    body = " · ".join(f"{_E(a)} {_c(v, _inr(v), True)}" for a, v in rows)
    return f'<div style="font-size:12px;margin:6px 0;">{body}</div>'


def _sec_hero(D, P, Q, F, kpis) -> str:
    urgent = [q for q in Q if q[0] <= 4]
    verdict = (f"{len(urgent)} action{'s' if len(urgent) != 1 else ''} needed" if urgent else "No trades to place") + \
              (f" · {len(F)} engine check{'s' if len(F) != 1 else ''}" if F else "")
    vk = "w" if urgent else "a"
    mx = max(abs(D["pil"]), abs(D["sw"]), abs(D["fno"]), 1.0)
    pt, st, ot, ct = D["pt"], D["st"], D["ot"], D["ct"]
    om = D.get("margin") or (_num(ot[3]) if ot else 0.0)
    og = (_num(ot[8]) if ot else 0.0) + (_num(ct[4]) if ct else 0.0)
    ox = (_num(ot[9]) if ot else 0.0) + (_num(ct[5]) if ct else 0.0)

    def sleeve(lbl: str, sub: str, v: float) -> str:
        return (f'<table width="100%" cellpadding="0" cellspacing="0" border="0" style="margin-top:12px;"><tr>'
                f'<td width="118" style="font-size:13px;font-weight:700;">{lbl}<div style="font-size:11px;color:{_MUT};font-weight:500;">{sub}</div></td>'
                f'<td style="padding:0 10px;">{_bar(abs(v) / mx, _col(v))}</td>'
                f'<td width="104" align="right" style="font-family:\'JetBrains Mono\',Consolas,monospace;font-size:14px;font-weight:800;color:{_col(v)};">{_inr(v)}</td></tr></table>')

    pk = (kpis or {}).get("prev_kpis") or {}
    def delta(k: str):
        a, b = (kpis or {}).get(k), pk.get(k)
        return a - b if isinstance(a, (int, float)) and isinstance(b, (int, float)) else None
    ds = [delta("heavyweights_net"), delta("swings_net"), delta("options_combined_net" if "options_combined_net" in pk else "options_net")]
    tot = sum(x for x in ds if x is not None) if any(x is not None for x in ds) else None
    cell = lambda lbl, v: (f'<td style="background:#f8fafc;border-radius:6px;padding:8px 10px;font-size:11px;color:{_MUT};">{lbl}'
                           f'<div style="font-size:15px;font-weight:800;font-family:\'JetBrains Mono\',Consolas,monospace;color:{_col(v) if v is not None else _MUT};">{_inr(v) if v is not None else "–"}</div></td>')
    since = (f'<table width="100%" cellpadding="0" cellspacing="6" border="0" style="margin-top:12px;"><tr>'
             f'{cell("Since last report", tot)}{cell("Pillars", ds[0])}{cell("Swings", ds[1])}{cell("Options", ds[2])}</tr></table>')

    def mrow(a, c, g, x, n, r):
        return [f"<b>{a}</b>", f"₹{c:,.0f}", _c(g, _inr(g)), _c(x, _inr(x)), _c(n, _inr(n), True), r]
    rows = []
    if pt:
        rows.append(mrow("Pillars", _num(pt[7]), _num(pt[8]), _num(pt[9]), _num(pt[10]), pt[6]))
    if st:
        rows.append(mrow("Swings", _num(st[3]), _num(st[9]), _num(st[10]), _num(st[11]), st[12]))
    rows.append(mrow("Options (on margin)", om, og, ox, D["fno"], _pc(D["fno"] / om * 100, 2) if om else "–"))
    rows.append(mrow("Total", D["cap"], D["gross"], D["tax"], D["net"], _pc(D["roi"], 2)))
    money = _tbl(["Sleeve", "Capital", "Gross", "Tax", "Net", "Return"], rows, right=(1, 2, 3, 4, 5), bold_last=True)
    eq_tax = (_num(pt[9]) if pt else 0.0) + (_num(st[10]) if st else 0.0)
    pre = (f'<div style="margin-top:10px;padding:8px 12px;background:#eff6ff;border-left:4px solid #2563eb;font-size:12px;">'
           f'Pre-open check: forecast {_E(D["pre"][0].lower())}, gap error {_E(D["pre"][2])} pts.</div>') if D["pre"] else ""
    n_p, n_s = len(D["pill"]), len(D["swg"])
    body = (f'{_pill(verdict, vk)}'
            f'<div style="font-family:\'JetBrains Mono\',Consolas,monospace;font-size:38px;font-weight:800;letter-spacing:-1px;color:{_col(D["net"])};margin:10px 0 2px;">{_inr(D["net"])}</div>'
            f'<div style="font-size:12px;color:{_MUT};">Net after tax and costs · {_pc(D["roi"], 2)} on ₹{D["cap"] / 1e5:.1f} L deployed (₹{om / 1e5:.1f} L options margin)</div>'
            f'{sleeve("Pillars", f"{n_p} stocks", D["pil"])}{sleeve("Swings", f"{n_s} stocks", D["sw"])}'
            f'{sleeve("Options", "session: " + _inr(D["fno_open"]) + " open, " + _inr(D["fno_real"]) + " booked", D["fno"])}'
            f'{since}<div style="margin-top:14px;">{money}</div>'
            f'{_ledger_line(kpis)}'
            f'<div style="font-size:11px;color:{_MUT};">Tax split: F&amp;O {_inr(ox)}, equity {_inr(eq_tax)}. Net is also after transaction costs.</div>'
            + (f'<div style="margin-top:8px;font-size:11px;color:{_MUT};">Engine push alert: {_E(D["flash"])}</div>' if D["flash"] else "") + pre)
    return _card("Portfolio result", body, f"{_E(D['date'])} · {_E(D['time'])}")


def _timing_notes(D) -> List[str]:
    out: List[str] = []
    if 0 < D["mn"] < 9 * 60 + 15:
        out.append("Pre-open: option prices are from the previous close. Act after 9:15 AM on live quotes.")
    elif D["mn"] >= 15 * 60 + 30:
        out.append("Market closed: these actions apply to the next session.")
    soon: Dict[str, int] = {}
    for r in D["opt"]:
        try:
            left = (datetime.strptime(r[1], "%d-%b-%Y").date() - D["day"]).days
        except (ValueError, TypeError):
            continue
        if 0 <= left <= 1:
            label = f"{'today' if left == 0 else 'tomorrow'} ({r[1]})"
            soon[label] = soon.get(label, 0) + 1
    out += [f"{n} open option leg{'s' if n != 1 else ''} expire{'' if n != 1 else 's'} {k}." for k, n in soon.items()]
    return out


def _sec_timing(D) -> str:
    notes = _timing_notes(D)
    if not notes:
        return ""
    body = "".join(f"<div>{_E(x)}</div>" for x in notes)
    return (f'<div style="margin:0 0 16px;padding:10px 14px;background:#fef2f2;border-left:4px solid {_NEG};'
            f'font-size:13px;font-weight:700;">{body}</div>')


def _sec_actions(Q) -> str:
    rows = "".join(
        f'<tr><td width="112" valign="top" style="padding:10px 10px 10px 0;border-top:1px solid #f1f5f9;">{_pill(q[1], q[4])}</td>'
        f'<td valign="top" style="padding:9px 0;border-top:1px solid #f1f5f9;font-size:13px;"><b>{_E(q[2])}</b>'
        f'<div style="font-size:12.5px;color:#475569;margin-top:2px;">{_E(q[3])}</div></td></tr>' for q in Q)
    return _card("What to do", f'<table width="100%" cellpadding="0" cellspacing="0" border="0">{rows}</table>')


def _sec_together(D, H, hist_banks) -> str:
    mv_eq = sum(h["mv"] for h in H) or 1.0
    bank = sum(h["mv"] for h in H if h["t"] in hist_banks)
    nbank = len([h for h in H if h["t"] in hist_banks])
    s2 = D["stress"].get("Spot -2%", 0.0)
    kv = [(f"₹{mv_eq / 1e5:.1f} L", f"equity at market; {bank / mv_eq * 100:.0f}% in {nbank} banks"),
          (f"{_inr(D['dn'] / 1e5, 1)} L", f"options delta ({abs(D['dn']) / mv_eq * 100:.0f}% of equity)"),
          (_inr(s2), "options only, spot −2%"), (f"≈ {_inr(s2 - 0.02 * mv_eq)}", "shares + options, spot −2% (beta 1 estimate)")]
    grid = '<table width="100%" cellpadding="0" cellspacing="6" border="0"><tr>' + "".join(
        f'<td valign="top" style="background:#f8fafc;border-radius:6px;padding:10px;"><div style="font-size:17px;font-weight:800;">{_E(a)}</div>'
        f'<div style="font-size:11px;color:{_MUT};">{_E(b)}</div></td>' + ("</tr><tr>" if i == 1 else "") for i, (a, b) in enumerate(kv)) + "</tr></table>"
    lad = ""
    for nm, key in (("Nifty", "nifty"), ("Bank Nifty", "bank")):
        L = [r for r in D["opt"] if r[0].startswith(nm) and not (nm == "Nifty" and r[0].startswith("Bank"))]
        lo = [_num(m.group(1)) for r in L for m in [re.search(r"Spot ≤ ₹([\d,]+)", r[11])] if m]
        hi = [_num(m.group(1)) for r in L for m in [re.search(r"Spot ≥ ₹([\d,]+)", r[11])] if m]
        if lo and hi and D[key][0] and max(lo) > 0:
            lad += _ladder(nm, D[key][0], max(lo), min(hi))
    rows = []
    for k, v in D["stress"].items():
        m = re.match(r"Spot ([+-])(\d+)%", k)
        sh = (1 if m.group(1) == "+" else -1) * int(m.group(2)) / 100 * mv_eq if m else None
        c = v + (sh or 0.0)
        rows.append([_E(k.replace("-", "−")), _c(v, _inr(v)), _inr(sh) if sh is not None else "–", _c(c, _inr(c), True), _E(D["spct"].get(k, ""))])
    stbl = _tbl(["Scenario", "Options", "Shares (est.)", "Combined", "Options % of margin"], rows, right=(1, 2, 3, 4))
    note = (f'<div style="font-size:12px;color:#475569;margin-top:8px;">The strangles are close to delta-neutral, so the equity book is effectively unhedged. '
            f'A bank-led fall hits the bank holdings and any short Bank Nifty put together. Theta {_inr(D["theta"])}/day · stop-loss risk ₹{D["sl1"]:,.0f} · '
            f'expected move ±{D["mv"]:.0f} pts · regime {_E(D["regime"].replace("_", " ").lower())} ({D["score"]:+.0f}).</div>')
    return _card("Shares and options together", grid + lad + '<div style="margin-top:12px;">' + stbl + "</div>" + note)


def _sec_state(D) -> str:
    X, kv = D["x"], []

    def A(label: str, val: Optional[str]) -> None:
        if val:
            kv.append((label, val))
    for n, sg, sk in D["tech"]:
        A(n + " signal", f"{sg} · skew {sk.replace('_', ' ').lower().removeprefix('skew ')}")
    if X["cor"]:
        A("Intraday trend and corridor", f"{X['cor'][0].title()} · corridor {X['cor'][1]} · RSI {X['cor'][2]}")
    if X["breadth"]:
        b = X["breadth"]
        A("Swing breadth", f"{b[0]} up, {b[1]} down · top {b[2]} ({b[3]}%)")
    if X["mix"]:
        m = X["mix"]
        A("Stock directives", f"{m[0]} entry · {m[1]} add · {m[2]} hold · {m[3]} trim/exit · {m[4]} aggressive, {m[5]} conservative, {m[6]} safe")
    A("Derivatives confluence", f"{D['score']:+.1f} · {D['regime'].replace('_', ' ').lower()}")
    if X["der"]:
        d = X["der"]
        A("Derivatives carry", f"basis {d[0]} pts ({d[1]}%) · PCR {d[2]} · GEX {d[3].lower()}")
    if X["wall"]:
        w = X["wall"]
        A("Defensive cushion", f"converted base ₹{w[0]} · put wall ₹{w[1]} · call wall ₹{w[2]}")
    if X["th"]:
        A("Theta velocity", f"{X['th'][0]}% per interval ({X['th'][1].replace('_', ' ').lower()})")
    A("Macro 3σ monitor", " · ".join(f"{n} {X[k][0]}" for n, k in (("Brent", "brent"), ("US 10Y", "us10"), ("DXY", "dxy")) if X[k]))
    if X["setl"]:
        A("Expiry settlement", f"{X['setl'][0]} {X['setl'][1].replace('_', ' ').lower()} · status {X['setl'][2].lower()}")
    if X["feed"]:
        A("Data health", f"{X['feed'][0]} {X['feed'][1]} · spot {X['feed'][2]} · IV-fallback legs {X['ivf'][0] if X['ivf'] else '?'} · history {X['slo'][0] if X['slo'] else '?'} daily bars")
    if X["warn"]:
        A("Contract and lot warnings", X["warn"][0])
    if X["fib"]:
        A("Fibonacci thresholds", f"{X['fib'][0]} · vol elasticity {X['fib'][1]}")
    if X["heal"]:
        A("Self-healing guard", f"OTM width {X['heal'][0]} · escalation {X['heal'][1].lower()}")
    if X["pring"]:
        A("Pring Special K", f"{X['pring'][0]}% · {X['pring'][1].replace('_', ' ').lower()}")
    if X["score"]:
        A("Forecast scorecard", X["score"][0] + " (un-evaluated)")
    if not kv:
        return ""
    rows = "".join(
        (("<tr>" if i % 2 == 0 else "") +
         f'<td width="50%" valign="top" style="padding:7px 8px 7px 0;border-bottom:1px solid #f1f5f9;font-size:12.5px;"><div style="font-size:11px;color:{_MUT};">{_E(a)}</div><b style="font-weight:600;">{_E(b)}</b></td>' +
         ("</tr>" if i % 2 == 1 else "")) for i, (a, b) in enumerate(kv))
    if len(kv) % 2:
        rows += "<td></td></tr>"
    return _card("Market and engine state", f'<table width="100%" cellpadding="0" cellspacing="0" border="0">{rows}</table>')


def _sec_checks(F) -> str:
    if not F:
        return ""
    items = "".join(f'<div style="margin:0 0 6px;">{_E(x)}</div>' for x in F)
    return _card("Engine checks", f'<div style="padding:10px 14px;background:#fffbeb;border-left:4px solid {_WARN};font-size:12.5px;">{items}</div>',
                 "Automatic cross-checks between sections of this report")


def _sec_holdings(D, H) -> str:
    chip = {"HARVEST": ("Harvest ½", "a"), "DEFEND": ("Trim", "x"), "EXIT": ("Exit", "x"), "PARTIAL": ("Sell ½", "a")}
    rows, hi = [], []
    for i, h in enumerate(sorted(H, key=lambda h: ({"EXIT": 0, "HARVEST": 1, "PARTIAL": 1, "DEFEND": 1}.get(_category(h["dirv"]), 2), -h["score"]))):
        c = _category(h["dirv"])
        lab, kind = chip.get(c, ("Add", "a") if "ACCUM" in h["dirv"].upper() else ("Hold", "h"))
        if c == "DEFEND" and "TRIM" not in h["dirv"].upper():
            lab, kind = "Watch", "w"
        if c != "HOLD":
            hi.append(i)
        rows.append([f'<b>{_E(h["t"])}</b>{_small(_E(h["sub"]))}', f'{h["days"]}d', _c(h["ret"], _pc(h["ret"])), _c(h["net"], _inr(h["net"])),
                     f'{h["prog"]:.0f}%', f'{h["cush"]:.1f}%', f'{round(h["score"]) + 0:+d}', _pill(lab, kind) + _small(_E(h["bucket"].title()))])
    n_p, n_s = len(D["pill"]), len(D["swg"])
    return _card(f"All {len(H)} holdings, one rule set",
                 _tbl(["Stock", "Held", "Return", "Net after tax", "To target", "Floor cushion", "Score", "Call"], rows, right=(1, 2, 3, 4, 5, 6), hi=tuple(hi)),
                 f"{n_p} pillars and {n_s} swings · exits and risks first")


def _sec_options(D, hist) -> str:
    def dcell(v: float, lab: str) -> str:
        return _c(v, _pc(v)) + _small(_E(lab))

    def gk(name: str) -> str:
        g = D["greek"].get(name)
        if not g or len(g) < 13:
            return ""
        return _small(_E(f"{g[4]} away · P(ITM) {g[5]} · P(touch) {g[6]} · Δ {g[7].split('(')[0].strip()} · Γ {g[8]} · θ {g[9]}/day · vega {g[11]} · IV {g[3]}"))

    rows = []
    for r in D["opt"]:
        try:
            en, lt = [_num(x) for x in r[5].split("→")]
        except ValueError:
            continue
        bs = _day_base(hist, _leg_key(hist, r[0], r[1], en), D, en)
        tg = re.search(r"Roll if (.*?)\)", r[11])
        st = re.search(r"[A-Z][A-Z_]{3,}", r[11])
        net = _num(r[10])
        rows.append([f"<b>{_E(r[0])}</b>{_small(_E(f'{r[1]} · {r[4]} qty · ₹{_num(r[3]):,.0f} margin'))}", _E(r[2]), _E(r[5]), _E(r[6]),
                     dcell(((bs[0] - lt) / bs[0] * 100) if bs and bs[0] else 0.0, bs[1]) if bs else "–", dcell(_num(r[7]), "since entry"),
                     _c(net, _inr(net), True) + _small(f"gross {_inr(_num(r[8]))} · tax {_inr(_num(r[9]))}"),
                     _E(st.group() if st else "") + _small(_E(tg.group(1) if tg else "")) + gk(r[0])])
    out = _tbl(["Open leg", "Entered", "Entry → now", "15m", "Day decay", "Trade decay", "Net P&L", "Status · roll trigger · Greeks"], rows, right=(2, 3, 4, 5, 6)) if rows else ""
    if D["dirs"]:
        out += (f'<div style="margin:12px 0;padding:10px 14px;background:#fffbeb;border-left:4px solid {_WARN};font-size:12.5px;"><b>Engine roll and harvest directives</b>' +
                "".join(f'<div style="margin-top:5px;">{_E(n)} [{_E(t)}]: {_E(w)} {_E(_n(a))}</div>' for n, t, w, a in D["dirs"]) + "</div>")
    elif "Options Risk Management: CLEAR" in D["T"]:
        out += f'<div style="margin:10px 0;font-size:12px;color:{_MUT};">Engine options risk check: clear, all wings intact.</div>'
    if D["closed"] and not D.get("hide_closed"):
        crow = []
        for r in D["closed"]:
            try:
                en, ex = [_num(x) for x in r[3].split("→")]
                closed = datetime.strptime(r[8][:16], "%Y-%m-%d %H:%M").strftime("%d-%b %H:%M")
            except (ValueError, IndexError):
                continue
            key = _leg_key(hist, r[0], r[1], en)
            e = hist.get(key)
            bs = _day_base(hist, key, D, en)
            net = _num(r[6])
            crow.append([f"<b>{_E(r[0])}</b>{_small(_E(f'{r[1]} · {r[2]} qty'))}", _E(e["ent"]) if e else "–", closed, _E(r[3]),
                         dcell(((bs[0] - ex) / bs[0] * 100) if bs and bs[0] else 0.0, bs[1]) if bs else "–",
                         dcell((en - ex) / en * 100 if en else 0.0, "since entry"), _E(re.sub(r"^[^A-Z]*", "", r[7]).split("(")[0].strip()),
                         _c(net, _inr(net), True) + _small(f"gross {_inr(_num(r[4]))} · tax {_inr(_num(r[5]))}")])
        if crow:
            out += '<div style="font-size:13px;font-weight:700;margin:14px 0 4px;">Closed today</div>' + _tbl(
                ["Leg", "Entered", "Closed", "Entry → exit", "Day decay", "Trade decay", "Why", "Net P&L"], crow, right=(3, 4, 5, 7))
    foot = (f'<div style="font-size:11px;color:{_MUT};margin-top:8px;">Decay is the fall in the option price, so positive is good for a short leg. '
            f'Day decay runs from the prior close when an earlier report is on record, otherwise from the first report of the day (time shown) or from entry for same-day trades. A dash means no earlier report is on record.</div>')
    return _card("Options book", out + foot) if out else ""


# --------------------------------------------------------------------------- one-minute brief (phone first)
def _roll_levels(D, name: str) -> Tuple[float, float]:
    """(put trigger, call trigger) nearest to spot for one index; 0 when there is no such leg."""
    legs = [r for r in D["opt"] if r[0].startswith(name)]
    lo = [_num(m.group(1)) for r in legs for m in [re.search(r"Spot ≤ ₹([\d,]+)", r[11])] if m]
    hi = [_num(m.group(1)) for r in legs for m in [re.search(r"Spot ≥ ₹([\d,]+)", r[11])] if m]
    return (max(lo) if lo else 0.0, min(hi) if hi else 0.0)


def _chg(text: str) -> str:
    m = re.search(r"([+-][\d,.]+) pts \(([+-][\d.]+)%\)", _n(text))
    if not m:
        return ""
    up = not m.group(1).startswith("-")
    return (f'<span style="color:{"#86efac" if up else "#fca5a5"};">{"▲" if up else "▼"} '
            f'{m.group(1)[1:]} ({m.group(2)[1:]}%)</span>')


def _sec_market(D, kpis) -> str:
    k = kpis or {}
    cells = []
    for label, name, key, pre in (("NIFTY 50", "Nifty", "nifty", "nifty"), ("BANK NIFTY", "Bank Nifty", "bank", "banknifty")):
        spot = float(k.get(pre + "_spot") or D[key][0] or 0.0)
        if not spot:
            continue
        lo, hi = _roll_levels(D, name)
        day = _chg(k.get(pre + "_change", "")) or _E(f"{D[key][1]:+.2f}%")
        opened = _chg(k.get(pre + "_open_change", ""))
        levels = " · ".join(x for x in (f"put roll ≤ {lo:,.0f}" if lo else "", f"call roll ≥ {hi:,.0f}" if hi else "") if x)
        cells.append(f'<td width="50%" valign="top" style="padding:0 6px;color:#ffffff;">'
                     f'<div style="font-size:11px;color:#94a3b8;">{label}</div>'
                     f'<div style="font-size:22px;font-weight:800;">{spot:,.2f}</div><div style="font-size:12px;">{day}</div>'
                     + (f'<div style="font-size:11px;color:#94a3b8;">from open {opened}</div>' if opened else "")
                     + (f'<div style="font-size:11px;color:#cbd5e1;margin-top:4px;">{levels}</div>' if levels else "") + '</td>')
    if not cells:
        return ""
    vix = f" · India VIX {D['vix']:.2f}" if D["vix"] else ""
    return (f'<div style="background:{_INK};border-radius:10px;padding:12px 8px;margin-bottom:12px;">'
            f'<div style="font-size:11px;color:#94a3b8;padding:0 6px 6px;">{_E(D["date"])} · {_E(D["time"])}{vix}</div>'
            f'<table width="100%" cellpadding="0" cellspacing="0" border="0"><tr>{"".join(cells)}</tr></table></div>')


def _kv_rows(rows: List[Tuple[str, float]]) -> str:
    body = "".join(f'<tr><td style="padding:3px 0;font-size:14px;">{_E(a)}</td>'
                   f'<td align="right" style="font-size:14px;">{_c(v, _inr(v), True)}</td></tr>' for a, v in rows)
    return f'<table width="100%" cellpadding="0" cellspacing="0" border="0">{body}</table>'


def _sec_money(D, kpis) -> str:
    from report_brief import since_last as rb_since
    rows = [("Pillars", D["pil"]), ("Swings", D["sw"]), ("Options today", D["fno"])] + _ledger(kpis)
    body = (f'<div style="font-size:34px;font-weight:800;color:{_col(D["net"])};">{_inr(D["net"])}</div>'
            f'<div style="font-size:12px;color:{_MUT};margin-bottom:8px;">Net after tax and costs · {_pc(D["roi"], 2)} on ₹{D["cap"] / 1e5:.1f} L</div>'
            + _kv_rows(rows) + rb_since(kpis))
    return _card("Money", body)


def _first_flagged(hist: Dict[str, Any], D, key: str) -> str:
    day = hist.setdefault("_alerts", {}).setdefault(D["dt"][0], {})
    mn, label = day.setdefault(key, [D["mn"], D["time"]])
    return label if mn < D["mn"] else ""


def _sec_do_now(D, Q, hist) -> str:
    verbs = {"Exit": "Sell all", "Harvest half": "Sell half"}
    cards = []
    for pri, label, name, text, kind in Q:
        if pri > 3:
            continue
        aged = (D.get("aging") or {}).get(str(name).upper()) if label in ("Exit", "Trim / stop") else None
        if aged and not aged["full"]:
            from exit_aging import age_text
            cmd = (f'<div style="font-size:12px;color:#475569;">Once sold: python portfolio_manager.py remove --ticker {_E(name)}</div>'
                   if label == "Exit" else "")
            cards.append(f'<div style="border-left:4px solid {_NEG};background:#fef2f2;border-radius:6px;padding:8px 10px;margin-bottom:8px;">'
                         f'<div style="font-size:14px;font-weight:800;">{_E(aged["directive"])} {_E(name)} — {_E(age_text(aged))}</div>{cmd}</div>')
            continue
        verb = verbs.get(label, label)
        row = D["mat"].get(name)
        price = f" near {row[2]}" if row and len(row) > 2 else ""
        since = _first_flagged(hist, D, f"{verb}|{name}")
        age = f'<div style="font-size:11px;color:{_WARN};">Open since {_E(since)}</div>' if since else ""
        if aged and aged["day"] > 1:
            from exit_aging import age_text
            age = f'<div style="font-size:11px;color:{_WARN};">{_E(age_text(aged).capitalize())}</div>'
        edge, bg = ((_NEG, "#fef2f2") if pri == 0 or kind == "x" else (_WARN, "#fffbeb"))
        cards.append(f'<div style="border-left:4px solid {edge};background:{bg};border-radius:6px;padding:8px 10px;margin-bottom:8px;">'
                     f'<div style="font-size:15px;font-weight:800;">{_E(verb.upper())} {_E(name)}{_E(price)}</div>'
                     f'<div style="font-size:12.5px;color:#475569;">{_E(text)}</div>{age}</div>')
    body = "".join(cards) or f'<div style="font-size:14px;">No trades to place.</div>'
    if not D["opt"]:
        body += f'<div style="font-size:12px;color:{_MUT};">No open option legs. This report proposes no new ones.</div>'
    return _card("Do now", body)


def _sec_moves(D, H) -> str:
    mv = sum(h["mv"] for h in H)
    rows = []
    for k in ("Spot -2%", "Spot -1%", "Spot +1%", "Spot +2%"):
        if k not in D["stress"] and D["opt"]:
            continue
        pct = int(re.search(r"([+-]\d+)%", k).group(1)) / 100
        rows.append((f"Market {pct:+.0%}", D["stress"].get(k, 0.0) + pct * mv))
    if not rows or not mv:
        return ""
    note = f'<div style="font-size:11px;color:{_MUT};margin-top:6px;">Shares plus options. Share impact is a beta-1 estimate.</div>'
    return _card("If the market moves", _kv_rows(rows) + note)


def _collapsed(parts: List[str]) -> str:
    return ('<details style="margin-bottom:20px;"><summary style="font-size:14px;font-weight:800;padding:10px 0;cursor:pointer;">'
            'Full detail: tables, holdings, options book, engine checks</summary>'
            f'<div style="overflow-x:auto;">{"".join(parts)}</div></details>')


# --------------------------------------------------------------------------- public entry point
def render_priority_layer(md: str, kpis: Optional[Dict[str, Any]] = None, *, title: str = "", session_date: str = "",
                          push_text: str = "", extra_text: str = "", history_path: Optional[str] = None,
                          brief: bool = False) -> str:
    """Build the priority-layer HTML, or "" if the report has no recognisable ledger tables or on any error."""
    try:
        # SA-15 / SA-42: typed ViewModel first (interval JSON).
        # ViewModel fields override markdown-parsed ones where the VM has
        # real structured data (non-empty). The markdown parse (parse_report)
        # remains the authoritative fallback for text-scraped extras (state
        # block, ladders, floor map, engine directives) so that reports never
        # go empty when kpis is thin; but the canonical source of truth for
        # numeric KPI totals is the ViewModel.
        _vm = None
        try:
            from report_view_model import build_view_model as _bvm
            _vm = _bvm(kpis)
        except Exception:
            _vm = None
        D = parse_report(md, extra_text, title, session_date, push_text)
        # SA-42: ViewModel is the canonical source for numeric KPI fields.
        # Populate D from VM where data exists; otherwise keep markdown-parsed.
        if _vm is not None:
            for _k in ("net", "roi", "cap", "gross", "tax", "pil", "sw", "fno",
                       "fno_open", "dn", "theta", "vix", "vixp", "mv", "score",
                       "regime", "opt", "closed", "pill", "swg", "pt", "st", "ot",
                       "ct", "mat", "paper", "greek", "dirs"):
                _v = _vm.get(_k)
                if _v not in (None, "", [], {}, 0.0):
                    D[_k] = _v  # VM is source of truth for numeric fields
            if _vm.get("flash"):
                D["flash"] = _vm["flash"]
        else:
            # No VM available — keep fully markdown-parsed report
            pass
        assets = ((kpis or {}).get("heavyweights") or []) + ((kpis or {}).get("swing_assets") or [])
        if _vm is not None and not any("tax" in a for a in assets):
            md_rows = parse_report(md, extra_text, title, session_date, push_text)
            for _k in ("pill", "swg"):
                D[_k] = md_rows[_k] or D[_k]
        for key, sk, ck in (("nifty", "nifty_spot", "nifty_change"), ("bank", "banknifty_spot", "banknifty_change")):
            if not D[key][0] and kpis and kpis.get(sk):
                D[key] = (float(kpis[sk]), _num(kpis.get(ck, 0)))
        if not (D["pill"] or D["swg"] or D["opt"]):
            return ""
        hist = _hist_load(history_path)
        _hist_update(hist, D)
        _apply_day_margin(hist, D)
        H = holdings(D)
        pk = (kpis or {}).get("prev_kpis") or {}
        P = {"day": None}
        pd = re.search(r"\d\d-[A-Za-z]+-\d{4}", str(pk.get("session_date", "")))
        if pd:
            try:
                P["day"] = datetime.strptime(pd.group(), "%d-%B-%Y").date()
            except ValueError:
                pass
        import report_brief as rb  # imports helpers from this module
        advice = rb.split_advisories(D, kpis)
        Q, F = build_actions(D, P, H)
        D["aging"] = (kpis or {}).get("exit_aging") or {}
        top: List[str] = []
        if brief:
            for fn, args in ((_sec_market, (D, kpis)), (rb.headline, (D, Q)), (_sec_timing, (D,)),
                             (_sec_do_now, (D, Q, hist)), (rb.pending_exits, (D,)), (_sec_money, (D, kpis)), (rb.levels, (D, kpis)),
                             (rb.watch_stocks, (D, H, kpis)), (rb.market_read, (D, kpis, advice)),
                             (_sec_moves, (D, H)), (rb.next_entries, (D,)),
                             (rb.closed_today, (kpis,))):
                try:
                    top.append(fn(*args))
                    if fn is rb.closed_today and top[-1]:
                        D["hide_closed"] = True   # one "Closed today" table per report
                except Exception:
                    _log.exception("priority layer section %s failed", fn.__name__)
            # The sale command is already on the Do now card; print it once.
            Q = [(*q[:3], q[3].split(" It stays listed")[0], q[4]) for q in Q]
        _hist_save(history_path, hist)
        banks = frozenset((kpis or {}).get("bank_tickers") or DEFAULT_BANKS)
        parts = []
        for fn, args in (*(() if brief else ((_sec_timing, (D,)),)), (_sec_hero, (D, P, Q, F, kpis)), (_sec_actions, (Q,)), (_sec_together, (D, H, banks)), (_sec_state, (D,)),
                         (_sec_checks, (F,)), (_sec_holdings, (D, H)), (_sec_options, (D, hist)),
                         *(((rb.paper_book, (kpis,)),) if brief else ())):
            try:
                parts.append(fn(*args))
            except Exception:  # one broken card must never take down the rest
                _log.exception("priority layer section %s failed", fn.__name__)
        return "".join(top) + _collapsed(parts) if brief else "".join(parts)
    except Exception:
        _log.exception("priority layer skipped")
        return ""
