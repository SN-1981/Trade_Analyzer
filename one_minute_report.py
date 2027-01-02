"""
================================================================================
ONE-MINUTE VIEW (ENH-16 §7.1): NATIVE VIEWMODEL RENDERER WRAPPER (SA-33)
================================================================================
SA-33: retired the prototype (`docs/report-samples/render_report.py` HTML scraping
engine). This wrapper now renders the action-first one-minute view natively from the
interval markdown via `report_priority_layer.render_priority_layer()` (ViewModel first,
markdown parse fallback), beside the proven production report
(`report_html_renderer_v2.convert_report_markdown_to_html`).

Design rules (zero-risk):
- NEVER raises. Every public function fails soft and returns a result dict /
  None so dispatch can never be blocked by this module.
- Flag-gated by environment (all default OFF):
    ENABLE_ONE_MINUTE_VIEW     master switch for shadow generation
    ENABLE_ONE_MINUTE_ATTACH   also attach the file to milestone emails
    ENABLE_ONE_MINUTE_PRIMARY  one-minute HTML becomes the email HTML body
                               (implies attach; production MD/HTML remain
                               attached and on disk; plain-text part keeps
                               the full markdown report)
  Rollback at any phase = set the flag(s) off.
- Stateless rebuild per call: read today's interval markdowns in time order,
  render the latest (prev interval JSON supplies prev_kpis deltas).
- Pure standard library; no BeautifulSoup dependency (the prototype required bs4).
================================================================================
"""

import glob
import logging
import os
import re

_logger = logging.getLogger("sutrana.one_minute")

MAX_ATTACH_BYTES = 20 * 1024 * 1024  # mirrors send_milestone_report's cap
INTERVAL_RE = re.compile(r"^interval_(\d{4})(?:_.*)?\.md$")


def _env_flag(name: str, default: bool = False) -> bool:
    val = os.getenv(name)
    if val is None:
        return default
    return val.strip().lower() in ("1", "true", "yes", "on")


def one_minute_enabled() -> bool:
    """Master switch for shadow generation."""
    return _env_flag("ENABLE_ONE_MINUTE_VIEW")


def one_minute_attach_enabled() -> bool:
    """Attach the one-minute HTML to milestone emails (implies generation)."""
    return _env_flag("ENABLE_ONE_MINUTE_ATTACH")


def one_minute_primary_enabled() -> bool:
    """Present one-minute view as primary in email body (implies attach)."""
    return _env_flag("ENABLE_ONE_MINUTE_PRIMARY")


def one_minute_email_inline_enabled() -> bool:
    """PRIMARY body email-CSS inlining (Option B, 2026-12-10). Default ON
    (PRIMARY itself is opt-in); set ENABLE_ONE_MINUTE_EMAIL_INLINE=false to
    ship the raw one-minute document as the email body instead."""
    return _env_flag("ENABLE_ONE_MINUTE_EMAIL_INLINE", default=True)


def collect_interval_markdowns(daily_dir: str) -> list:
    """Today's production interval markdowns in time order."""
    if not daily_dir or not os.path.isdir(daily_dir):
        return []
    paths = []
    for p in sorted(glob.glob(os.path.join(daily_dir, "interval_*.md"))):
        name = os.path.basename(p)
        if "_one_minute" in name:
            continue
        if INTERVAL_RE.match(name):
            paths.append(p)
    paths.sort(key=lambda p: os.path.basename(p))
    return paths


def _latest_result(ok=False, reason="", **extra):
    result = {"ok": ok, "reason": reason, "kind": None, "actions": None,
              "flags": None, "coverage": None, "tables": None, "missing": [],
              "html_path": None, "sidecar_path": None, "attach": False,
              "inputs": 0}
    result.update(extra)
    return result


def _parse_coverage(coverage_str):
    m = re.search(r"([\d.]+)%", str(coverage_str or ""))
    return float(m.group(1)) if m else None


def _extract_report_meta(md_text: str):
    """Extract title, session date, push text from interval markdown."""
    title_match = re.search(r'^#\s*(.*?)$', md_text, re.MULTILINE)
    title = title_match.group(1).strip() if title_match else "Interval Report"

    date_match = re.search(r'\*\*Trading Session Date:\*\*\s*(.*?)(?:  |\n)', md_text)
    session_date = date_match.group(1).strip() if date_match else ""

    push_match = re.search(r'### (?:SECTION 1:.*|FLASH ALERT.*)\n+```(?:text)?\n(.*?)\n```', md_text, re.DOTALL)
    push_text = push_match.group(1).strip() if push_match else ""
    return title, session_date, push_text


def _determine_kind(time_str: str) -> str:
    """Opening before 09:25, Close from 15:30, else Live."""
    try:
        hh, mm = time_str.split(":")
        mn = int(hh) % 12 * 60 + int(mm[:2]) + (720 if "PM" in time_str else 0)
    except Exception:
        mn = 0
    if mn <= 9 * 60 + 25:
        return "Opening"
    if mn >= 15 * 60 + 30:
        return "Close"
    return "Live"


def _load_json_safe(path):
    """Load JSON or None; never raises."""
    try:
        import json
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _leg_history_path(daily_dir: str) -> str:
    """One history file across sessions: <reports>/leg_history.json for reports/YYYY/MM/DDMMYYYY."""
    env = os.getenv("SUTRANA_LEG_HISTORY_PATH")
    if env:
        return env
    d = os.path.abspath(daily_dir)
    month, year = os.path.dirname(d), os.path.dirname(os.path.dirname(d))
    dated = (re.fullmatch(r"\d{8}", os.path.basename(d)) and re.fullmatch(r"\d{2}", os.path.basename(month))
             and re.fullmatch(r"\d{4}", os.path.basename(year)))
    return os.path.join(os.path.dirname(year) if dated else d, "leg_history.json")


def _render_native_one_minute(md_path: str, prev_kpis=None) -> tuple:
    """Render one-minute fragment from interval markdown via ViewModel.

    Returns (fragment_html, kind, title, session_date, push_text, kpis, parse_error).
    parse_error is None on success.
    """
    try:
        import report_priority_layer as rpl
        import report_html_renderer_v2 as rhr
    except Exception as exc:
        return None, None, "", "", "", None, f"import failed: {type(exc).__name__}: {exc}"

    try:
        with open(md_path, "r", encoding="utf-8") as f:
            md_text = f.read()
    except OSError as exc:
        return None, None, "", "", "", None, f"read failed: {type(exc).__name__}: {exc}"

    title, session_date, push_text = _extract_report_meta(md_text)

    # Load interval JSON kpis if present
    base = os.path.splitext(md_path)[0]
    kpis = _load_json_safe(base + ".json")

    # Merge prev_kpis for deltas
    kpis_with_prev = dict(kpis) if kpis else {}
    if prev_kpis:
        kpis_with_prev["prev_kpis"] = prev_kpis

    try:
        fragment = rpl.render_priority_layer(
            md_text, kpis_with_prev,
            title=title, session_date=session_date, push_text=push_text,
            history_path=_leg_history_path(os.path.dirname(os.path.abspath(md_path))),
            brief=True,
        )
    except Exception as exc:
        return None, None, title, session_date, push_text, kpis_with_prev, f"render failed: {type(exc).__name__}: {exc}"

    if fragment is None or not fragment.strip():
        return None, None, title, session_date, push_text, kpis_with_prev, "empty fragment (unrecognisable report)"

    # kind from report clock in title or markdown time line
    kind = "Live"
    tm = re.search(r"(\d\d:\d\d [AP]M)", title)
    if tm:
        kind = _determine_kind(tm.group(1))
    else:
        tm2 = re.search(r"(\d\d:\d\d [AP]M)", md_text)
        if tm2:
            kind = _determine_kind(tm2.group(1))

    return fragment, kind, title, session_date, push_text, kpis_with_prev, None


def _with_learning_block(fragment: str, stamp: str) -> str:
    """Append the "what has the engine learned" card to the one-minute fragment.

    SUTRANA_LEARNING_BLOCK: ``eod`` (default) = only the 08:45 PM report (file stamp 2040 or later),
    ``always`` = every report, ``off`` = never. Never raises: on any problem the fragment is returned unchanged.
    """
    mode = os.getenv("SUTRANA_LEARNING_BLOCK", "eod").strip().lower()
    if mode == "off" or not fragment:
        return fragment
    if mode != "always" and str(stamp) < "2040":
        return fragment
    try:
        import learning_report
        from portfolio_manager import portfolio
        block = learning_report.render_html(learning_report.collect(portfolio))
        return fragment + block if block else fragment
    except Exception as exc:  # noqa: BLE001 - a diagnostic card must never break the report
        _logger.debug("learning block skipped: %s", exc)
        return fragment


def _with_commentary(fragment: str, md_path: str, kpis=None) -> str:
    """Append the collapsed desk commentary. SUTRANA_BRIEF_LLM (default on). Never raises."""
    if not _env_flag("SUTRANA_BRIEF_LLM", default=True):
        return fragment
    try:
        import report_brief
        with open(md_path, "r", encoding="utf-8") as fh:
            return fragment + report_brief.commentary(fh.read(), kpis)
    except Exception as exc:  # noqa: BLE001 - an extra card must never break the report
        _logger.debug("desk commentary skipped: %s", exc)
        return fragment


def _wrap_complete_document(fragment: str, title: str) -> str:
    """Wrap ViewModel fragment in a complete email-safe HTML document."""
    try:
        import report_html_renderer_v2 as rhr
        head = rhr.render_email_head(page_title=title)
        body_open = ('<body class="email-canvas">\n'
                     '  <table width="100%" cellpadding="0" cellspacing="0" border="0" class="email-canvas">'
                     '<tr><td align="center" class="email-container">'
                     '<table width="940" cellpadding="0" cellspacing="0" border="0" class="email-card">'
                     '<tr><td class="card-inner">')
        body_close = ('</td></tr></table></td></tr></table>\n</body>\n</html>\n')
        return head + body_open + fragment + body_close
    except Exception as exc:
        _logger.debug("one-minute document wrap skipped: %s", exc)
        return ('<!DOCTYPE html><html lang="en"><head><meta charset="UTF-8">'
                '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'">'
                '</head><body>' + fragment + '</body></html>\n')


def render_latest_one_minute(daily_dir: str, sidecar: bool = True) -> dict:
    """
    Rebuild today's one-minute view from production interval markdowns via the native ViewModel.

    Returns a result dict (never raises): ok, reason, kind, actions, flags,
    coverage, tables, missing, html_path, sidecar_path, attach (True when the
    file exists and is within the attachment size cap), inputs.
    """
    try:
        return _render_latest_one_minute_inner(daily_dir, sidecar=sidecar)
    except Exception as exc:  # absolute last-resort guard
        _logger.warning("one-minute generation failed soft: %s", exc)
        return _latest_result(False, f"exception: {type(exc).__name__}: {exc}")


def _render_latest_one_minute_inner(daily_dir: str, sidecar: bool = True) -> dict:
    inputs = collect_interval_markdowns(daily_dir)
    if not inputs:
        return _latest_result(False, "no interval markdown inputs found")

    latest = inputs[-1]
    stamp_match = re.match(r"^interval_(\d{4})", os.path.basename(latest))
    stamp = stamp_match.group(1) if stamp_match else "0000"

    # Load all markdowns; prev interval JSON supplies prev_kpis (second-to-last)
    prev_kpis = None
    if len(inputs) > 1:
        prev_base = os.path.splitext(inputs[-2])[0]
        prev_kpis = _load_json_safe(prev_base + ".json")

    # Parse all inputs first to collect parse errors (corrupt predecessors tolerated)
    parse_errors = []
    for path in inputs:
        _frag, _kind, _t, _sd, _pt, _kp, perr = _render_native_one_minute(path)
        if perr:
            parse_errors.append(f"{os.path.basename(path)}: {perr}")

    fragment, kind, title, session_date, push_text, kpis_with_prev, parse_error = \
        _render_native_one_minute(latest, prev_kpis=prev_kpis)

    if parse_error:
        parse_errors.append(f"{os.path.basename(latest)}: {parse_error}")
        return _latest_result(False, "latest input failed to render",
                             inputs=len(inputs), parse_errors=parse_errors)

    if not fragment or not fragment.strip():
        return _latest_result(False, "engine produced empty fragment", inputs=len(inputs))

    fragment = _with_learning_block(fragment, stamp)    # ENH-27 (end-of-day only by default)
    fragment = _with_commentary(fragment, latest, kpis_with_prev)  # P5 5.4, P8
    doc = _wrap_complete_document(fragment, title)

    html_path = os.path.join(daily_dir, f"interval_{stamp}_{str(kind).lower()}_one_minute.html")
    try:
        with open(html_path, "w", encoding="utf-8") as f:
            f.write(doc)
    except OSError as exc:
        return _latest_result(False, f"write failed: {type(exc).__name__}: {exc}", inputs=len(inputs))

    exists = os.path.exists(html_path)
    size = os.path.getsize(html_path) if exists else 0
    attachable = bool(exists and size <= MAX_ATTACH_BYTES)

    # Count actions/flags/tables in the fragment (best-effort)
    n_actions = fragment.count("What to do") if fragment else 0
    n_flags = fragment.count("Engine checks") if fragment else 0
    n_tables = fragment.count("<table") if fragment else 0

    result = _latest_result(
        ok=exists,
        reason="" if exists else "engine produced no output file",
        kind=kind,
        actions=n_actions,
        flags=n_flags,
        coverage=100.0,
        tables=n_tables,
        missing=[],
        html_path=html_path if exists else None,
        inputs=len(inputs),
        parse_errors=parse_errors,
        size_bytes=size,
        attach=attachable,
    )

    if sidecar:
        sidecar_path = os.path.join(daily_dir, f"interval_{stamp}_one_minute.json")
        result["sidecar_path"] = sidecar_path
        try:
            from state_io import atomic_write_json
            atomic_write_json(sidecar_path, result)
        except Exception as exc:
            _logger.debug("one-minute sidecar write skipped: %s", exc)
            result["sidecar_path"] = None

    return result


def generate_for_interval(daily_dir: str) -> dict:
    """
    Runner entry point. Respects ENABLE_ONE_MINUTE_VIEW / _ATTACH / _PRIMARY.
    Returns the render_latest_one_minute() result, or a disabled result dict.
    Never raises.
    """
    try:
        if not (one_minute_enabled() or one_minute_attach_enabled() or one_minute_primary_enabled()):
            return _latest_result(False, "disabled (ENABLE_ONE_MINUTE_VIEW off)")
        result = render_latest_one_minute(daily_dir)
        # Generation alone never attaches (Phase 1 shadow); attach is opt-in.
        if result.get("ok") and not one_minute_attach_enabled() and not one_minute_primary_enabled():
            result["attach"] = False
        return result
    except Exception as exc:
        _logger.warning("one-minute gate failed soft: %s", exc)
        return _latest_result(False, f"exception: {type(exc).__name__}: {exc}")


def find_latest_one_minute(reports_base: str = "reports"):
    """Newest *_one_minute.html under reports/ (for the dashboard route)."""
    try:
        if not reports_base or not os.path.isdir(reports_base):
            return None
        candidates = glob.glob(os.path.join(reports_base, "**", "*_one_minute.html"), recursive=True)
        if not candidates:
            return None
        return max(candidates, key=os.path.getmtime)
    except Exception:
        return None
