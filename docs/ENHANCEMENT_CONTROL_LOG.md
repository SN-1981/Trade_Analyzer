# SuTrAna — Enhancement Control Log & Audit (2026-11-25)

## Governing Rule (apply to all future enhancements)
An enhancement is considered COMPLETE only when ALL of the following are TRUE:
1. Requirement documented in this log with a unique ENH-ID and acceptance criteria.
2. Code applied to file(s) and syntax validated (`python -c "import ast; ..."` returns SYNTAX_OK).
3. Import smoke test passes for all touched modules.
4. Relevant unit tests pass (full suite: 25 pass / 1 pre-existing infra failure test_11).
5. Reporting surfaces updated (forecast_engine.render_markdown_forecast_audit, report_html_renderer.py KPI cards, trading_automation_engine.py kpis passthrough).
6. Accuracy-impact measurement defined in ACCURACY_MEASUREMENT_FRAMEWORK.md.
7. Audit checklist signed off (items 1-6 verified) — log entry marked AUDITED.

## Change Log
| ENH-ID | Enhancement | Requirement Source | Files Touched | Status | Syntax OK | Imports OK | Tests Pass | Reporting Done | Accuracy Defined | Audited |
|---|---|---|---|---|---|---|---|---|---|---|
| ENH-01 | Forecast Engine walk-forward OLS + Bayesian bias + quantile bands | Section 8 audit (sutrana_fix_status_and_todo.md) | forecast_engine.py | COMPLETE | YES | YES | YES (test_19) | YES | YES | AUDITED |
| ENH-02 | Gann Square of 9 strike anchoring | STRATEGY_ENHANCEMENT_CYCLE_ANALYSIS.md Phase 1 | forecast_engine.py, execute_0845pm_analysis.py, report_html_renderer.py, tests/test_sutrana.py | COMPLETE | YES | YES | YES (test_27) | YES | YES | AUDITED |
| ENH-03 | Pring Special K multi-day positional regime | STRATEGY_ENHANCEMENT_CYCLE_ANALYSIS.md Phase 3 | interval_feedback_loop.py, mobile_desktop_runner.py, tests/test_sutrana.py | COMPLETE | YES | YES | YES (test_27) | YES | YES | AUDITED |
| ENH-04 | Hurst Exponent (R/S) + FLD Cycle Regime Analyzer | STRATEGY_ENHANCEMENT_CYCLE_ANALYSIS.md Phase 2 | cycle_regime_analyzer.py, forecast_engine.py, mobile_desktop_runner.py, tests/test_sutrana.py | COMPLETE | YES | YES | YES (test_28) | YES | YES | AUDITED |

## Pending Enhancements (ENH-05 through ENH-09)

> These 5 improvements were identified from the 20-Nov / 23-Nov / 25-Nov backtest simulation cycle.
> Root cause: feedback-loop pollution, missing GIFT Nifty, shallow close history, Gann over-fading on breakouts, and OLS inactive.

| ENH-ID | Enhancement | Requirement Source | Files Touched | Status | Syntax OK | Imports OK | Tests Pass | Reporting Done | Accuracy Defined | Audited |
|---|---|---|---|---|---|---|---|---|---|---|
| ENH-05 | Fix forecast ledger pollution & prev_close reconstruction | Backtest 2026-11-25: `--test` runs writing `PENDING` rows; broken `prev_close = band_low+60-gap` | mobile_desktop_runner.py, portfolio_manager.py | COMPLETE | YES | YES | YES (test_29) | YES | YES | AUDITED |
| ENH-06 | Wire live GIFT Nifty (cmmkt MCP) + live global macro feeds | Backtest 2026-11-25: `gift_nifty=None`; macro hardcoded | mobile_desktop_runner.py, kite_mcp_server.py | COMPLETE | YES | YES | YES (test_30) | YES | YES | AUDITED |
| ENH-07 | Seed 6-month NIFTY 50 index history from nse-bhavcopy MCP | Backtest 2026-11-25: Hurst stuck at 0.50 (only 5-7 bars); DEFAULT_SIGMA hard-coded at 120 pts | kite_mcp_server.py, mobile_desktop_runner.py, portfolio_manager.py | COMPLETE | YES | YES | YES (test_31) | YES | YES | AUDITED |
| ENH-08 | Context-aware Gann: suppress fade on FLD_BULLISH_GO + bullish VWAP/PCR alignment | Backtest: 20-Nov FLD=FLD_BULLISH_GO but Gann faded +149 pt gap to +19 | forecast_engine.py | COMPLETE | YES | YES | YES (test_32) | YES | YES | AUDITED |
| ENH-09 | Activate walk-forward OLS regression once 5+ clean eval pairs | forecast_engine.py `estimate_coefficients_from_history` body was empty after return | forecast_engine.py, mobile_desktop_runner.py, portfolio_manager.py, report_html_renderer.py | COMPLETE | YES | YES | YES (test_33) | YES | YES | AUDITED |
| ENH-10 | Live India VIX ingestion (Kite Remote MCP / CM-Market / NSE allIndices) & `LIVE_MCP` / `MISSING_NO_DATA` auditability | Live run `2026-12-04`: `[VIX_MISSING_WARN]` fired because bridge never queried `"NSE:INDIA VIX"` or `"INDIA VIX"` | kite_mcp_server.py, mobile_desktop_runner.py, tests/test_sutrana.py | COMPLETE | YES | YES | YES (test_76) | YES | YES | AUDITED |
| ENH-11 | VIX-blended forecast bands, multi-horizon strike sigma, and macro strangle width scaling | VIX usage audit `2026-12-04`: `vix_iv` unused in `expected_move` and `evaluate_macro_regime` unwired | forecast_engine.py, mobile_desktop_runner.py, tests/test_sutrana.py | COMPLETE | YES | YES | YES (test_77) | YES | YES | AUDITED |
| ENH-12 | Primary Kite Remote MCP `quote` index OHLC extraction (`nifty_ohlc`, `banknifty_ohlc`) | Live run `2026-12-04`: `From Open: n/a` and `n/a vs Prev Close` when NSE CM-Market/HTTP failed because Kite only queried `ltp` | kite_mcp_server.py, mobile_desktop_runner.py, tests/test_sutrana.py | COMPLETE | YES | YES | YES (test_78) | YES | YES | AUDITED |
| ENH-13 | Bank Nifty live option chain OI (`PCR`, `Net GEX`, `Max Pain`, `Call/Put Walls`) & live Futures basis | Live run `2026-12-04`: Bank Nifty row showed `PCR —`, `Net GEX —`, `Max Pain 45,000` fallback, and `+110` futures fallback | kite_mcp_server.py, mobile_desktop_runner.py, derivatives_engine.py, trading_automation_engine.py, tests/test_sutrana.py | COMPLETE | YES | YES | YES (test_79) | YES | YES | AUDITED |
| ENH-14 | Multi-horizon `W0/W1/M1/M2/M3` explicit mode separation (`ACTIVE` / `PAPER` / `MONITOR_ONLY`), live Table 4 OI & embedded feedback loop | User request `2026-12-04`: clear entry/paper/monitor roles across all horizons with closed-loop learning | portfolio_manager.py, rollover_transition_analyzer.py, interval_feedback_loop.py, forecast_engine.py, kite_mcp_server.py, mobile_desktop_runner.py, report_html_renderer.py, tests/test_sutrana.py | COMPLETE | YES | YES | YES (test_80–83) | YES | YES | AUDITED |
| ENH-15 | Bank Nifty full parity: Table 4B (`M1/M2/M3`), Section 6B forward strikes/walls, Bank Nifty overnight gap forecast & scoped directional confluence | User audit `2026-12-04`: Table 4, Section 6B, overnight gap forecast & composite directional score remain NIFTY-only | kite_mcp_server.py, rollover_transition_analyzer.py, forecast_engine.py, derivatives_engine.py, interval_feedback_loop.py, portfolio_manager.py, trading_automation_engine.py, mobile_desktop_runner.py, tests/test_sutrana.py | PLANNED | — | — | — | — | — | PENDING |

### ENH-05: Fix Forecast Ledger Pollution & prev_close Reconstruction
**Acceptance Criteria:**
1. `--test` flag AND non-20:45 intervals (e.g. 15:30, 16:30) must NOT write to `forecast_ledger`. Only `08:45`/`20:45`/`interval_num==25` production runs may persist.
2. `prev_close` reconstruction in reconciliation uses actual `nifty_spot` from prior-day `derivatives_snapshot` (not `band_low + 60.0 - gap`).
3. Guard in reconciliation: only evaluate a pending forecast when `target_date <= current_date` (no future-date noise).
4. `test_29` verifies: (a) `--test` does NOT persist to `forecast_ledger`; (b) reconciliation only triggers for 09:02/09:10/09:15 intervals.

### ENH-06: Wire Live GIFT Nifty + Global Macro
**Acceptance Criteria:**
1. At 20:45, call `query_nse_cmmkt_mcp()` → `cm_get_equity_stocks(symbolFilter="GIFT NIFTY")` or fallback to `mcp_live_feed.json["gift_nifty"]`.
2. `macro_shifts` populated from `mcp_live_feed.json` keys `us_10y_change_bp`, `brent_pct`, `dxy_pct` if present; else default `{0, 0, 0}` (not hardcoded positive values that bias forecast up).
3. `mcp_data["gift_nifty"]` correctly passed to `generate_overnight_gap_forecast()`.
4. `test_30` mocks `query_nse_cmmkt_mcp` returning `gift_nifty=25900.0` and verifies it flows into `gift_spread`.

### ENH-07: Seed 6-Month Index History from bhavcopy MCP
**Acceptance Criteria:**
1. New function `query_nse_index_history(months=6)` in `kite_mcp_server.py` calls `get_index_history(indexName="NIFTY 50", months=6, endDate=today)` via bhavcopy MCP.
2. Returns a `List[float]` of daily close prices in ascending date order.
3. `mobile_desktop_runner.py` calls it at startup (or before 20:45 forecast) and falls back to DB-sourced `hist_closes` if MCP unavailable.
4. `compute_pring_special_k` and `CycleRegimeAnalyzer` both benefit from 60-120 bars instead of 5-7.
5. `test_31` verifies `query_nse_index_history` returns a `list` of `float` or returns `[]` gracefully on failure.

### ENH-08: Context-Aware Gann (Suppress Fade on Breakout Alignment)
**Acceptance Criteria:**
1. `GannSquare9.gap_modifier_from_gann()` gains two optional params: `fld_opening_bias: str = "FLD_FADE_NEUTRAL"` and `vwap_spread_pts: float = 0.0`.
2. When approaching **resistance** but `fld_opening_bias == "FLD_BULLISH_GO"` AND `vwap_spread_pts > 0`: return `(0.0, "BREAKOUT_ALIGNMENT_OVERRIDE")` — do NOT fade the gap.
3. When approaching **support** but `fld_opening_bias == "FLD_BEARISH_GO"` AND `vwap_spread_pts < 0`: return `(0.0, "BREAKDOWN_ALIGNMENT_OVERRIDE")`.
4. `generate_overnight_gap_forecast()` passes `fld_opening_bias` and `vwap_spread_pts` through from cycle analysis.
5. `test_32` verifies: Gann fade suppressed when FLD=FLD_BULLISH_GO + vwap>0 near resistance; Gann fade active when FLD=FLD_FADE_NEUTRAL.

### ENH-09: Activate Walk-Forward OLS Regression
**Acceptance Criteria:**
1. New class method `ForecastEngine.estimate_coefficients_from_history(eval_pairs: list)` performs OLS on `[(gift_spread, macro_pts, hw_pts, fut_pts, vwap_pts, pcr_pts, realized_gap)]` tuples.
2. Guard: activates only when `len(eval_pairs) >= 5`; returns `None` (use built-in weights) otherwise.
3. OLS weights are **additive correction deltas** only, never replacing core factor weights entirely (non-dilutive constraint).
4. `mobile_desktop_runner.py` calls it at 20:45 to surface OLS weight decomposition.
5. `render_markdown_forecast_audit()` gains an OLS row showing learned weight deltas.
6. `test_33` verifies OLS returns `None` with <5 pairs and returns a dict with `ols_active=True` with ≥5 pairs.

## Audit Checklist Template (copy per ENH-ID)
- [ ] Requirement written with acceptance criteria
- [ ] Syntax validated (SYNTAX_OK)
- [ ] Import smoke test passes (IMPORTS_OK)
- [ ] Test suite green (excluding pre-existing test_11 infra failure)
- [ ] Reporting surfaces updated for new fields
- [ ] Accuracy impact measurement defined
- [ ] This row marked AUDITED

## Known Pre-Existing Test Failure
- test_11_startup_seeding_and_afterhours_tape: bridge is None outside market hours — NOT a code bug; do not block enhancements on it. (Resolved in later test isolation updates: full `tests/test_sutrana.py` suite now runs **76/76 passing**.)

### ENH-10: Live India VIX Ingestion & Current Usage Audit (2026-12-04)
**What Was Fixed:**
1. `mobile_desktop_runner.py` (`refresh_mcp_bridge` & `_bridge_fetch_secondary_indices_and_stocks`) now queries `"NSE:INDIA VIX"` via Kite Remote MCP, falls back to `query_nse_cmmkt_mcp()` (`kite_mcp_server.py`) and NSE `allIndices` HTTP (`"INDIA VIX"` / `"INDIAVIX"`), and persists `"india_vix"` + `section_timestamps["india_vix"]` into `mcp_live_feed.json`.
2. `run_interval()` sets `macro["vix_source"] = "LIVE_MCP"` when live VIX is present and keeps `"MISSING_NO_DATA"` / `"NO_DATA"` honesty (never falling back to `15.5`).
3. `test_76_live_india_vix_ingestion_and_bridge_persistence` verifies end-to-end ingestion, bridge persistence, and `adaptive_thresholds.vix_source == "LIVE_MCP"`.

**Current VIX Usage (`ENH-11` Completed 2026-12-04):**
- `adaptive_thresholds_engine.py` (`calibrate_session_thresholds`) scales stock action thresholds by `vol_multiplier`.
- `options_greeks.py` (`default_vix` fallback IV) and `forecast_engine.py` (`build_forward_horizon_analysis` strike Greeks + `0.65 * realized_sigma + 0.35 * (vix_iv / sqrt(252))` expected move).
- `forecast_engine.py` (`generate_overnight_gap_forecast`) blends `0.65 * DEFAULT_SIGMA + 0.35 * vix_sigma_pts` into `half_band` (`vix_used`, `effective_sigma_pts`).
- `mobile_desktop_runner.py` wires `DerivativesEngine.evaluate_macro_regime(india_vix=live_vix_val)` into `effective_width_scale` for strangle profit-harvest and defensive rolls.

### ENH-12: Kite Remote MCP Index OHLC Extraction (2026-12-04)
- **Root Cause:** `query_kite_remote_mcp()` only used `mode="ltp"`, leaving `nifty_ohlc` and `banknifty_ohlc` as `None` whenever secondary NSE CM-Market MCP / `allIndices` HTTP failed, which caused `From Open: n/a` and `n/a vs Prev Close`.
- **Fix:** Added `query_kite_index_ohlc_mcp()` in `kite_mcp_server.py` (`mode="quote"`) to extract `open`, `high`, `low`, and `previousClose` (`ohlc.close`), and wired it into `refresh_mcp_bridge()` in `mobile_desktop_runner.py` ahead of NSE HTTP fallbacks. Verified via `test_78_kite_index_ohlc_extraction_and_gap_strings`.

### ENH-13: Bank Nifty Live Option Chain OI & Futures Basis (Complete)
- Detailed implementation plan written to [ENH-13-BANKNIFTY-OI-FUTURES-PLAN.md](file:///c:/Users/sunil/OneDrive/trade-analysis/latest/docs/ENH-13-BANKNIFTY-OI-FUTURES-PLAN.md).
- Eliminates the `Max Pain: 45,000` / `PCR: —` / `+110` futures fallback on Bank Nifty by fetching `ATM ± 8` Bank Nifty option-chain OI via Kite Remote MCP `mode="quote"` in `refresh_mcp_bridge()`, persisting `banknifty_option_chain` and `banknifty_fut` in `mcp_live_feed.json`, and scoping Bank Nifty `Strike OI Matrix` & `Net GEX` to Bank Nifty's own chain.

### ENH-14: Multi-Horizon Book (`W0/W1/M1/M2/M3`), Paper Tracking & Embedded Feedback Loop (Complete)
- Detailed 3-phase blueprint written to [ENH-14-MULTI-HORIZON-BOOK-AND-FEEDBACK-PLAN.md](file:///c:/Users/sunil/OneDrive/trade-analysis/latest/docs/ENH-14-MULTI-HORIZON-BOOK-AND-FEEDBACK-PLAN.md).
- Separates `ACTIVE` (`W0`, Bank Nifty `M1`), `PAPER` (`W1`, Nifty `M1`, `M2`), and `MONITOR_ONLY` (`M3`) roles with zero mixing into real F&O P&L/tax, wires live forward-chain OI into Table 4, embeds per-horizon decay/containment learning into `interval_feedback_loop.py`, and adds Time-Based + Signal-Based `PAPER → ACTIVE` Promotion.

### ENH-15: Bank Nifty Full Analytical & Forecasting Parity (Planned)
- Detailed blueprint written to [ENH-15-BANKNIFTY-FULL-PARITY-PLAN.md](file:///c:/Users/sunil/OneDrive/trade-analysis/latest/docs/ENH-15-BANKNIFTY-FULL-PARITY-PLAN.md).
- Extends Table 4 (`M1/M2/M3` monthly-only term structure), Section 6B forward strike forecasts & `M2/M3` OI walls, overnight gap forecasting (`20:45`/`08:45`), and Bank Nifty-scoped `Composite Directional Score` (`bn_fut_buildup` + `bn_strike_oi_analysis` + banking pillars) to full parity with NIFTY.
## Pending Enhancements (2026-12-21): Large-File Radar

> Source: [LARGE_FILE_BREAKDOWN.md](LARGE_FILE_BREAKDOWN.md) — full per-file breakdowns, root causes and measurements (2026-12-21 ~21:45 IST).

| ENH-ID | Enhancement | Requirement Source | Files Touched | Status | Syntax OK | Imports OK | Tests Pass | Reporting Done | Accuracy Defined | Audited |
|---|---|---|---|---|---|---|---|---|---|---|
| ENH-20 | Cap `prev_kpis` snapshot chain at one generation (current_interval.json 25.9 MiB → ≤0.5 MiB) | LARGE_FILE_BREAKDOWN.md §1 | mdr_phases/phase_render_and_dispatch.py, state_io.py | PLANNED | — | — | — | — | — | PENDING |
| ENH-21 | Telemetry hygiene: pytest-run suppression, [PORTFOLIO DB] snapshot-notice dedupe, size-based rotation, session-aware HEALTH_WATCHDOG | LARGE_FILE_BREAKDOWN.md §3–4 | structured_logging.py, portfolio_manager.py, health_watchdog.py, mobile_desktop_runner.py | PLANNED | — | — | — | — | — | PENDING |
| ENH-22 | portfolio.db retention: prune stock_decision_matrix beyond N sessions + VACUUM | LARGE_FILE_BREAKDOWN.md §2 | portfolio_manager.py | PLANNED | — | — | — | — | — | PENDING |

### ENH-20: Cap prev_kpis at One Generation
**Acceptance Criteria:**
1. `phase_render_and_dispatch.py` strips the embedded `prev_kpis["prev_kpis"]` before `interval_kpis.setdefault("prev_kpis", prev_kpis)` (persisted depth ≤ 1).
2. `current_interval.json` steady-state ≤ 0.5 MiB after two consecutive intervals.
3. KPI delta cards (report_html_renderer, report_priority_layer, one_minute_report) render identical `prev` values — golden comparison on a reference interval.
4. Unit test: build kpis with nested prev_kpis, run the seam, assert on-disk depth == 1.

### ENH-21: Telemetry Hygiene
**Acceptance Criteria:**
1. Telemetry writes suppressed (or routed to a test log) when running under pytest — env var set in tests/conftest.py.
2. `[PORTFOLIO DB] Pre-migration automated snapshot` notice logs at most once per path (or DEBUG level).
3. Log rotation: files > 5 MiB roll over (keep 1 compressed generation).
4. `health_watchdog.evaluate_health()` skips feed/interval freshness checks outside market hours (no post-close "not ready" episodes).
5. A quiet trading day's telemetry ≤ 200 KB.

### ENH-22: stock_decision_matrix Retention
**Acceptance Criteria:**
1. `prune_stock_decision_matrix(keep_sessions=N)` (default 5 sessions) runs on the 08:45 PM official close.
2. `VACUUM` executes after pruning; DB steady-state < 1.5 MiB.
3. Report surfaces (stock decision history) unaffected for kept sessions; older rows gracefully absent.
4. Unit test: seed 10 sessions, prune, assert only newest N remain and DB shrank.

### Housekeeping (no ENH-ID): delete scratch/sa34 ruff artifacts
`scratch/sa34/baseline_ruff.json` (1.55 MiB), `scratch/sa34/current_ruff.json` (1.52 MiB),
`scratch/sa34/baseline/ruff.log` (1.28 MiB) — SA-34 parity gates closed (branch merged
2026-12-20); `scratch/` is git-untracked (deletion permanent, reproducible by re-running
ruff). Reclaims 4.35 MiB.

