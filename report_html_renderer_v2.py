#!/usr/bin/env python3
"""
========================================================================================
REPORT HTML RENDERER V2: MODULARIZED UNIVERSAL NEUTRAL STYLING ENGINE (EMAIL & WEB SAFE)
========================================================================================
Modularized version of report_html_renderer.py with component functions extracted:
- render_email_head()      - head with meta tags, fonts, CSS classes
- render_email_canvas()    - outer canvas wrapper
- render_header_block()   - header block (title, session date, badges)
- render_kpi_table_section() - KPI grid wrapper
- render_flash_alert_section() - flash alert box wrapper
- render_priority_layer_section() - priority layer wrapper
- render_intelligence_banner_section() - intelligence banner wrapper
- render_body_sections()  - body sections wrapper
- render_glossary()       - glossary component
- render_footer()         - footer component
- render_email_card()     - main card wrapper combining all components

Same output as report_html_renderer.py - verified via testing.
Zero external dependencies (pure Python standard library).
========================================================================================
"""

import re
import os
import sys
import html
import logging
from typing import Optional, Dict, Any, Tuple, List
from trade_classifier import classify_risk  # sweep: datetime was unused (now_ist used)
from ist_clock import now_ist

try:  # ENH-19: one-minute priority layer. Stdlib-only; render_priority_layer never raises.
    from report_priority_layer import render_priority_layer
except ImportError:  # pragma: no cover - partial deploy; the report simply renders without the layer
    render_priority_layer = None

_logger = logging.getLogger("sutrana.html_renderer")


# ---------------------------------------------------------------------------
# P3: Email body size budget — trim trailing <details> sections to stay under
# Gmail's 102 KB inline limit. Priority layer + footer always kept.
# ---------------------------------------------------------------------------
EMAIL_BODY_MAX_BYTES_DEFAULT = 98_000
_DETAILS_TOKEN = re.compile(r"<details\b|</details\s*>", re.IGNORECASE)


def fit_email_body(html_body: str, max_bytes: Optional[int] = None) -> str:
    """Trim an email HTML body to the size budget by dropping trailing top-level <details> audit sections.

    Everything outside <details> (header, flash alert, one-minute priority layer, footer) is kept. A short note says
    that the full report is attached. Returns the input unchanged when it already fits or has no sections to drop.
    Budget: ``max_bytes`` argument, else env SUTRANA_EMAIL_BODY_MAX_BYTES, else EMAIL_BODY_MAX_BYTES_DEFAULT.
    """
    if max_bytes is None:
        try:
            max_bytes = int(os.getenv("SUTRANA_EMAIL_BODY_MAX_BYTES", str(EMAIL_BODY_MAX_BYTES_DEFAULT)))
        except ValueError:
            max_bytes = EMAIL_BODY_MAX_BYTES_DEFAULT
    size = len(html_body.encode("utf-8"))
    if max_bytes <= 0 or size <= max_bytes:
        return html_body
    blocks: List[Tuple[int, int]] = []
    depth, start = 0, 0
    for m in _DETAILS_TOKEN.finditer(html_body):
        if m.group().startswith("</"):
            depth = max(0, depth - 1)
            if depth == 0:
                blocks.append((start, m.end()))
        else:
            if depth == 0:
                start = m.start()
            depth += 1
    if not blocks:
        return html_body
    note_tpl = ('<div style="margin:12px 0;padding:10px 14px;border-left:4px solid #b45309;background:#fffbeb;font-size:12px;color:#475569;">'
                '{n} detailed audit section{s} left out of this email body to stay under the mail client size limit. '
                'The complete report is attached (.html and .md).</div>')
    drop: List[Tuple[int, int]] = []
    new_size = size
    for b in reversed(blocks):
        if new_size <= max_bytes - 400:
            break
        drop.append(b)
        new_size -= len(html_body[b[0]:b[1]].encode("utf-8"))
    if not drop:
        return html_body
    drop.sort()
    note = note_tpl.format(n=len(drop), s="" if len(drop) == 1 else "s")
    out, cursor = [], 0
    for i, (a, b) in enumerate(drop):
        out.append(html_body[cursor:a])
        if i == 0:
            out.append(note)
        cursor = b
    out.append(html_body[cursor:])
    return "".join(out)


# ---------------------------------------------------------------------------
# Email-safe HTML helpers (same as report_html_renderer.py)
# ---------------------------------------------------------------------------
def inline_style(tag: str, css: Dict[str, str]) -> str:
    """Return an opening HTML tag with inline styles, e.g. '<div style="...">'."""
    pairs = "; ".join(f"{k}:{v}" for k, v in css.items())
    return f'<{tag} style="{pairs}">'


def grid_row(cells: List[Dict[str, Any]]) -> str:
    """Build an email-safe <tr> from a list of cell dictionaries.

    Each cell: {"content": <html fragment>, "width_pct": str (default "25%"),
                "style": dict (optional inline style overrides for the <td>)}.
    """
    tds = []
    for c in cells:
        width = c.get("width_pct", "25%")
        sty = c.get("style") or {}
        style_pairs = "; ".join(f"{k}:{v}" for k, v in sty.items()) if sty else ""
        extra = f' style="{style_pairs}"' if style_pairs else ""
        tds.append(f'<td width="{width}"{extra}>{c["content"]}</td>')
    return "<tr>" + "".join(tds) + "</tr>"


def _to_float(v: Any, default: float = 0.0) -> float:
    """Safely coerce a value to float; returns `default` for non-numeric strings like '—'."""
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return float(str(v).replace("₹", "").replace(",", "").strip())
    except (TypeError, ValueError):
        return default


def build_kpi_grid(k: Dict[str, str]) -> str:
    """Build the four-tile KPI strip (Nifty, Bank Nifty, Options Net, Swings Net).

    Accepts *already-formatted display strings* (e.g. '₹24,512.30', '+1.2%', '—'),
    so it never raises the class of ValueError that happens when a raw number
    formatter receives a non-numeric string. Returns a single <tr>...</tr>.
    """
    label_style = {"font-size": "10px", "font-weight": "700", "color": "#64748b",
                   "text-transform": "uppercase", "letter-spacing": "0.5px"}
    value_style = {"font-size": "18px", "font-weight": "800", "color": "#0f172a",
                   "margin-top": "4px", "font-family": "'JetBrains Mono', Consolas, monospace"}
    line2_style = {"font-size": "11px", "font-weight": "700", "margin-top": "2px"}
    line3_style = {"font-size": "10px", "font-weight": "600", "margin-top": "3px",
                   "font-family": "'JetBrains Mono', Consolas, monospace"}

    def _tile(label: str, value: str, line2: str, line2_color: str,
              line3: str, line3_color: str, accent: str) -> Dict[str, Any]:
        content = (
            inline_style("div", label_style) + f"{label}</div>"
            + inline_style("div", value_style) + f"{value}</div>"
            + inline_style("div", {**line2_style, "color": line2_color}) + f"{line2}</div>"
            + inline_style("div", {**line3_style, "color": line3_color}) + f"{line3}</div>"
        )
        return {
            "content": content,
            "width_pct": "25%",
            "style": {
                "background-color": "#ffffff",
                "border": "1px solid #e2e8f0",
                "border-top": f"3px solid {accent}",
                "border-radius": "6px",
                "padding": "12px 14px",
                "vertical-align": "top",
                "box-shadow": "0 1px 3px rgba(0,0,0,0.03)",
            },
        }

    cells = [
        _tile("NIFTY 50 CASH SPOT", k.get("nifty_spot", "—"), k.get("nifty_change", ""),
              k.get("nifty_color", "#64748b"), k.get("nifty_open_change", ""),
              k.get("nifty_open_color", "#64748b"), "#2563eb"),
        _tile("BANK NIFTY CASH SPOT", k.get("banknifty_spot", "—"), k.get("bn_change", ""),
              k.get("bn_color", "#64748b"), k.get("bn_open_change", ""),
              k.get("bn_open_color", "#64748b"), "#059669"),
        _tile("OPTIONS NET (31.2%)", k.get("options_net", "—"), k.get("options_sub", ""),
              "#15803d", k.get("options_detail", ""), "#475569", "#7c3aed"),
        _tile("SWINGS NET (20.8%)", k.get("swings_net", "—"), k.get("swings_sub", ""),
              "#15803d", k.get("swings_detail", ""), "#475569", "#d97706"),
    ]
    return grid_row(cells)


# ---------------------------------------------------------------------------
# Component functions (modularized HTML template)
# ---------------------------------------------------------------------------
def render_email_head(page_title: str) -> str:
    """Render the <head> section with meta tags, fonts, and CSS classes."""
    return """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline' https://fonts.googleapis.com; font-src https://fonts.gstatic.com; img-src 'self' data:;">
  <meta name="color-scheme" content="light dark">
  <meta name="supported-color-schemes" content="light dark">
  <title>""" + page_title + """</title>
  <link rel="preconnect" href="https://fonts.googleapis.com">
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
  <link href="https://fonts.googleapis.com/css2?family=JetBrains+Mono:wght@400;500;600;700&family=Inter:wght@400;500;600;700;800&display=swap" rel="stylesheet">
  <style>
    /* Global Base Reset & Neutral Contrast Settings */
    body {
      margin: 0;
      padding: 0;
      background-color: #f8fafc;
      color: #0f172a;
      font-family: 'Inter', -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif;
      -webkit-font-smoothing: antialiased;
      line-height: 1.5;
    }
    table { border-collapse: collapse; }
    a { color: #2563eb; text-decoration: none; }
    details.desk-commentary-box summary .label-collapse { display: none; }
    details.desk-commentary-box[open] summary .label-expand { display: none; }
    details.desk-commentary-box[open] summary .label-collapse { display: inline; }
    
    /* Email Dark-Mode Neutral Shield: Ensure inner container retains light contrast */
    @media (prefers-color-scheme: dark) {
      .email-canvas { background-color: #0f172a !important; }
      .email-card { background-color: #ffffff !important; color: #0f172a !important; }
    }
    /* SA-37: reduced motion - respect user preferences in web render */
    @media (prefers-reduced-motion: reduce) {
      * { animation: none !important; transition: none !important; }
    }
    @media only screen and (max-width: 768px) {
      .email-container { padding: 10px 6px !important; }
      .kpi-table, .kpi-table tbody, .kpi-table tr { display: block !important; width: 100% !important; }
      .kpi-table td { display: block !important; width: 100% !important; margin-bottom: 8px !important; box-sizing: border-box !important; }
    }

    /* B-02: Compact reusable CSS classes to shrink inline-style byte count (table cells / badges) */
    .tbl-wrap { overflow-x:auto; margin:14px 0; border:1px solid #e2e8f0; border-radius:6px; background-color:#ffffff; }
    .tbl { width:100%; border-collapse:collapse; text-align:left; font-size:12px; font-family:-apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif; background-color:#ffffff; }
    .tbl th { padding:10px 12px; font-weight:700; color:#334155; font-size:11px; text-transform:uppercase; letter-spacing:0.5px; border-bottom:2px solid #cbd5e1; white-space:nowrap; background-color:#f1f5f9; }
    .tbl td { padding:9px 12px; border-bottom:1px solid #f1f5f9; font-family:'JetBrains Mono', Consolas, Monaco, monospace; font-size:12px; white-space:nowrap; }
    .tbl tr.bg-alt td { background-color:#f8fafc; }
    .tbl tr.bold-row td { background-color:#f8fafc; border-top:2px solid #cbd5e1; font-weight:700; }
    .tbl td.num { color:#0f172a; font-weight:500; }
    .tbl td.num.pos { color:#15803d; font-weight:700; }
    .tbl td.num.neg { color:#b91c1c; font-weight:700; }
    .pill { display:inline-block; padding:2px 8px; border-radius:4px; font-size:10px; font-weight:700; font-family:'JetBrains Mono', Consolas, monospace; }
    .pill.hold { background-color:#eff6ff; color:#1d4ed8; border:1px solid #bfdbfe; }
    .pill.intact { background-color:#dcfce7; color:#166534; border:1px solid #86efac; }
    .pill.closed { background-color:#f3f4f6; color:#374151; border:1px solid #d1d5db; }
    .pill.accum { background-color:#fef9c3; color:#854d0e; border:1px solid #fde047; }
    .pill.danger { background-color:#fee2e2; color:#991b1b; border:1px solid #fca5a5; }
    .pill.aggressive { background-color:#fee2e2; color:#991b1b; border:1px solid #fca5a5; }
    .pill.conservative { background-color:#dcfce7; color:#166534; border:1px solid #86efac; }
    .pill.safe { background-color:#eff6ff; color:#1d4ed8; border:1px solid #bfdbfe; }

    /* B-03: Layout & typography utilities (replace repeated inline styles) */
    .email-canvas { background-color:#f8fafc; color:#0f172a; font-family:'Inter', -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif; margin:0; padding:0; }
    .email-container { padding:0 12px; }
    .email-card { width:100%; max-width:940px; background-color:#ffffff; border:1px solid #e2e8f0; border-radius:10px; overflow:hidden; box-shadow:0 4px 12px rgba(0,0,0,0.05); text-align:left; }
    .card-inner { padding:24px 28px; }
    .section-title { margin:0 0 6px 0; font-size:22px; font-weight:800; color:#0f172a; letter-spacing:-0.4px; }
    .section-meta { font-size:12px; color:#64748b; font-family:-apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif; }
    .kpi-table { margin-bottom:20px; border-collapse:separate; border-spacing:8px 0; }
    .flash-alert { display:inline-block; padding:4px 10px; border-radius:4px; font-size:11px; font-weight:700; margin-right:6px; }
    .badge-verified { background-color:#dcfce7; color:#166534; border:1px solid #86efac; }
    .badge-tax { background-color:#eff6ff; color:#1d4ed8; border:1px solid #bfdbfe; }
    .kpi-label { font-size:10px; font-weight:700; color:#64748b; text-transform:uppercase; letter-spacing:0.5px; }
    .kpi-value { font-size:18px; font-weight:800; color:#0f172a; }
    .section-separator { border-bottom:1px solid #e2e8f0; padding-bottom:16px; margin-bottom:20px; }
    .card-header { padding-bottom:16px; border-bottom:1px solid #e2e8f0; margin-bottom:20px; }
    .card-inner { padding:24px 28px; }
    .table-wrap { overflow-x:auto; margin:14px 0; border:1px solid #e2e8f0; border-radius:6px; background-color:#ffffff; }
    .data-table { width:100%; border-collapse:collapse; text-align:left; font-size:12px; font-family:-apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif; background-color:#ffffff; }
    .data-table th { padding:10px 12px; font-weight:700; color:#334155; font-size:11px; text-transform:uppercase; letter-spacing:0.5px; border-bottom:2px solid #cbd5e1; white-space:nowrap; background-color:#f1f5f9; }
    .data-table td { padding:9px 12px; border-bottom:1px solid #f1f5f9; font-family:'JetBrains Mono', Consolas, Monaco, monospace; font-size:12px; white-space:nowrap; }
    .data-table tr.bg-alt td { background-color:#f8fafc; }
    .data-table tr.bold-row td { background-color:#f8fafc; border-top:2px solid #cbd5e1; font-weight:700; }
    .data-table td.num { color:#0f172a; font-weight:500; }
    .data-table td.num.pos { color:#15803d; font-weight:700; }
    .data-table td.num.neg { color:#b91c1c; font-weight:700; }

    /* Footer styles */
    .footer-text { font-size:11px; color:#64748b; font-family:'JetBrains Mono', Consolas, monospace; line-height:1.7; }
    .disclaimer { font-size:10px; color:#64748b; }
    .copyright { color:#0f172a; font-weight:700; }
  </style>
</head>
"""


def render_email_canvas_open() -> str:
    """Render the opening outer canvas table wrapper."""
    return """<body class="email-canvas">

  <!-- Outer Canvas Table (Centers Report & Adapts to White/Black Mail Chrome) -->
  <table width="100%" cellpadding="0" cellspacing="0" border="0" class="email-canvas">
    <tr>
      <td align="center" class="email-container">

        <!-- Main Enclosed Card (Guarantees Crisp Contrast on Any Client) -->
        <table width="940" cellpadding="0" cellspacing="0" border="0" class="email-card">
          <tr>
            <td class="card-inner">

"""


def render_header_block(headline_title: str, session_date: str, generation_timestamp: str) -> str:
    """Render the header block with title, session date, and badges."""
    return """              <!-- Header Block -->
              <table width="100%" cellpadding="0" cellspacing="0" border="0" class="section-separator">
                <tr>
                  <td style="vertical-align:middle;">
                    <h1 class="section-title">⚡ """ + headline_title + """</h1>
                    <div class="section-meta">
                      Trading Session: <strong>""" + session_date + """</strong> &nbsp;&bull;&nbsp; 
                      Generated: <strong>""" + generation_timestamp + """</strong> &nbsp;&bull;&nbsp; 
                      Platform: <strong>SuTrAna - Sunil's Trade Analyzer (v19)</strong>
                    </div>
                  </td>
                  <td align="right" style="vertical-align:middle; white-space:nowrap;">
                    <span class="flash-alert badge-verified">● PROTOCOL VERIFIED</span>
                    <span class="flash-alert badge-tax">F&O 31.2% &amp; STCG 20.8%</span>
                  </td>
                </tr>
              </table>
"""


def render_kpi_table_section(kpi_grid: str) -> str:
    """Render the KPI highlights grid section wrapper."""
    return """              <!-- KPI Highlights Grid (Universal Table Layout - Never Breaks in Email) -->
              <table width="100%" cellpadding="0" cellspacing="0" border="0" class="kpi-table">
                """ + kpi_grid + """
              </table>
"""


def render_flash_alert_section(push_box_html: str) -> str:
    """Render the flash alert box section wrapper."""
    return """              <!-- Flash Alert Box -->
              """ + push_box_html + """
"""


def render_priority_layer_section(priority_layer_html: str) -> str:
    """Render the one-minute priority layer section wrapper."""
    return """              <!-- ENH-19 One-Minute Priority Layer: result, what to do, shares+options, engine state/checks, holdings, options book -->
              """ + priority_layer_html + """
"""


def render_intelligence_banner_section(intelligence_banner_html: str) -> str:
    """Render the intelligence banner section wrapper."""
    return """              <!-- Intelligence & Closed-Loop Learning Executive Banner -->
              """ + intelligence_banner_html + """
"""


def render_body_sections(body_content_html: str) -> str:
    """Render the body sections wrapper."""
    return """              <!-- Body Sections -->
              """ + body_content_html + """
"""


def render_glossary() -> str:
    """Render the collapsible acronym and metric glossary."""
    return """              <!-- Collapsible Acronym & Metric Glossary -->
              <details class="details-glossary">
                <summary class="details-summary">&#128214; Acronym &amp; Metric Glossary (Click to expand: BSM, CSS, STCG, LTCG, GEX, PCR, FLD)</summary>
                <div class="details-content">
                  <strong>BSM (Black-Scholes-Merton):</strong> Theoretical option pricing model for Greeks (&Delta;, &Gamma;, &Theta;, &nu;). Never used for new entries when live quotes fail.<br>
                  <strong>CSS (Composite Success Score):</strong> Weighted overnight forecast accuracy (0&ndash;100%) combining Directional Hit and Amplitude Accuracy.<br>
                  <strong>STCG / LTCG / F&amp;O Tax:</strong> Statutory Indian taxes &mdash; 20.80% STCG (&lt;12m equity), 12.50% LTCG (&ge;12m equity), 31.20% F&amp;O net-of-loss (brokerage excluded).<br>
                  <strong>MTM / OI / PCR / Max Pain:</strong> Mark-to-Market unrealized P&amp;L; Open Interest; Put-Call Ratio; expiry strike minimizing writer payout.<br>
                  <strong>GEX / CoC / FLD / Pring K / Hurst H:</strong> Net dealer Gamma Exposure; Futures Cost of Carry; Cycle FLD timing; Pring Special K regime; Hurst trend persistence (&gt;0.5 trending).
                </div>
              </details>
"""


def render_footer() -> str:
    """Render the footer and copyright section."""
    return """              <!-- Footer & Copyright -->
              <table width="100%" cellpadding="0" cellspacing="0" border="0" class="section-separator">
                <tr>
                  <td align="center" class="footer-text">
                    Deterministic Execution by FullSpectrumTradingEngine &bull; Canonical Trading Desk Protocol &bull; Real-Time Settlement<br>
                    <span class="disclaimer">Disclaimer: Model output for personal research only &mdash; not investment advice. Costs and tax provisions are indicative estimates; see report header for data sources &amp; models used.</span><br>
                    <span class="copyright">&copy; 2026 SuTrAna - Sunil's Trade Analyzer. All rights reserved.</span>
                  </td>
                </tr>
              </table>
"""


def render_email_canvas_close() -> str:
    """Render the closing outer canvas table wrapper."""
    return """
            </td>
          </tr>
        </table>

      </td>
    </tr>
  </table>

</body>
</html>
"""

def convert_report_markdown_to_html(
    md_content: str, 
    filename_hint: str = "Interval Report",
    kpis: Optional[Dict[str, Any]] = None,
    leg_history_path: Optional[str] = None,
) -> str:
    """
    Converts a standardized 6-section interval report markdown into a complete, neutral HTML page.
    Phase C2: When `kpis` dictionary is provided, uses exact structured metrics rather than regex scraping.
    """
    # 1. Extract Title & Session Date
    title_match = re.search(r'^#\s*(.*?)$', md_content, re.MULTILINE)
    headline_title = title_match.group(1).strip() if title_match else filename_hint
    
    date_match = re.search(r'\*\*Trading Session Date:\*\*\s*(.*?)(?:  |\n)', md_content)
    session_date = date_match.group(1).strip() if date_match else now_ist().strftime("%A, %d-%B-%Y")
    if kpis and "session_date" in kpis:
        session_date = str(kpis["session_date"])

    # 2. Extract Push Alert
    push_text = "Trading Desk Execution Pulse Active"
    push_match = re.search(r'### (?:SECTION 1:.*|FLASH ALERT.*)\n+```(?:text)?\n(.*?)\n```', md_content, re.DOTALL)
    if push_match:
        push_text = push_match.group(1).strip()
    elif kpis and "push_alert" in kpis:
        push_text = str(kpis["push_alert"])

    payload_bytes = len(push_text.encode('utf-8'))
    push_box_html = f"""
  <div style="background-color:#f0fdf4; border:1px solid #bbf7d0; border-left:4px solid #16a34a; border-radius:6px; padding:12px 16px; margin-bottom:20px; display:flex; justify-content:space-between; align-items:center;">
    <div>
      <span style="font-size:10px; color:#15803d; display:block; margin-bottom:3px; font-weight:700; letter-spacing:0.5px; text-transform:uppercase;">⚡ FLASH ALERT (LOCKSCREEN PUSH)</span>
      <div style="font-family:'JetBrains Mono', Consolas, monospace; font-size:13px; color:#166534; font-weight:700; word-break:break-all;">{push_text}</div>
    </div>
    <span style="font-family:'JetBrains Mono', Consolas, monospace; font-size:11px; padding:3px 8px; border-radius:4px; background:#dcfce7; color:#166534; border:1px solid #86efac; font-weight:700; white-space:nowrap; margin-left:12px;">{payload_bytes} / 200 Bytes</span>
  </div>
"""

    # ENH: Hero delta bar + data flag count (uses kpis when available)
    hero_html = ""
    if kpis:
        _df = kpis.get("data_flags") or kpis.get("data_flag_list") or []
        if isinstance(_df, dict):
            _df = list(_df)
        if isinstance(_df, list) and _df:
            top_keys = ", ".join(str(x.get("key") if isinstance(x, dict) else x) for x in _df[:3])
            hero_html += (
                f'  <div style="background-color:#ffffff; border:1px solid #e2e8f0; border-radius:6px; padding:12px 16px; margin-bottom:20px; font-size:12px; font-family:Consolas, monospace;">'
                f'<span style="font-weight:700; color:#0f172a;">Data Flags: <strong>{len(_df)}</strong></span>'
                f' &bull; Top: {top_keys}</div>\n'
            )
        prev_kpis = kpis.get("prev_kpis") or {}
        if isinstance(prev_kpis, dict):
            deltas = []
            for _k in ("nifty_spot", "options_net", "swings_net"):
                _cur = kpis.get(_k)
                _prev = prev_kpis.get(_k)
                if _cur is not None and _prev is not None:
                    try:
                        _d = float(_cur) - float(_prev)
                    except (TypeError, ValueError):
                        continue
                    if _d:
                        deltas.append(f"{_k.replace('_', ' ').title()}: {(_d > 0 and '+' or '-')}{abs(_d):,.0f}")
            if deltas:
                hero_html += (
                    f'  <div style="background-color:#ffffff; border:1px solid #e2e8f0; border-radius:6px; padding:12px 16px; margin-bottom:20px; font-size:12px; font-family:Consolas, monospace;">'
                    f'<span style="font-weight:700; color:#0f172a;">Hero Delta:</span> &bull; ' + " &bull; ".join(deltas) + '</div>\n'
                )
    push_box_html += hero_html

    # 3. Extract KPIs (Nifty, Bank Nifty, Options Net, Swings Net)
    # Phase C2: Prioritize structured `kpis` dict if passed
    if kpis:
        n_val = kpis.get("nifty_spot", 0.0)
        nifty_spot = f"₹{n_val:,.2f}" if isinstance(n_val, (int, float)) else str(n_val)
        nifty_change = kpis.get("nifty_change", "Live Index Benchmark")
        kpi_nifty_open_change = kpis.get("nifty_open_change", "")
        kpi_nifty_open_color = "#15803d" if "+" in kpi_nifty_open_change else ("#b91c1c" if "-" in kpi_nifty_open_change else "#64748b")
        
        bn_val = kpis.get("banknifty_spot")
        bn_spot = f"₹{bn_val:,.2f}" if isinstance(bn_val, (int, float)) else (str(bn_val) if bn_val else "—")
        bn_change = kpis.get("banknifty_change", "Live Banking Benchmark")
        kpi_bn_open_change = kpis.get("banknifty_open_change", "")
        kpi_bn_open_color = "#15803d" if "+" in kpi_bn_open_change else ("#b91c1c" if "-" in kpi_bn_open_change else "#64748b")
        
        opt_net_val = kpis.get("options_net", 0.0)
        options_net = f"+₹{opt_net_val:,.2f}" if isinstance(opt_net_val, (int, float)) and opt_net_val >= 0 else (f"-₹{abs(opt_net_val):,.2f}" if isinstance(opt_net_val, (int, float)) else str(opt_net_val))
        options_sub = kpis.get("options_sub", f"ROI: {kpis.get('options_roi', '0.00%')}")
        kpi_options_detail = kpis.get("options_detail", "")
        
        sw_net_val = kpis.get("swings_net", 0.0)
        swings_net = f"+₹{sw_net_val:,.2f}" if isinstance(sw_net_val, (int, float)) and sw_net_val >= 0 else (f"-₹{abs(sw_net_val):,.2f}" if isinstance(sw_net_val, (int, float)) else str(sw_net_val))
        swings_sub = kpis.get("swings_sub", "Active Capital Cushion")
        kpi_swings_detail = kpis.get("swings_detail", "")
    else:
        # Regex fallback with dynamic (not hardcoded stale) defaults
        nifty_spot = "—"
        nifty_change = "Index Benchmark"
        n_match = re.search(r'Nifty 50 Cash (?:Spot|Settlement Close).*?:\*\*\s*\*\*?(₹?[0-9,.]+)\*?\*?\s*(?:\*(.*?)\*)?', md_content)
        if n_match:
            nifty_spot = n_match.group(1)
            if n_match.group(2): nifty_change = n_match.group(2).strip()

        kpi_nifty_open_change = ""
        n_open_m = re.search(r'From Open:\s*([+-]?[0-9,.]+\s*pts\s*\([+-]?[0-9,.]+%\))', md_content)
        if n_open_m:
            kpi_nifty_open_change = f"From Open: {n_open_m.group(1)}"
        kpi_nifty_open_color = "#15803d" if "+" in kpi_nifty_open_change else ("#b91c1c" if "-" in kpi_nifty_open_change else "#64748b")

        bn_spot = "—"
        bn_change = "Banking Benchmark"
        bn_match = re.search(r'Bank Nifty Cash (?:Spot|Settlement Close).*?:\*\*\s*\*\*?(₹?[0-9,.]+)\*?\*?\s*(?:\*(.*?)\*)?', md_content)
        if bn_match:
            bn_spot = bn_match.group(1)
            if bn_match.group(2): bn_change = bn_match.group(2).strip()

        kpi_bn_open_change = ""
        bn_open_m = re.findall(r'From Open:\s*([+-]?[0-9,.]+\s*pts\s*\([+-]?[0-9,.]+%\))', md_content)
        if len(bn_open_m) > 1:
            kpi_bn_open_change = f"From Open: {bn_open_m[1]}"
        elif len(bn_open_m) == 1:
            kpi_bn_open_change = f"From Open: {bn_open_m[0]}"
        kpi_bn_open_color = "#15803d" if "+" in kpi_bn_open_change else ("#b91c1c" if "-" in kpi_bn_open_change else "#64748b")

        options_net = "—"
        options_sub = "Net Capital ROI"
        kpi_options_detail = ""
        opt_match = re.search(r'\*\*(?:Combined Options Book|TOTAL DERIVATIVE BOOK|COMBINED STRANGLE):\*\*.*?Net Profit:?\s*\*\*?(\+?₹?[0-9,.]+)\*?\*?(?:\s*\(ROI:\s*(\+?[0-9.%]+)\))?', md_content)
        if opt_match:
            options_net = opt_match.group(1)
            if opt_match.group(2): options_sub = f"ROI: {opt_match.group(2)}"

        swings_net = "—"
        swings_sub = "Clean Cash Cushion"
        kpi_swings_detail = ""
        sw_match = re.search(r'\*\*(?:Combined Equity Swings|ACTIVE SWINGS|BASKET B TOTAL):\*\*.*?Net (?:Take-Home|Post-Tax Profit):?\s*\*\*?(\+?₹?[0-9,.]+)\*?\*?', md_content)
        if sw_match:
            swings_net = sw_match.group(1)

    # 4. Parse Sections into Cards
    sections = re.split(r'\n(?=### )', md_content)
    body_panels = []

    for sec in sections:
        sec = sec.strip()
        if not sec: continue
        
        # Skip Flash Alert (already processed in push_box_html)
        if "FLASH ALERT" in sec or "SECTION 1:" in sec:
            continue
            
        header_m = re.match(r'###\s*(.*?)\n', sec)
        if not header_m:
            continue
            
        sec_title = html.escape(header_m.group(1).strip(), quote=False)
        sec_body = html.escape(sec[header_m.end():].strip(), quote=False)
        
        # Replace markdown tables with styled HTML tables
        def table_replacer(match):
            return parse_markdown_table_to_html(match.group(0))
            
        table_pattern = re.compile(r'(\|[^\n]+\|\n\|[-: |]+\|\n(?:\|[^\n]+\|\n?)+)')
        sec_body_html = table_pattern.sub(table_replacer, sec_body)
        
        # Convert sub-headings H4
        sec_body_html = re.sub(r'^####\s*(.*?)(?:\n|$)', r'<h4 style="color:#1e3a8a; margin:16px 0 8px 0; font-size:13px; font-weight:700; text-transform:uppercase; letter-spacing:0.3px;">\1</h4>\n', sec_body_html, flags=re.MULTILINE)

        # Convert markdown bullet points and paragraphs
        lines = sec_body_html.split("\n")
        in_list = False
        formatted_lines = []
        for line in lines:
            line_str = line.strip()
            if line_str.startswith("* ") or line_str.startswith("- "):
                if not in_list:
                    formatted_lines.append('<ul style="margin:10px 0 14px 20px; padding:0; color:#334155;">')
                    in_list = True
                content = line_str[2:].strip()
                content = re.sub(r'\*\*(.*?)\*\*', r'<strong style="color:#0f172a; font-weight:700;">\1</strong>', content)
                content = re.sub(r'`(.*?)`', r'<code style="font-family:\'JetBrains Mono\', Consolas, monospace; background:#f1f5f9; color:#0f172a; padding:2px 6px; border-radius:4px; font-size:11px; border:1px solid #e2e8f0;">\1</code>', content)
                formatted_lines.append(f'<li style="margin-bottom:6px; font-size:13px;">{content}</li>')
            else:
                if in_list:
                    formatted_lines.append('</ul>')
                    in_list = False
                table_tags = ("<div", "<h4", "<table", "</table", "<thead", "</thead", "<tbody", "</tbody", "<tr", "</tr", "<th", "</th", "<td", "</td")
                if any(line_str.startswith(tag) for tag in table_tags) or not line_str:
                    formatted_lines.append(line)
                else:
                    content = line
                    content = re.sub(r'\*\*(.*?)\*\*', r'<strong style="color:#0f172a; font-weight:700;">\1</strong>', content)
                    content = re.sub(r'`(.*?)`', r'<code style="font-family:\'JetBrains Mono\', Consolas, monospace; background:#f1f5f9; color:#0f172a; padding:2px 6px; border-radius:4px; font-size:11px; border:1px solid #e2e8f0;">\1</code>', content)
                    formatted_lines.append(f'<p style="margin-bottom:8px; font-size:13px; color:#1e293b; line-height:1.6;">{content}</p>')
                    
        if in_list:
            formatted_lines.append('</ul>')
            
        panel_content = "\n".join(formatted_lines)
        if "STRATEGIC DESK COMMENTARY" in sec_title.upper():
            panel_html = f"""
  <details class="desk-commentary-box" style="background-color:#ffffff; border:1px solid #e2e8f0; border-left:4px solid #2563eb; border-radius:8px; margin-bottom:20px; overflow:hidden; box-shadow:0 1px 3px rgba(0,0,0,0.04);">
    <summary style="cursor:pointer; background-color:#f8fafc; padding:11px 16px; font-size:13px; font-weight:700; color:#0f172a; list-style:none;">
      &#128202; {sec_title} <span class="label-expand" style="font-size:11px; color:#2563eb; font-weight:600; margin-left:8px;">(&#9654; Click to expand)</span><span class="label-collapse" style="font-size:11px; color:#64748b; font-weight:600; margin-left:8px;">(&#9660; Click to collapse)</span>
    </summary>
    <div style="padding:14px 16px; color:#1e293b; font-size:13px; line-height:1.6; border-top:1px solid #e2e8f0;">
      {panel_content}
    </div>
  </details>
"""
            body_panels.insert(0, panel_html)
        else:
            sec_id, default_open = _section_stable_id(sec_title)
            open_attr = " open" if default_open else ""
            panel_html = f"""
  <details id="{sec_id}"{open_attr} style="background-color:#ffffff; border:1px solid #e2e8f0; border-radius:8px; margin-bottom:20px; overflow:hidden; box-shadow:0 1px 3px rgba(0,0,0,0.04);">
    <summary style="cursor:pointer; background-color:#f8fafc; border-bottom:1px solid #e2e8f0; padding:11px 16px; display:flex; justify-content:space-between; align-items:center; list-style:none;">
      <span style="font-size:14px; font-weight:700; color:#0f172a; letter-spacing:-0.2px;">📊 {sec_title}</span>
      <span style="font-family:\'JetBrains Mono\', Consolas, monospace; font-size:10px; padding:2px 8px; border-radius:4px; background:#e2e8f0; color:#475569; font-weight:700;">CANONICAL AUDIT</span>
    </summary>
    <div style="padding:16px; color:#1e293b; font-size:13px; line-height:1.6;">
      {panel_content}
    </div>
  </details>
"""
            body_panels.append(panel_html)

    charts_html = _render_wp_e_charts_html(kpis or {})
    if charts_html:
        body_panels.append(charts_html)
    full_body = "\n".join(body_panels)
    intelligence_banner_html = render_intelligence_banner(kpis)

    # ENH-19: one-minute priority layer. Built from the same markdown as the detailed sections below,
    # so both views agree by construction. SUTRANA_PRIORITY_LAYER=0 is the kill switch.
    priority_layer_html = ""
    if render_priority_layer is not None and os.getenv("SUTRANA_PRIORITY_LAYER", "1").strip() != "0":
        _banner_text = html.unescape(re.sub(r"<[^>]+>", " ", intelligence_banner_html))
        _kpi_text = " ".join(str((kpis or {}).get(_k, "")) for _k in ("options_detail", "swings_detail", "options_sub", "swings_sub"))
        priority_layer_html = render_priority_layer(
            md_content, kpis, title=headline_title, session_date=session_date, push_text=push_text,
            extra_text=f"{_banner_text} {_kpi_text}", history_path=leg_history_path,
        )

    # ---------------------------------------------------------------------------
    # Build the KPI grid using the new inline-style / grid_row helpers.
    # Each cell content is already a formatted display string (e.g. '₹24,512.30' or '—'),
    # so this never raises the ValueError that used to happen when a raw f-string
    # formatter received a non-numeric spot value.
    # ---------------------------------------------------------------------------
    kpi_grid = build_kpi_grid({
        "nifty_spot": nifty_spot,
        "nifty_change": nifty_change,
        "nifty_color": "#15803d" if "+" in nifty_change else "#b91c1c",
        "nifty_open_change": kpi_nifty_open_change,
        "nifty_open_color": kpi_nifty_open_color,
        "banknifty_spot": bn_spot,
        "bn_change": bn_change,
        "bn_color": "#15803d" if "+" in bn_change else "#b91c1c",
        "bn_open_change": kpi_bn_open_change,
        "bn_open_color": kpi_bn_open_color,
        "options_net": options_net,
        "options_sub": options_sub,
        "options_detail": kpi_options_detail,
        "swings_net": swings_net,
        "swings_sub": swings_sub,
        "swings_detail": kpi_swings_detail,
    })

    # Fill template using modularized components
    final_html = (
        render_email_head(page_title=headline_title)
        + render_email_canvas_open()
        + render_header_block(headline_title, session_date, "Real-Time Finality")
        + "\n"
        + render_kpi_table_section(kpi_grid)
        + "\n"
        + render_flash_alert_section(push_box_html)
        + "\n"
        + render_priority_layer_section(priority_layer_html)
        + "\n"
        + render_intelligence_banner_section(intelligence_banner_html)
        + "\n"
        + render_body_sections(full_body)
        + "\n"
        + render_glossary()
        + "\n"
        + render_footer()
        + render_email_canvas_close()
    )
    return final_html


def convert_file(md_path: str, output_html_path: str = None) -> str:
    """Converts a local markdown file to a neutral HTML file."""
    if not output_html_path:
        output_html_path = os.path.splitext(md_path)[0] + ".html"

    with open(md_path, "r", encoding="utf-8") as f:
        md_text = f.read()

    html_out = convert_report_markdown_to_html(
        md_text, filename_hint=os.path.basename(md_path),
        leg_history_path=os.getenv("SUTRANA_LEG_HISTORY_PATH") or None,
    )
    with open(output_html_path, "w", encoding="utf-8") as f:
        f.write(html_out)

    print(f"[HTML RENDERED] Successfully converted {md_path} -> {output_html_path}")
    return output_html_path
    

# ---------------------------------------------------------------------------
# Missing functions copied from report_html_renderer.py
# ---------------------------------------------------------------------------
def _split_md_row(line: str) -> List[str]:
    """Split a markdown pipe-table row on '|' that is outside `code spans`.

    Engine cells such as `🟢 TRAIL_STOP (43.7% Met | Stop ₹13,264)` contain a literal pipe inside backticks;
    a naive split("|") produced one cell too many and shifted every column after it.
    """
    cells: List[str] = []
    buf: List[str] = []
    in_code = False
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


def parse_markdown_table_to_html(md_table_text: str) -> str:
    """Parses a markdown table string into clean, neutral, email-safe HTML using CSS classes (no per-cell inline styles)."""
    lines = [line.strip() for line in md_table_text.strip().split("\n") if line.strip()]
    if len(lines) < 2:
        return ""

    headers = [c.strip() for c in _split_md_row(lines[0])]
    rows = []
    for line in lines[2:]:
        cells = [c.strip() for c in _split_md_row(line)]
        rows.append(cells)

    html = '<div class="tbl-wrap">\n'
    # SA-37: accessibility - ARIA table role for screen readers
    html += '<table role="table" width="100%" cellpadding="0" cellspacing="0" border="0" class="tbl">\n<thead>\n<tr>\n'
    
    for h in headers:
        clean_h = re.sub(r'\*\*(.*?)\*\*', r'\1', h)
        html += f'  <th>{clean_h}</th>\n'
    html += '</tr>\n</thead>\n<tbody>\n'

    for row_idx, row in enumerate(rows):
        is_bold_row = any("**TOTAL" in c.upper() or "**COMBINED" in c.upper() or "**PORTFOLIO" in c.upper() for c in row)
        tr_class = ""
        if is_bold_row:
            tr_class = ' class="bold-row"'
        elif row_idx % 2 == 1:
            tr_class = ' class="bg-alt"'
        html += f'<tr{tr_class}>\n'
        
        for cell in row:
            c_text = cell
            
            # Format status badges using CSS classes
            if "`" in c_text:
                status_m = re.search(r'`(.*?)`', c_text)
                if status_m:
                    code = status_m.group(1)
                    pill_class = "hold"
                    if "INTACT" in code or "MET" in code:
                        pill_class = "intact"
                    elif "CLOSED" in code or "SQUARED" in code:
                        pill_class = "closed"
                    elif "ACCUM" in code:
                        pill_class = "accum"
                    elif "DANGER" in code or "BREACH" in code:
                        pill_class = "danger"
                    elif code in ("AGGRESSIVE", "CONSERVATIVE", "SAFE"):
                        pill_class = "aggressive" if code == "AGGRESSIVE" else ("conservative" if code == "CONSERVATIVE" else "safe")
                    badge_html = f'<span class="pill {pill_class}">{code}</span>'
                    c_text = re.sub(r'`.*?`', badge_html, c_text)

            # Render action-risk column (plain text) as a pill
            if c_text.strip() in ("AGGRESSIVE", "CONSERVATIVE", "SAFE"):
                code = c_text.strip()
                pill_class = "aggressive" if code == "AGGRESSIVE" else ("conservative" if code == "CONSERVATIVE" else "safe")
                c_text = f'<span class="pill {pill_class}">{code}</span>'
            
            # Format positive / negative values using CSS classes
            c_clean_num = c_text.replace("₹", "").replace(",", "").replace("%", "").replace("*", "").strip()
            cell_class = ""
            if not is_bold_row:
                if (c_clean_num.startswith("+") or ("pts" in c_text and "+" in c_text)):
                    cell_class = "num pos"
                elif c_clean_num.startswith("-"):
                    cell_class = "num neg"
                
            c_text = re.sub(r'\*\*(.*?)\*\*', r'<strong>\1</strong>', c_text)
            if cell_class:
                html += f'  <td class="{cell_class}">{c_text}</td>\n'
            else:
                html += f'  <td>{c_text}</td>\n'
        html += '</tr>\n'

    html += '</tbody>\n</table></div>\n'
    return html

def render_intelligence_banner(kpis: Optional[Dict[str, Any]]) -> str:
    """Renders the executive Forecasting, Closed-Loop Learning & Directives banner."""
    if not kpis:
        return ""
    
    fcst = kpis.get("forecast_data") or {}
    fcst_eval = kpis.get("forecast_evaluation") or {}
    rolling = kpis.get("rolling_forecast_metrics") or {}
    thresh = kpis.get("adaptive_thresholds") or {}
    deriv = kpis.get("derivatives_snapshot") or {}
    decisions = kpis.get("stock_decisions") or []

    if not (fcst or fcst_eval or rolling or thresh or deriv or decisions):
        return ""

    # Forecast values
    raw_bias = fcst.get("directional_bias", "NEUTRAL")
    fcst_bias = raw_bias.replace("_EQUILIBRIUM", "")
    fcst_gap = fcst.get("predicted_gap_pts", 0.0)
    ci_low = fcst.get("predicted_band_low") or fcst.get("ci_lower") or 0.0
    ci_high = fcst.get("predicted_band_high") or fcst.get("ci_upper") or 0.0
    conf = fcst.get("confidence_score", 0.0)
    fcst_color = "#15803d" if fcst_gap > 0 else ("#b91c1c" if fcst_gap < 0 else "#2563eb")

    # Learning values (avoid misleading 100.0% fallback when CSS/Hit Rate is available or pending)
    hit_rate = rolling.get("css_7d")
    if hit_rate is None:
        hit_rate = rolling.get("hit_rate_7d")
    if hit_rate is None:
        hit_rate = rolling.get("composite_success_pct")
    hit_rate_str = f"{float(hit_rate):.1f}%" if hit_rate is not None else "n/a (n=0)"
    bias_offset = rolling.get("current_bias_offset") if rolling.get("current_bias_offset") is not None else rolling.get("rolling_bias_offset", 0.0)
    streak = rolling.get("streak_count", 0)
    pring_k = ((kpis.get("inter_interval_feedback") or {}).get("pring_special_k") or {})
    pring_badge = ""
    if isinstance(pring_k, dict) and pring_k.get("regime"):
        pk_reg = str(pring_k["regime"]).replace("_", " ")
        pk_val = float(pring_k.get("special_k", 0.0))
        pk_col = "#15803d" if "BULL" in pk_reg else ("#b91c1c" if "BEAR" in pk_reg else "#2563eb")
        pring_badge = f' &bull; <span style="font-weight:700; color:{pk_col};">Pring K: {pk_val:+.2f} ({pk_reg})</span>'

    sh_info = ((kpis.get("inter_interval_feedback") or {}).get("self_healing") or {})
    sh_badge = ""
    if isinstance(sh_info, dict) and (sh_info.get("escalated_legs") or float(sh_info.get("width_scale", 1.15) or 1.15) > 1.15):
        sh_w = float(sh_info.get("width_scale", 1.15) or 1.15)
        sh_esc = sh_info.get("escalated_legs") or []
        sh_col = "#b91c1c" if sh_esc else "#b45309"
        esc_txt = f" [{', '.join(sh_esc)}]" if sh_esc else ""
        sh_badge = f' &bull; <span style="font-weight:700; color:{sh_col};">Self-Heal: {sh_w:.2f}x{esc_txt}</span>'

    # Actions values
    entry_cnt = sum(1 for d in decisions if (d.get("action_directive") or d.get("action")) == "ENTRY")
    accum_cnt = sum(1 for d in decisions if (d.get("action_directive") or d.get("action")) == "PARTIALLY_ACCUMULATE")
    hold_cnt = sum(1 for d in decisions if (d.get("action_directive") or d.get("action")) == "HOLD")
    exit_cnt = sum(1 for d in decisions if (d.get("action_directive") or d.get("action")) in ("EXIT", "PARTIALLY_EXIT", "FULL_SETTLE"))
    exited_today_cnt = len(kpis.get("realized_swings") or [])

    # Risk bucket counts (uses trade_classifier.classify_risk on each decision)
    aggressive_cnt = sum(1 for d in decisions if classify_risk(d).name == "AGGRESSIVE")
    conservative_cnt = sum(1 for d in decisions if classify_risk(d).name == "CONSERVATIVE")
    safe_cnt = sum(1 for d in decisions if classify_risk(d).name == "SAFE")

    # Derivatives
    basis = deriv.get("nifty_basis", 0.0)
    coc = deriv.get("nifty_coc") or deriv.get("nifty_cost_of_carry") or 0.0
    pcr = deriv.get("pcr_oi", 1.0)
    gex_val = deriv.get("net_gex", 0.0)
    gex_regime = deriv.get("net_gex_regime") or ("POSITIVE" if gex_val > 0 else ("NEGATIVE" if gex_val < 0 else "NEUTRAL"))

    # Adaptive Thresholds
    ent_pts = thresh.get("entry_threshold") or thresh.get("entry_pts") or 61.8
    acc_pts = thresh.get("accumulate_threshold") or thresh.get("accumulate_pts") or 38.2
    ext_pts = thresh.get("trim_threshold") or thresh.get("exit_pts") or -38.2
    v_mult = thresh.get("vol_multiplier") or thresh.get("volatility_multiplier") or 1.0

    # 3-Phase Dynamic Intelligence Desk Detection
    timestamp_str = str(kpis.get("timestamp", ""))
    interval_num = kpis.get("interval_num", -1)
    tech = kpis.get("technical_indicators") or {}
    n_spot = kpis.get("nifty_spot", 0.0)
    pre_market_audit = kpis.get("pre_market_audit") or {}

    is_morning_recon = any(m in timestamp_str for m in ("09:02", "09:10", "09:15", "09:20")) or interval_num in (0, 1)
    is_after_hours = any(m in timestamp_str for m in ("03:30", "04:30", "08:45", "15:30", "16:30", "20:45")) or interval_num in (24, 25)
    if not is_morning_recon and not is_after_hours and interval_num == 0:
        if "PM" in timestamp_str:
            try:
                hour = int(timestamp_str.split(":")[0])
                if hour >= 3 and hour != 12: is_after_hours = True
            except (ValueError, IndexError) as _e:
                _logger.debug("PM timestamp parse skipped: %s", _e)
        elif "AM" in timestamp_str:
            try:
                hour = int(timestamp_str.split(":")[0])
                if hour < 9: is_after_hours = True
            except (ValueError, IndexError) as _e:
                _logger.debug("AM timestamp parse skipped: %s", _e)

    if "09:10" in timestamp_str or pre_market_audit:
        col1_header = "PRE-OPEN EQUILIBRIUM (LOCKED)"
        v_pct = pre_market_audit.get("velocity_pct", 0.0)
        col1_val = f"LOCKED: ₹{n_spot:,.2f} ({v_pct:+.2f}%)" if isinstance(n_spot, (int, float)) and n_spot > 0 else f"LOCKED ({v_pct:+.2f}%)"
        spread = pre_market_audit.get("anticipation_spread", 0.0)
        badge = pre_market_audit.get("summary_badge", "DIRECTIVES STABLE")
        col1_sub = f"{badge} &bull; Spread: {spread:+.1f} pts"
        col1_color = "#15803d" if v_pct >= 0 else "#b91c1c"
    elif is_morning_recon:
        col1_header = "PRE-OPEN RECONCILIATION"
        if fcst_eval:
            hit = fcst_eval.get("directional_hit", 1)
            css = fcst_eval.get("composite_success_score", 100.0)
            err = fcst_eval.get("absolute_error_pts", 0.0)
            hit_badge = "HIT" if hit else "MISS"
            col1_val = f"{hit_badge} (CSS {css:.0f}%)"
            col1_sub = f"Error: {err:+.1f} pts &bull; Realized Gap"
            col1_color = "#15803d" if hit else "#b91c1c"
        else:
            col1_val = "EQUILIBRIUM ACTIVE"
            col1_sub = "Pre-Open Order Discovery"
            col1_color = "#2563eb"
    elif is_after_hours:
        col1_header = "OVERNIGHT GAP FCST (NEXT OPEN)"
        if not fcst:
            col1_val = "PENDING (08:45 PM)"
            col1_sub = "Awaiting 08:45 PM Overnight Gap Run"
            col1_color = "#64748b"
        else:
            col1_val = f"{fcst_bias} ({fcst_gap:+.1f} pts)"
            gann_tag = ""
            if fcst.get("gann_support") and fcst.get("gann_resistance"):
                gann_tag = f" &bull; Gann S/R: ₹{float(fcst['gann_support']):,.0f}/₹{float(fcst['gann_resistance']):,.0f}"
            gift_src = fcst.get("gift_source", "FUT_BASIS_FALLBACK")
            gift_pill = (
                '<span style="color:#15803d; font-weight:700;">GIFT: LIVE</span>'
                if gift_src == "LIVE_GIFT"
                else '<span style="color:#b45309; font-weight:700;">GIFT: BASIS FALLBACK</span>'
            )
            col1_sub = f"CI: {ci_low:,.0f} &ndash; {ci_high:,.0f} <span style=\"font-weight:700; color:#2563eb;\">({conf:.0f}% conf)</span>{gann_tag} &bull; {gift_pill}"
            col1_color = fcst_color
    else:
        # Intraday
        col1_header = "INTRADAY TREND &amp; CORRIDOR"
        n_tech = tech.get("nifty") or tech.get("nifty_50") or {}
        direction = (n_tech.get("regime") or n_tech.get("direction") or "NEUTRAL").replace("_", " ")
        vwap_dict = n_tech.get("vwap") if isinstance(n_tech.get("vwap"), dict) else {}
        vwap_raw = vwap_dict.get("diff_pct", n_tech.get("vwap_spread_pct", 0.0))
        vwap_txt = f"{float(vwap_raw):+.2f}%" if vwap_raw is not None else "n/a"
        rsi_raw = n_tech.get("rsi", 50.0)
        rsi_txt = f"{float(rsi_raw):.1f}" if rsi_raw is not None else "n/a"
        half_band = (n_spot * 0.006) if isinstance(n_spot, (int, float)) and n_spot > 0 else 150.0
        band_low = n_spot - half_band if isinstance(n_spot, (int, float)) and n_spot > 0 else 0
        band_high = n_spot + half_band if isinstance(n_spot, (int, float)) and n_spot > 0 else 0
        col1_val = f"{direction} ({vwap_txt})"
        col1_sub = f"Corridor: {band_low:,.0f} &ndash; {band_high:,.0f} &bull; RSI {rsi_txt}"
        col1_color = "#15803d" if "BULL" in direction else ("#b91c1c" if "BEAR" in direction else "#2563eb")

    # Cycle / Gann / OLS footer strip (ENH-02 to ENH-09)
    cycle_parts = []
    if fcst.get("hurst_exponent") is not None:
        h_val = float(fcst["hurst_exponent"])
        h_reg = str(fcst.get("hurst_regime", "RANDOM_WALK"))
        bw_f = float(fcst.get("band_width_factor", 1.0))
        cycle_parts.append(f"Hurst H: <strong>{h_val:.3f}</strong> ({h_reg}, {bw_f:.2f}x)")
    if fcst.get("fld_opening_bias"):
        cycle_parts.append(f"FLD: <strong>{fcst['fld_opening_bias']}</strong>")
    if fcst.get("gann_strike_guidance"):
        cycle_parts.append(f"Gann Wings: <strong>{fcst['gann_strike_guidance']}</strong>")
    ols_cal = fcst.get("ols_calibration")
    if isinstance(ols_cal, dict) and ols_cal.get("ols_active"):
        cycle_parts.append(f"OLS: <strong style=\"color:#15803d;\">SHADOW ({ols_cal.get('n_pairs', 0)} pairs, R&sup2;={ols_cal.get('r_squared', 0.0):.2f}, not applied)</strong>")
    elif fcst:
        cycle_parts.append("OLS: <strong>STANDBY (needs 30 clean)</strong>")
    cycle_footer_html = (
        f'<div style="margin-top:4px; color:#334155;">{" &bull; ".join(cycle_parts)}</div>'
        if cycle_parts else ""
    )

    banner_html = f"""
  <div style="background-color:#ffffff; border:1px solid #bfdbfe; border-top:3px solid #2563eb; border-radius:8px; margin-bottom:20px; overflow:hidden; box-shadow:0 1px 3px rgba(0,0,0,0.04);">
    <table width="100%" cellpadding="0" cellspacing="0" border="0" style="background-color:#eff6ff; border-bottom:1px solid #dbeafe; padding:10px 16px;">
      <tr>
        <td style="font-size:13px; font-weight:800; color:#1e40af; letter-spacing:-0.2px;">
          ⚡ FORECASTING &amp; CLOSED-LOOP LEARNING INTELLIGENCE DESK
        </td>
        <td align="right">
          <span style="font-family:'JetBrains Mono', Consolas, monospace; font-size:10px; padding:2px 8px; border-radius:4px; background:#dbeafe; color:#1e40af; font-weight:700;">
            ADAPTIVE FEEDBACK ACTIVE
          </span>
        </td>
      </tr>
    </table>
    
    <table width="100%" cellpadding="0" cellspacing="0" border="0" style="padding:14px 16px; font-family:-apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif;">
      <tr>
        <!-- Column 1: Phase-Aware Forecast / Reconciliation / Intraday Corridor -->
        <td width="25%" style="vertical-align:top; padding-right:12px; border-right:1px solid #f1f5f9;">
          <div style="font-size:10px; font-weight:700; color:#64748b; text-transform:uppercase; letter-spacing:0.5px;">{col1_header}</div>
          <div style="font-size:15px; font-weight:800; color:{col1_color}; margin-top:3px; font-family:'JetBrains Mono', Consolas, monospace;">
            {col1_val}
          </div>
          <div style="font-size:11px; color:#475569; margin-top:2px;">
            {col1_sub}
          </div>
        </td>

        <!-- Column 2: Continuous Learning & Calibration -->
        <td width="25%" style="vertical-align:top; padding:0 12px; border-right:1px solid #f1f5f9;">
          <div style="font-size:10px; font-weight:700; color:#64748b; text-transform:uppercase; letter-spacing:0.5px;">LEARNING ACCURACY</div>
          <div style="font-size:15px; font-weight:800; color:#15803d; margin-top:3px; font-family:'JetBrains Mono', Consolas, monospace;">
            {hit_rate_str} Composite
          </div>
          <div style="font-size:11px; color:#475569; margin-top:2px;">
            Bias Adj: <strong style="color:#0f172a;">{bias_offset:+.2f} pts</strong> &bull; Streak: {streak}{pring_badge}{sh_badge}
          </div>
        </td>

        <!-- Column 3: Multi-Factor Stock Directives -->
        <td width="25%" style="vertical-align:top; padding:0 12px; border-right:1px solid #f1f5f9;">
          <div style="font-size:10px; font-weight:700; color:#64748b; text-transform:uppercase; letter-spacing:0.5px;">STOCK DIRECTIVES</div>
          <div style="font-size:14px; font-weight:800; color:#0f172a; margin-top:3px; font-family:'JetBrains Mono', Consolas, monospace;">
            <span style="color:#15803d;">{entry_cnt} Entry</span> &bull; <span style="color:#2563eb;">{accum_cnt} Accum</span>
          </div>
          <div style="font-size:11px; color:#475569; margin-top:2px;">
            {hold_cnt} Hold &bull; {exit_cnt} Trim/Exit{f' &bull; <strong style="color:#b45309;">{exited_today_cnt} Exited Today</strong>' if exited_today_cnt > 0 else ''}
          </div>
          <div style="font-size:11px; color:#475569; margin-top:2px;">
            <span style="color:#b91c1c;">{aggressive_cnt} Agg</span> &bull; <span style="color:#166534;">{conservative_cnt} Cons</span> &bull; <span style="color:#1d4ed8;">{safe_cnt} Safe</span>
          </div>
        </td>

        <!-- Column 4: Derivatives Surface & Carry -->
        <td width="25%" style="vertical-align:top; padding-left:12px;">
          <div style="font-size:10px; font-weight:700; color:#64748b; text-transform:uppercase; letter-spacing:0.5px;">DERIVATIVES CARRY &amp; GEX</div>
          <div style="font-size:14px; font-weight:800; color:#0f172a; margin-top:3px; font-family:'JetBrains Mono', Consolas, monospace;">
            Basis: {basis:+.1f} pts ({coc:+.2f}%)
          </div>
          <div style="font-size:11px; color:#475569; margin-top:2px;">
            PCR: <strong style="color:#0f172a;">{pcr:.2f}</strong> &bull; GEX: <span style="color:#15803d; font-weight:700;">{gex_regime}</span>
          </div>
        </td>
      </tr>
    </table>
    
    <div style="background-color:#f8fafc; border-top:1px solid #f1f5f9; padding:6px 16px; font-size:11px; color:#64748b; font-family:'JetBrains Mono', Consolas, monospace;">
      Fibonacci Dynamic Thresholds: Entry &ge; {ent_pts:+.1f} | Accum &ge; {acc_pts:+.1f} | Exit &le; {ext_pts:+.1f} &bull; Vol Elasticity: {v_mult:.3f}x
      {cycle_footer_html}
    </div>
  </div>
"""
    return banner_html

def _section_stable_id(sec_title: str) -> Tuple[str, bool]:
    """ENH-16 WP-E: Maps report H3 headings to stable bookmarkable IDs and default-open state."""
    u = sec_title.upper()
    if "ACTION SUMMARY" in u:
        return "sec-actions-now", True
    if "DATA HEALTH" in u:
        return "sec-data-health", True
    if "FLASH ALERT" in u:
        return "sec-flash-alert", True
    if "OPTIONS ENGINE" in u:
        return "sec-options-book", False
    if "INDEX PILLARS" in u or "SWING" in u:
        return "sec-index-pillars", False
    if "QUANTITATIVE BENCHMARKS" in u or "DERIVATIVES" in u:
        return "sec-quant-appendix", False
    slug = re.sub(r"[^a-z0-9]+", "-", sec_title.lower()).strip("-")[:40] or "section"
    return f"sec-{slug}", False


def _render_wp_e_charts_html(kpis: Dict[str, Any]) -> str:
    """ENH-16 WP-E Tier 3: Renders CSP-safe inline SVG charts (strangle payoff, expected-move cone, term structure, P&L bars)."""
    if not isinstance(kpis, dict):
        return ""
    nifty_spot = _to_float(kpis.get("nifty_spot"))
    opt_net = _to_float(kpis.get("options_net"))
    sw_net = _to_float(kpis.get("swings_net"))
    hw_net = _to_float(kpis.get("heavyweights_net"))

    max_abs = max(1.0, abs(opt_net), abs(sw_net), abs(hw_net))
    bars = [("Options", opt_net), ("Swings", sw_net), ("Heavyweights", hw_net)]
    bar_svg_items = []
    for idx, (lbl, val) in enumerate(bars):
        y = 22 + idx * 32
        w = max(4, int((abs(val) / max_abs) * 140))
        color = "#16a34a" if val >= 0 else "#dc2626"
        bar_svg_items.append(
            f'<text x="4" y="{y + 13}" font-size="11" fill="#334155">{html.escape(lbl)}</text>'
            f'<rect x="92" y="{y}" width="{w}" height="18" rx="3" fill="{color}" />'
            f'<text x="{98 + w}" y="{y + 13}" font-size="11" fill="#0f172a">₹{val:+,.0f}</text>'
        )
    pnl_svg = f'<svg viewBox="0 0 340 120" width="100%" height="120" role="img" aria-label="P&amp;L Attribution">{"".join(bar_svg_items)}</svg>'

    n_legs = [
        l for l in (kpis.get("options_legs") or [])
        if "BANK" not in str(l.get("underlying", "")).upper() and str(l.get("status", "ACTIVE")).upper() != "ARCHIVED"
    ]
    if nifty_spot > 0 and n_legs:
        xs = [nifty_spot * (0.95 + 0.01 * i) for i in range(11)]
        ys = []
        for x in xs:
            pnl = 0.0
            for l in n_legs:
                k = float(l.get("strike_price") or 0.0)
                ep = float(l.get("entry_prem") or 0.0)
                qty = int(l.get("lot_qty") or 65)
                ot = str(l.get("option_type") or "").upper()
                intrinsic = max(0.0, x - k) if ot == "CE" else max(0.0, k - x)
                pnl += (ep - intrinsic) * qty
            ys.append(pnl)
        y_min, y_max = min(ys + [0.0]), max(ys + [1.0])
        span = max(1.0, y_max - y_min)
        pts = " ".join(
            f"{20 + int(i * 28)},{100 - int(((y - y_min) / span) * 80)}"
            for i, y in enumerate(ys)
        )
        zero_y = 100 - int(((0.0 - y_min) / span) * 80)
        payoff_svg = (
            f'<svg viewBox="0 0 320 120" width="100%" height="120" role="img" aria-label="Strangle Payoff">'
            f'<line x1="15" y1="{zero_y}" x2="305" y2="{zero_y}" stroke="#94a3b8" stroke-dasharray="3,3" />'
            f'<polyline fill="none" stroke="#2563eb" stroke-width="2.5" points="{pts}" />'
            f'<text x="15" y="14" font-size="11" fill="#334155">Nifty Payoff @ Spot ₹{nifty_spot:,.0f}</text>'
            f'</svg>'
        )
    else:
        payoff_svg = '<svg viewBox="0 0 320 120" width="100%" height="120" role="img" aria-label="Strangle Payoff"><text x="15" y="60" font-size="11" fill="#64748b">No active NIFTY strangle legs</text></svg>'

    em_pts = _to_float((kpis.get("volatility_context") or {}).get("expected_move_pts"),
                       default=(nifty_spot * 0.018 if nifty_spot > 0 else 400.0))
    cone_svg = (
        '<svg viewBox="0 0 320 120" width="100%" height="120" role="img" aria-label="Expected Move Cone">'
        '<polygon points="30,60 290,20 290,100" fill="#dbeafe" stroke="#2563eb" stroke-width="1.5" />'
        '<line x1="30" y1="60" x2="290" y2="60" stroke="#64748b" stroke-dasharray="3,3" />'
        f'<text x="15" y="14" font-size="11" fill="#334155">7D Expected Move Cone (±{em_pts:,.0f} pts)</text>'
        '</svg>'
    )

    h_iv = (kpis.get("volatility_context") or {}).get("horizon_atm_iv") or {}
    iv_pts = [(k, _to_float(v)) for k, v in [("W0", h_iv.get("W0")), ("W1", h_iv.get("W1")), ("M1", h_iv.get("M1")), ("M2", h_iv.get("M2"))] if v is not None]
    if len(iv_pts) >= 2:
        lo_iv, hi_iv = min(v for _, v in iv_pts), max(v for _, v in iv_pts)
        iv_span = max(0.5, hi_iv - lo_iv)
        c_pts = " ".join(f"{40 + i * 75},{95 - int(((v - lo_iv) / iv_span) * 65)}" for i, (_, v) in enumerate(iv_pts))
        term_svg = (
            '<svg viewBox="0 0 320 120" width="100%" height="120" role="img" aria-label="Term Structure Curve">'
            f'<polyline fill="none" stroke="#0f766e" stroke-width="2.5" points="{c_pts}" />'
            '<text x="15" y="14" font-size="11" fill="#334155">IV Term Structure (W0 → M2)</text>'
            '</svg>'
        )
    else:
        term_svg = '<svg viewBox="0 0 320 120" width="100%" height="120" role="img" aria-label="Term Structure Curve"><text x="15" y="60" font-size="11" fill="#64748b">Term IV curve collecting snapshots</text></svg>'

    return (
        '<details id="sec-charts" style="background-color:#ffffff; border:1px solid #e2e8f0; border-radius:8px; margin-bottom:20px; overflow:hidden; box-shadow:0 1px 3px rgba(0,0,0,0.04);">'
        '<summary style="cursor:pointer; background-color:#f8fafc; padding:11px 16px; font-size:13px; font-weight:700; color:#0f172a; list-style:none;">'
        '&#128200; TIER 3 CHARTS: PAYOFF, EXPECTED MOVE, TERM STRUCTURE &amp; P&amp;L ATTRIBUTION'
        '</summary>'
        '<div style="padding:16px; display:grid; grid-template-columns:repeat(auto-fit, minmax(280px, 1fr)); gap:16px; border-top:1px solid #e2e8f0;">'
        f'<div>{payoff_svg}</div><div>{cone_svg}</div><div>{term_svg}</div><div>{pnl_svg}</div>'
        '</div></details>'
    )


