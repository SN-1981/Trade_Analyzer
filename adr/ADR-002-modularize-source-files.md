# ADR-002: Modularizing SuTrAna Source Files for Maintainability, Reuse, and Resource Efficiency

**Status:** Accepted  
**Date:** 2026-11-26

## SA-34 Modularization Final State (2026-12-20)

All 11 phase modules successfully extracted from `mobile_desktop_runner.py` into `mdr_phases/`:

| Module | Lines | Purpose |
|--------|-------|---------|
| `phase_ingest.py` | 114 | JIT MCP refresh, spot resolution, staleness label |
| `phase_mark_stocks.py` | 41 | Update stock spots, settle breached swings |
| `phase_mark_options.py` | 136 | Mark option legs, settle expiring contracts |
| `phase_distribute.py` | 140 | Native push, event alerts, milestone email |
| `phase_execute_and_render.py` | 181 | Execute defenses, OI snapshot, stocks, forecasts, render & dispatch |
| `phase_derivatives_and_feedback.py` | 244 | Derivatives engine, feedback loop, VIX regime |
| `phase_oi_and_snapshot.py` | 282 | OI snapshot, spread analysis |
| `phase_stocks_and_morning_reconcile.py` | 175 | Stock morning reconcile |
| `phase_forecasts_and_paper_horizons.py` | 285 | Forecasts, paper horizons, options legs |
| `phase_render_and_dispatch.py` | 631 | Render reports, dispatch native alerts |
| `phase_options_defense_and_rolls.py` | 180 | Options defense, decay rolls |

**Facade:** `mobile_desktop_runner.py` re-exports all 11 phases with `# noqa: F401` anchors for test compatibility. 26 baseline patch names late-bound through `_mdr.` prefix.

**Gate Results (verified on main):**
- pytest: 175 passed / 1 failed (`test_evaluate_health_ready_with_real_tmp` — pre-existing env failure, also fails at baseline)
- bandit: `mdr_phases` clean (errors carry verbatim from runner)
- ruff: error count parity vs baseline log on touched files

**Branch:** `sa34-modularization` merged into `main` on 2026-12-20 via PR/merge commit.  
**Author:** ARCHITECT Agent  
**Related To:** ADR-001

## 1. Context & Drivers

SuTrAna currently lives in a flat layout under C:\Users\sunil\OneDrive\trade-analysis\latest:
- forecast_engine.py (~700 lines): overnight-gap prediction, Bayesian bias, EWMA sigma, quantile bands, walk-forward OLS, Gann Square of 9.
- execute_0845pm_analysis.py (~260 lines): pipeline runner for 08:45 PM analysis.
- report_html_renderer.py (~666 lines): markdown -> neutral HTML, KPI cards, tables.
- trading_automation_engine.py (~1158 lines): report assembly, push alerts.
- cycle_regime_analyzer.py, interval_feedback_loop.py, mobile_desktop_runner.py, kite_mcp_server.py, webapp_dashboard.html, plus tests.

Why modularize now:
- Memory: large intermediate dicts (fcst, cycle_info) inflate RSS (>150 MB target).
- Startup: heavy imports delay cold start.
- Maintenance: touching multiple files risks regression.
- Android port (ADR-001) requires importable modules from Java/Kotlin.

Goals:
1. >=4 logical packages, each <=300 lines, single public interface.
2. Smallness + quick performance.
3. Reusability via __all__ exports.
4. Lower memory: return computed values, discard locals, pass context params.
5. Unchanged functionality; unit tests pass.

## 2. Decision Drivers & Constraints
- Deterministic math, byte-identical outputs.
- Allowed deps: numpy, pandas, scipy, scikit-learn, ephem, sqlite3.
- Must support Chaquopy/Java import (ADR-001).
- Time-budget: implement quickly, minimize token waste.
- Do NOT delete purely internal helpers.

## 3. Considered Options
A) Package extraction into src/{forecast,reporting,automation,scheduler}/ with __init__.py; split engine, renderer, assembler, scheduler, regime. Each module small, exposes functions via __all__.
B) Lazy-import heavy modules behind TYPE_CHECKING guards; reduces initial load but adds indirection.
C) Single main.py + separate scripts; rejected (breaks tests, loses dynamic behavior).

Recommended: Option A.

## 4. Proposed Implementation Details

### Module Structure
src/
├── __init__.py          # top-level exports
├── forecast/
│   ├── __init__.py
│   ├── engine.py         # ForecastEngine, key_levels_from_reference, nearest_gann_levels, gap_modifier_from_gann, walk_forward_ols, bias_update, quantile_bands
│   └── gann/
│       ├── __init__.py
│       └── strategy.py    # GannSquare9 class + methods
├── reporting/
│   ├── __init__.py
│   ├── renderer.py       # convert_file, HTML_TEMPLATE, render_intelligence_banner, kpi_variants
│   └── kpis.py           # kpi_nifty_* mapping
├── automation/
│   ├── __init__.py
│   ├── assembler.py      # AssembleReport, dispatch_native_alert
│   └── alert.py          # NotificationManager bridge
└── scheduler/
    ├── __init__.py
    ├── runner.py         # run_0845pm_analysis, mobile_desktop_runner interval loop, WorkManager schedules
    └── regime.py         # CycleRegimeAnalyzer integration

mcp_server.py stays at root.

### Memory Reduction
- Return only needed fields; drop fcst/cycle_info/half_band/latest_eval after use.
- Replace accumulations with generators where feasible.
- Avoid global mutable state; pass required context as params; store transients locally.
- Limit concurrent WorkManager workers to 1-2; each holds only its own queue, not full history.

### Quick Performance
- Pre-warm CPython singleton in Application (Chaquopy) before first import.
- Lazy import of forecast.engine inside run_0845pm_analysis() when called.
- Pure algorithms -> no side effects -> fast.
- Avoid multiprocessing (shared state); rely on WorkManager throttling.

### Migration Path
- Add src/ symlink/copy of old files to docs/ADR-001 for reference.
- Update tests/test_sutrana.py to import from new locations.
- Gradually switch mobile_desktop_runner.py to use scheduler.runner.Scheduler instead of inline loop.

### Risks & Mitigations
- Overhead of new package structure: mitigate by piloting gann/strategy.py first.
- Circular imports: avoid by keeping engine.py independent, moving cycle_regime_acnzer to regime.py.
- Test breakage: update tests; verify byte-for-byte output matches existing expectations.
- Android port: expose get_module( android_notification) etc.

## 5. References
- forecast_engine.py:184-202 generate_overnight_gap forecast signature
- forecast_engine.py:328-334 return dict keys
- report_html_renderer.py:616-640 HTML_TEMPLATE.format()
- trading_automation_engine.py:1080 assemble_report
- mobile_desktop_runner.py:73 PORT=8080
- cycle_regime_analyzer.py imported inside forecast_engine.py
- interval_feedback_loop.py rolling metrics
- webapp_dashboard.html:590 poll
- kite_mcp_server.py:1671 dispatch_native_alert
- adaptive_thresholds_engine.py (existing)
