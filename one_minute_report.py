"""
================================================================================
ONE-MINUTE VIEW (ENH-16 §7.1): SHADOW RENDERER WRAPPER
================================================================================
Wraps the standalone report-samples engine (`docs/report-samples/render_report.py`)
so the runner can generate the action-first one-minute HTML *beside* the proven
production report (`report_html_renderer_v2.convert_report_markdown_to_html`).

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
- Stateless rebuild per call: parse today's interval HTMLs in time order,
  track() each, render only the latest (mirrors the sample CLI exactly).
- BeautifulSoup is required by the sample engine; its absence is treated as
  "skip with reason", never an error.
================================================================================
"""

import glob
import importlib.util
import logging
import os
import re

_logger = logging.getLogger("sutrana.one_minute")

MAX_ATTACH_BYTES = 20 * 1024 * 1024  # mirrors send_milestone_report's cap
INTERVAL_RE = re.compile(r"^interval_(\d{4})(?:_.*)?\.html$")

_RENDER_MOD = None
_RENDER_LOAD_ERROR = None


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


def _render_module_path() -> str:
    here = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(here, "docs", "report-samples", "render_report.py")



def _load_render_module():
    """Load (once) the sample engine. Returns module or None; never raises."""
    global _RENDER_MOD, _RENDER_LOAD_ERROR
    if _RENDER_MOD is not None:
        return _RENDER_MOD
    if _RENDER_LOAD_ERROR is not None:
        return None
    path = _render_module_path()
    try:
        spec = importlib.util.spec_from_file_location("sutrana_one_minute_engine", path)
        if spec is None or spec.loader is None:
            raise ImportError(f"cannot build spec for {path}")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _RENDER_MOD = mod
        return mod
    except Exception as exc:  # ImportError (no bs4), OSError, syntax, ...
        _RENDER_LOAD_ERROR = f"{type(exc).__name__}: {exc}"
        _logger.warning("one-minute engine unavailable: %s", _RENDER_LOAD_ERROR)
        return None


def _reset_engine_state(mod) -> None:
    """Clear the engine's module-global LEG ledger for a stateless rebuild."""
    try:
        mod.LEG.clear()
    except Exception:
        try:
            mod.LEG = {}
        except Exception as exc:
            _logger.debug("one-minute LEG reset skipped: %s", exc)


def collect_interval_htmls(daily_dir: str) -> list:
    """Today's production interval HTMLs in time order (excludes one-minute files)."""
    if not daily_dir or not os.path.isdir(daily_dir):
        return []
    paths = []
    for p in sorted(glob.glob(os.path.join(daily_dir, "interval_*.html"))):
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


def render_latest_one_minute(daily_dir: str, sidecar: bool = True) -> dict:
    """
    Rebuild today's one-minute view from production interval HTMLs.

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
    mod = _load_render_module()
    if mod is None:
        return _latest_result(False, f"engine unavailable ({_RENDER_LOAD_ERROR})")

    inputs = collect_interval_htmls(daily_dir)
    if not inputs:
        return _latest_result(False, "no interval HTML inputs found")

    latest = inputs[-1]
    stamp = os.path.basename(latest)[len("interval_"):][:4]
    out_template = os.path.join(daily_dir, "interval_@_one_minute.html")

    _reset_engine_state(mod)
    parsed = []
    parse_errors = []
    for path in inputs:
        try:
            parsed.append(mod.parse(path))
        except Exception as exc:
            parse_errors.append(f"{os.path.basename(path)}: {type(exc).__name__}: {exc}")
    if not parsed:
        return _latest_result(False, "all inputs failed to parse", inputs=len(inputs))
    for d in parsed:
        mod.track(d)

    cur = parsed[-1]
    prev = parsed[-2] if len(parsed) > 1 else None
    try:
        kind, n_actions, n_flags, coverage_str, tables_str, missing = mod.render(
            cur, prev, out_template
        )
    except Exception as exc:
        return _latest_result(
            False, f"render failed: {type(exc).__name__}: {exc}",
            inputs=len(inputs),
        )

    # Engine @ expands to "<HHMM>_<kind>" (from the report clock time); our
    # canonical name is derived from the input filename stamp (identical in
    # practice). If the written file differs, rename into place.
    html_path = os.path.join(daily_dir, f"interval_{stamp}_{str(kind).lower()}_one_minute.html")
    if not os.path.exists(html_path):
        candidates = sorted(
            glob.glob(os.path.join(daily_dir, f"{stamp}_*_one_minute.html")),
            key=os.path.getmtime,
        )
        if candidates:
            try:
                os.replace(candidates[-1], html_path)
            except OSError:
                html_path = candidates[-1]

    exists = os.path.exists(html_path)
    size = os.path.getsize(html_path) if exists else 0
    attachable = bool(exists and size <= MAX_ATTACH_BYTES)

    result = _latest_result(
        ok=exists,
        reason="" if exists else "engine produced no output file",
        kind=kind,
        actions=n_actions,
        flags=n_flags,
        coverage=_parse_coverage(coverage_str),
        coverage_raw=str(coverage_str),
        tables=str(tables_str),
        missing=list(missing or []),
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
