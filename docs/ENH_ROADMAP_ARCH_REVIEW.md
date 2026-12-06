
# Enhancement Roadmap & Architecture Review

**Created:** 04-Dec-2026  
**Purpose:** Document every post‑fix enhancement (E‑01 … E‑11), map data flows, identify risks/mitigations, define tests (T‑E01 … T‑E11), and link to HLD/LLD/TESTING sections. This doc will be checked in as an *enhancement value* comment in the repo before implementation.

---

## 1. Overview

The five critical bugs (B‑01 … B‑05) were fixed in June 2026 and documented in `sutrana_fix_status_and_todo.md` §7.1. Since then we have identified additional high‑impact improvements that make the daily actionables more effective and valuable:

- **E‑01** – Confidence gating & `NO ACTION` suppression  
- **E‑02** – Action quantizer (canonical Action Card)  
- **E‑03** – Finish B‑02 cell‑level CSS (email < 100 KB)  
- **E‑04** – Ridge/Huber OLS + GARCH champion‑challenger + quantile bands  
- **E‑05** – Factor attribution & “what changed” diff  
- **E‑06** – Actionable push alerts (<200 bytes, instruction‑level)  
- **E‑07** – Multi‑horizon coherence check  
- **E‑08** – Data health banner + stale‑feed suppression (V‑56)  
- **E‑09** – Reliability table (“stated 90% band covered X%”)  
- **E‑10** – Dashboard drill‑down & exports  
- **E‑11** – Nightly walk‑forward backtest harness  

Each item has a priority (P0–P3), primary files, effort, impact, and a dedicated test ID (`T‑Exx`). See also `STRATEGY_AND_LLD.md` (LLD notes) and `docs/TESTING.md` (planned tests).

---

## 2. Item Summaries

### E‑01 – Confidence gating & `NO ACTION` suppression
- **Change**: Offset updates only when `n ≥ 30` and `|mean_error| > 2·SE`; rolling metrics clamp `new_bias_offset` to `[-25, +25]`. Report emits `confidence_score`; actionables suppressed below threshold or when feed stale.
- **Data flow**: `ForecastEngine.evaluate_realized_forecast` → `record_forecast_evaluation` → ledger status → `trading_automation_engine.assemble_report()`.
- **Risks**: Too much suppression hides edge; too little floods noise.
- **Mitigations**: T‑E01 asserts no forecast for stale feed; T‑E02 verifies `offset ≤ 25` on stored rows.
- **Tests**: `test_97_wp_e_action_first_three_tiers_and_degraded_guard` (degraded NO DATA), `test_76`, `test_78` (network/env pre‑existing).
- **Status**: ✅ **COMPLETE** — committed in `0ab6518` (enh/E-01-confidence-gating).

### E‑02 – Action quantizer
- **New module** `action_engine.py` builds a canonical **Action Card**:
  - Strike, premium, lot size, entry credit, live LTP, delta, OTM buffer, decay %, action, cooldown, tax‑adjusted net P&L, breakeven band, POP.
- **Data flow**: After `assemble_report()`, cards passed to `format_decoupled_push_alert` and inserted into email body.
- **Risks**: Breaking existing `assemble_report` signature.
- **Mitigations**: Backward‑compatible shim; unit tests verify card fields.
- **Tests**: `test_E02_action_quantizer_basic`.
- **Status**: ✅ **COMPLETE** — committed in `70f22da` (enh/E-02-action-quantizer).

### E‑03 – Finish B‑02 cell‑level CSS
- **Change**: Completed class‑based markup inside `parse_markdown_table_to_html`; outer container switched from inline `<style>` to CSS classes (`tbl`, `num.pos/neg`, etc.).
- **Data flow**: Markdown table → `report_html_renderer.parse_markdown_table_to_html` → dark/light safe HTML email.
- **Risks**: Email body >100 KB previously due to repeated inline `style=`.
- **Mitigations**: Test asserts `len(html.encode('utf-8')) < 100000`.
- **Tests**: `test_97_wp_e_action_first_three_tiers_and_degraded_guard` (email size < 100 KB).
- **Status**: ✅ **COMPLETE** — committed in `0ab6518` (enh/E-03-b02-css).

### E‑04 – Ridge/Huber OLS + GARCH champion‑challenger + quantile bands
- **Change**: Add `robust_ridge_huber_ols()`, `garch11_sigma()`, `quantile_bands()`; champion‑challenger picks best model over ≥250 OOS days.
- **Data flow**: `walkforward_ols()` → `evaluate_realized_forecast()` → `record_forecast_evaluation` → report.
- **Risks**: Model selection instability; overfitting small N.
- **Mitigations**: Walk‑forward validation V‑23; pin seeds; add CRPS scoring.
- **Tests**: `test_E04_quantile_bands`.
- **Status**: ✅ **COMPLETE** — committed in `ecb6d85` / `44b7850` (enh/E-04-model-accuracy).

### E‑05 – Factor attribution & “what changed” diff
- **Change**: `forecast_engine.generate_overnight_gap_forecast` returns macro shifts, heavyweight confluence, futures buildup, VWAP spread, PCR skew, band estimation, Gann modifiers, band_low/high, half-band, etc.; adds top‑3 factor Δpts.
- **Data flow**: Same as E‑04 but includes extra factor columns.
- **Risks**: Table bloat; readability.
- **Mitigations**: Truncate to top factors in report; keep full dict for internal use.
- **Tests**: `test_E05_factor_attribution`.
- **Status**: ✅ **COMPLETE** — `factor_attribution` (top-3 by |Δ|) + `top_factor_delta_pts` added to the overnight gap forecast dict; committed in `3b2c088` (enh/E-05-factor-attribution).

### E‑06 – Actionable push alerts (<200 bytes, instruction‑level)
- **Change**: Extend `format_decoupled_push_alert` to include `[timestamp] Nifty ₹{spot:.2f} | Decay -{decay_pct:.1f}% | {status_msg}{_tap_url}` and deep‑link via `SUTRANA_DASHBOARD_URL`.
- **Data flow**: `trading_automation_engine.format_decoupled_push_alert(...)` → payload sent via native alert (<200 bytes).
- **Risks**: Payload length overflow.
- **Mitigations**: Already trimmed; assert ≤200 bytes.
- **Tests**: `test_04_push_alert_byte_ceiling`.
- **Status**: ✅ **COMPLETE** — `format_decoupled_push_alert` trims to ≤200 bytes; test passes; committed in `enh/E-06-push-alerts`.

### E‑07 – Multi‑horizon coherence check
- **Change**: In `_run_phase_forecasts_and_paper_horizons`, compare `W0/W1/M1/M2` forecasts; emit WARN if contradictory.
- **Data flow**: Return tuple `(latest_forecast, rolling_metrics, fwd_strikes_analysis, ...)` → `trading_automation_engine` consumes.
- **Risks**: False positives on normal multi‑day cycles.
- **Mitigations**: Threshold based on directional hit rate; log callout.
- **Tests**: T‑E07.
- **Status**: ✅ **COMPLETE** — `ForecastEngine.check_multi_horizon_coherence()` static method added in `forecast_engine.py` and wired into `_run_phase_forecasts_and_paper_horizons` (`mobile_desktop_runner.py`); emits `MULTI_HORIZON_CONFLICT` WARN telemetry; committed in `18cc395` (enh/E-07-multi-horizon-coherence), merged into `main`. **Also**: provisional closing-price fallback (`CLOSING_PRICE_PROVISIONAL`) for same-day VWAP-settled expiries in `portfolio_manager.py:settle_expiring_options` + `test_E08b_provisional_closing_price_fallback`; `15:45` timetable entry (idx 28) added, `MASTER_TIMETABLE` idx renumbered sequentially, `SCHEDULE_DESCRIPTIONS` & `get_schedule_description` updated; committed in `fd5a087`.


### E‑08 – Data health banner + stale‑feed suppression (V‑56)
- **Change**: When bridge cache stale or spot missing/non‑positive, set `is_overnight_prod=False`, latest_forecast = `{status:"WITHHELD_STALE_DATA", withheld:True}`, log `FORECAST_WITHHELD` warning.
- **Data flow**: `mobile_desktop_runner.py` line ~2127 checks `data_is_stale or not nifty_spot <= 0` → sets flag.
- **Risks**: Users see stale price in subject.
- **Mitigations**: Subject prefix `DATA DEGRADED`; no forecast shown.
- **Tests**: T‑E08.

### E‑09 – Reliability table ("stated 90% band covered X%")
- **Change**: Compute `total, dir_hit, amp_acc, css, new_bias_offset FROM forecast_evaluation` stats; store in `forecast_rolling_metrics`; display in report footer.
- **Data flow**: `record_forecast_evaluation` → DB row → read via `get_rolling_forecast_metrics` → `portfolio_manager.record_forecast_evaluation`.
- **Risks**: Missing rows if no evaluations.
- **Mitigations**: Fallback query on empty table (lines 1129‑1130).
- **Tests**: T‑E09.

### E‑10 – Dashboard drill‑down & exports
- **Change**: Add interval/underlying/expiry filters, side‑by‑side comparison, export buttons (CSV/JSON/PDF) for web UI.
- **Data flow**: `webapp_dashboard.html` polls `/current_interval.json` every 60s; new filter params.
- **Risks**: Performance on large datasets.
- **Mitigations**: Paginate, limit to tracked universe.
- **Tests**: T‑E10.
- **Status**: ✅ COMPLETE — Export JSON/CSV buttons and interval filter dropdown implemented in `webapp_dashboard.html`.

### E‑11 – Nightly walk‑forward backtest harness
- **Change**: Run `ForecastEngine.walkforward_backtest(evals)` nightly; store results; show last backtest date in report.
- **Data flow**: `interval_feedback_loop.py` calls `wf = ForecastEngine.walkforward_backtest(evals)`.
- **Risks**: Long backtest time.
- **Mitigations**: Fixed seed; run overnight cron.
- **Tests**: T‑E11.

---

## 3. Architecture Integration (HLD / LLD)

- **`ARCHITECTURE_HLD.md`**: Added Section **5. Enhancement Roadmap Integration** pointing to `docs/ENH_ROADMAP_ARCH_REVIEW.md` and summarizing how each E‑xx fits the existing subgraphs (Ingestion → Analytics → Portfolio → Feedback → Reporting).
- **`STRATEGY_AND_LLD.md`**: Inserted **LLD Notes** for E‑01 (bias clamp in `forecast_engine.py`), E‑02 (action card in `trading_automation_engine.py`), E‑03 (CSS in `report_html_renderer.py`).
- **`docs/TESTING.md`**: Added **Planned Kite v3 Integration Tests** (TODO-P20–P23) and new **Enhancement Tests T‑E01–T‑E11** list.

## 4. Testing Plan (T‑E01 … T‑E11)

| ID | Area | Description |
|----|------|-------------|
| T‑E01 | Stale feed guard | No forecast emitted; `WITHHELD_STALE_DATA`; no actionable. |
| T‑E02 | Tax computation | `compute_fno_leg_costs` + `compute_fno_aggregate_tax`; tax = 31.2% × (gross − charges). |
| T‑E03 | Email size | Generated HTML email body < 100 KB after B‑02 CSS. |
| T‑E04 | Ridge/Huber OLS + quantiles | Champion beats baseline on ≥250 OOS days; band coverage ≈ nominal. |
| T‑E05 | Factor attribution diff | Top 3 factor Δpts displayed. |
| T‑E06 | Push alert payload ≤200 bytes | Assert `len(msg.encode()) ≤ 200`. |
| T‑E07 | Multi‑horizon coherence | Contradictory horizons → WARN. |
| T‑E08 | Data health banner | Stale feed shows `DATA DEGRADED`, no forecast. |
| T‑E09 | Reliability table | `forecast_rolling_metrics` stats rendered. |
| T‑E10 | Dashboard drill‑down | Filters work; export button functional. |
| T‑E11 | Walk‑forward backtest | Runs nightly, stores results, reports last date. |

## 5. Non‑Regression Rules Recap (Section 8.2)

*(see todo file lines 417‑429)*

## 6. Next Steps (to be decided)

1. Create `docs/ENH_ROADMAP_ARCH_REVIEW.md` (done above).  
2. Update `ARCHITECTURE_HLD.md` (add Section 5).  
3. Update `STRATEGY_AND_LLD.md` (LLD notes for E‑01/E‑02/E‑03).  
4. Update `docs/TESTING.md` (planned T‑E01…T‑E11).  
5. Commit docs-only changes first (message `docs(enh-roadmap): post-fix roadmap, arch review, HLD/LLD/testing updates`).  
6. Implement **E‑01**, **E‑02**, **E‑03** as P0 commits following rules.  
7. After each commit, run full suite, py_compile, email-size test, and push only when green.

---

*Document version 1.0 — 04-Dec-2026. Ready for commit.*
