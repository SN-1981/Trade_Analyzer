# ENH-15: Bank Nifty Full Analytical & Forecasting Parity (`Table 4B`, `Section 6B`, Overnight Gap Forecast & Scoped OI Confluence)

**Status:** `PLANNED` (Created `2026-12-04`; **revised `2026-12-22`** — verified line-level change map, refreshed test numbering, 3 latent bugs found)  
**Owner:** SuTrAna Core Pipeline  
**Files in Scope:** `kite_mcp_server.py`, `rollover_transition_analyzer.py`, `forecast_engine.py`, `derivatives_engine.py`, `interval_feedback_loop.py`, `portfolio_manager.py`, `trading_automation_engine.py`, `mdr_phases/phase_forecasts_and_paper_horizons.py`, `mdr_phases/phase_render_and_dispatch.py`, `mdr_phases/phase_execute_and_render.py`, `mdr_phases/phase_stocks_and_morning_reconcile.py`, `tests/test_sutrana.py`

> **Revision note (2026-12-22):** the monolithic `mobile_desktop_runner.py` has since been decomposed into `mdr_phases/` seam modules (SA-34); all runner-side change points below reference the extracted seam files. Test numbering refreshed — the original `test_84`/`test_85` slots are taken (suite is now at `test_136`, 137 passing), so the new tests are `test_137`–`test_139`.

---

## 0. Foundation Already in Place (ENH-13/14 — no rework needed)

| Asset | Location | Status |
|---|---|---|
| BN live option chain (`mcp_data["banknifty_option_chain"]`) | `kite_mcp_server.py` MCP bridge | ✅ Live (2026-12-22 09:02 log: `BN_OI_CHAIN_LIVE 32 legs, PCR 2.4`) |
| BN futures (`banknifty_fut`, `banknifty_fut_oi`) | MCP bridge payload | ✅ Live |
| BN forward chains fetch | `fetch_forward_horizon_chains(..., underlying="BANKNIFTY")` | ✅ Working |
| `_bn_fwd` forward-strike analysis | `mdr_phases/phase_forecasts_and_paper_horizons.py:171-181` | ⚠️ Built but discarded (only opens PAPER M2 legs) |
| BN paper horizon legs (`M1 ACTIVE / M2 PAPER / M3 MONITOR`) | paper-horizon tables, `portfolio_manager.py` | ✅ ENH-14 complete |
| `RolloverTransitionAnalyzer(underlying)` constructor param | `rollover_transition_analyzer.py:35` | ✅ Accepts underlying; only ever instantiated for NIFTY |
| `daily_market_snapshot.banknifty_close` column | `portfolio_manager.py:449-452` | ✅ Exists (BN 6-month closes sourceable) |

---

## 1. Why Bank Nifty Still Appears Secondary in Some Report Sections

While `ENH-13` (live Bank Nifty `ATM ± 8` option chain OI, `PCR`, `Net GEX`, `Max Pain`, and `banknifty_fut`) and `ENH-14` (Bank Nifty `M1 ACTIVE` / `M2 PAPER` / `M3 MONITOR_ONLY` forward chains) added core Bank Nifty data, four analytical/reporting pipelines remain **NIFTY-only**:

1. **Table 4 (Term-Structure Expiry Rollover):** `trading_automation_engine.py:1283-1289` (`_build_report_quantitative_sections`) only runs `rollover_analyzer.analyze_term_structure(spot_price=nifty_spot, ...)`. Bank Nifty's `M1 / M2 / M3` live OI & rollover pace have no dedicated Table 4B section.
2. **Section 6B (Forward Multi-Horizon Strike Forecasts & Institutional Walls):** `mdr_phases/phase_forecasts_and_paper_horizons.py:171-199` builds `_bn_fwd` but only uses it to open the `PAPER` `M2` leg; it is not persisted to `forward_strike_forecasts`, not returned, and not rendered in Section 6B.
3. **Overnight Gap Forecast & Cycle Regime (`Gann` / `Hurst` / `FLD` / `OLS`):** `generate_overnight_gap_forecast()` and `hist_closes` (6-month bhavcopy seed) only run on `NIFTY 50` (`phase_forecasts_and_paper_horizons.py:51-103`), not `NIFTY BANK`.
4. **Directional Confluence Score (`PROACTIVE_CALL_DEFENSE` / `PROACTIVE_PUT_DEFENSE`):** `mdr_phases/phase_render_and_dispatch.py:488-505` passes NIFTY's `strike_oi_analysis` and `fut_buildup` into `synthesize_composite_directional_regime()` (`interval_feedback_loop.py:64`), so Bank Nifty short-call/put defense directives still reference NIFTY's directional score. **Production evidence (feedback journals, 2026-12-01/02):** `Bank Nifty 64,600 CE` flagged `PROACTIVE_CALL_DEFENSE (Score: +52.5)` — that is NIFTY's composite score applied to a BN leg.

### 1.1 Latent bugs found during 2026-12-22 planning (fix inside ENH-15)

| # | Bug | Location | Impact if unfixed |
|---|---|---|---|
| **B1** | `fcst_id = f"FWD_{created_date}_{target_expiry}"` — PK contains neither `underlying` nor `horizon_label` | `portfolio_manager.py:2244` (`record_forward_strike_forecast`) | `INSERT OR REPLACE` silently **clobbers** a NIFTY row when a BN row shares the same date + target expiry (also latent for two NIFTY horizons sharing one expiry) |
| **B2** | `evaluate_due_forward_strike_forecasts(current_date, current_spot)` grades ALL PENDING rows against a single NIFTY spot | `portfolio_manager.py:2265-2300` | BN forward-strike rows containment-graded on the NIFTY spot → wrong `contained` / `realized_net_pts` → corrupted safety-multiplier learning |
| **B3** | Morning reconciliation evaluates every pending overnight forecast against `realized_spot=nifty_spot` | `mdr_phases/phase_stocks_and_morning_reconcile.py:138-145` | BN overnight forecasts graded on NIFTY's realized gap → corrupted `new_bias_offset` calibration loop |

---

## 2. Component-by-Component Change Map (verified 2026-12-22)

### Component 1 — Bank Nifty Term-Structure Table (`Table 4B`, `M1 / M2 / M3`)

| # | File / Line | Change |
|---|---|---|
| 1.1 | `mdr_phases/phase_forecasts_and_paper_horizons.py:171-181` | Set `_bn_fwd["horizons_raw"] = _bn_horizons` (mirror NIFTY line 135); extend the phase return tuple from 8 to 9 elements (add `bn_fwd_strikes_analysis`) |
| 1.2 | `mdr_phases/phase_execute_and_render.py:126` | Update the 8-element tuple unpack to 9; thread `bn_fwd_strikes_analysis` into the render context |
| 1.3 | `trading_automation_engine.py:1244-1326` (`_build_report_quantitative_sections`) | After NIFTY `term_md` (1287-1289): instantiate `RolloverTransitionAnalyzer("BANKNIFTY")`, run `analyze_term_structure(spot_price=banknifty_spot, forward_chains=(bn_fwd_data or {}).get("horizons_raw"))`, filter to **M1/M2/M3 only (drop `W0`/`W1` — NSE monthly-only BN rules)**, render compact block beneath NIFTY Table 4 |
| 1.4 | `rollover_transition_analyzer.py` | Prefer call-site filtering (lower risk); optional `monthly_only` param only if cleaner |

### Component 2 — BN Forward Strike Forecasts & `M2/M3` Walls (`Section 6B`) — **HIGH schema risk**

| # | File / Line | Change |
|---|---|---|
| 2.1 | `portfolio_manager.py:386-408` (DDL) | Add `underlying TEXT NOT NULL DEFAULT 'NIFTY'` to `forward_strike_forecasts` |
| 2.2 | `portfolio_manager.py:436` (`upgrade_derivatives_and_forecast_schema`) | ALTER TABLE migration, column-presence-guarded (pattern at 380-384); legacy rows default `'NIFTY'` |
| 2.3 | `portfolio_manager.py:2240-2263` | **Fix B1**: new `fcst_id` format `FWD_{underlying}_{date}_{expiry}_{horizon_label}` for new rows (legacy IDs untouched — different format, no collision); add `underlying` to the INSERT |
| 2.4 | `portfolio_manager.py:2265-2300` | **Fix B2**: add backward-compatible `spot_map: Optional[Dict[str, float]] = None`; per row pick spot by `underlying` (legacy rows fall back to `current_spot`) |
| 2.5 | `mdr_phases/phase_forecasts_and_paper_horizons.py:109` | Caller passes `spot_map={"NIFTY": nifty_spot, "BANKNIFTY": banknifty_spot}` |
| 2.6 | `mdr_phases/phase_forecasts_and_paper_horizons.py:186-199` | Persist BN strike forecasts (`M1_MONTHLY` + `M2_FAR`) via `record_forward_strike_forecast({..., "underlying": "BANKNIFTY"})`, guarded by `"--test" not in sys.argv` (mirror NIFTY lines 140-145) |
| 2.7 | `forecast_engine.py:1035` (`render_markdown_forward_strikes`) | Optional `bn_fwd_analysis` param; render a "Bank Nifty Forward Strike Forecasts & M2/M3 Institutional Walls" sub-block in Section 6B |
| 2.8 | `trading_automation_engine.py:1318-1321` | Pass `bn_fwd_analysis` through `_build_report_quantitative_sections` params + its caller |
| 2.9 | `portfolio_manager.py:2302+` (`get_forward_strike_learning_stats`) | v1: keep a single global safety multiplier; BN-scoped multiplier = follow-up |

### Component 3 — BN Overnight Gap Forecast & 6-Month Close History — **HIGH schema risk**

| # | File / Line | Change |
|---|---|---|
| 3.1 | `portfolio_manager.py:777-795` (DDL) | Add `underlying TEXT NOT NULL DEFAULT 'NIFTY'` to `forecast_ledger` |
| 3.2 | `portfolio_manager.py:1093-1123` (`record_forecast`) | Add `underlying` to the INSERT (`forecast.get("underlying", "NIFTY")`) |
| 3.3 | `forecast_engine.py:186` (`generate_overnight_gap_forecast`) | Add `underlying: str = "NIFTY"` param (labels + returned dict key); body is already param-generic (spot/fut/basis/confluence are plain floats) |
| 3.4 | `portfolio_manager.py` — new `get_historical_banknifty_closes(limit=180)` | Read `banknifty_close` from `daily_market_snapshot` (line 452), mirroring `get_historical_nifty_closes` (line 978); bhavcopy top-up via `query_nse_index_history("Nifty Bank", months=6)` (test_31 pattern) |
| 3.5 | `mdr_phases/phase_forecasts_and_paper_horizons.py:51-103` | Parallel BN branch inside `is_overnight_prod`: banking-pillar confluence (filter `heavyweights` to HDFCBANK / ICICIBANK / KOTAKBANK / AXISBANK / SBIN), BN basis from `mcp_data["banknifty_fut"]`, BN PCR from the BN chain, `underlying="BANKNIFTY"`, `forecast_id=f"FCSTBN_{date}_{time_tag}"`, `record_forecast` in prod; same `data_is_stale` withholding guard (lines 53-59); return as `latest_bn_forecast` |
| 3.6 | `mdr_phases/phase_stocks_and_morning_reconcile.py:109-151` | **Fix B3**: select `realized_spot` (`banknifty_spot`) and `previous_close` (`get_snapshot_close_for_date(gen_date, underlying="BANKNIFTY")`) per `p_fcst["underlying"]` |
| 3.7 | `portfolio_manager.py` (`get_snapshot_close_for_date`) | Optional `underlying="NIFTY"` param (read `banknifty_close` when `"BANKNIFTY"`) |
| 3.8 | `forecast_engine.py` (`render_markdown_forecast_audit`) | Render the BN forecast band alongside NIFTY when present |
| 3.9 | OLS calibration (`get_clean_eval_pairs`) | v1: BN reuses NIFTY OLS or skips it (BN eval history starts empty); follow-up once ≥30 BN eval pairs exist |

### Component 4 — BN-Scoped `Composite Directional Score` — **HIGH directive risk**

| # | File / Line | Change |
|---|---|---|
| 4.1 | `mdr_phases/phase_render_and_dispatch.py:482-505` | Compute `bn_fut_buildup` (`classify_futures_buildup` on `banknifty_fut` / `banknifty_fut_oi` + prior state), `bn_strike_oi_analysis` (`analyze_strike_oi_matrix` on the BN chain, **step=100.0**, `num_strikes=5`), `bn_pillar_confluence` (banking-pillar subset), `bn_composite_regime` (`synthesize_composite_directional_regime(...)` with `banknifty_tech["bias_badge"]`) |
| 4.2 | `interval_feedback_loop.py` (`get_prior_interval_state`, ~lines 40-61) | Persist `banknifty_fut`, `banknifty_fut_oi`, `bn_basis` in the prior-snapshot dict so BN buildup uses real previous values (until then: current-value fallback, as NIFTY does pre-change) |
| 4.3 | `mdr_phases/phase_render_and_dispatch.py:500-505` (`deriv_bundle`) | Add keys: `bn_strike_oi_matrix`, `bn_futures_buildup`, `bn_tech_bias`, `bn_composite_regime` |
| 4.4 | `interval_feedback_loop.py` (`compute_feedback` directive generation, before line 540) | Per-leg regime selection: `PROACTIVE_CALL_DEFENSE` / `PROACTIVE_PUT_DEFENSE` on BN legs use `bn_composite_regime` score/walls (select by `leg["underlying"]`) |
| 4.5 | `interval_feedback_loop.py:593-610` (`render_markdown_section`) | Add a "Bank Nifty Composite Directional Score" matrix line when `bn_composite_regime` is present |
| 4.6 | `phase_forecasts_and_paper_horizons.py:226` (horizon feedback) | v1: keep the NIFTY score in the shared `horizon_fb_eval`; BN-scoped horizon feedback = follow-up |

---

## 3. Implementation Order (dependency-driven phases)

1. **Phase A — Schema migrations first** (2.1, 2.2, 2.3, 3.1, 3.2, 3.7): all DB changes with backward-compat defaults; run the full suite → zero regressions before touching logic.
2. **Phase B — Plumbing** (1.1, 1.2, 2.5, 2.6): return/propagate `_bn_fwd` + `spot_map`. No NIFTY behavior change.
3. **Phase C — Component 4** (4.1-4.5): BN composite score + per-leg directive scoping. Highest directive-behavior risk → do in isolation, verified by the divergent-score test before anything else touches directives.
4. **Phase D — Component 3** (3.3, 3.4, 3.5, 3.6, 3.8): BN forecast generation + scoped morning eval.
5. **Phase E — Components 1-2 rendering** (1.3, 1.4, 2.7, 2.8): Table 4B + Section 6B blocks.
6. **Phase F — Tests & gates**: `python check_undefined_names.py`, full pytest (~6 min), commit per phase, push, live-validate on the next 08:45 PM / 09:02 AM cycle.

---

## 4. Breakage-Risk Matrix (updated 2026-12-22)

| Pipeline | Affected Files | Schema/Migration Risk | Directive Behavior Risk | Test Gap | Mitigation |
|---|---|---|---|---|---|
| **Table 4B** (Term-Structure M1/M2/M3) | `trading_automation_engine.py`, `rollover_transition_analyzer.py`, `mdr_phases/phase_forecasts_and_paper_horizons.py` | Low — no DB changes | Medium — BN rollover pace differs from NIFTY; harvest/roll thresholds need BN-specific calibration | `test_137` (BN Table 4B M1/M2/M3 only, no W0/W1) | Golden test on the BN block; NIFTY Table 4 output byte-identical (regression guard) |
| **Section 6B** (Forward Strike Forecasts & M2/M3 Walls) | `mdr_phases/phase_forecasts_and_paper_horizons.py`, `forecast_engine.py`, `trading_automation_engine.py`, `portfolio.db` | **High** — `underlying` column + **B1** PK collision fix + **B2** wrong-spot eval fix | Medium — BN M2/M3 Call/Put walls change Section 6B layout | `test_138` (BN persistence, PK coexistence, `spot_map` eval, M2/M3 walls display) | Column default `'NIFTY'` preserves legacy rows; new ID format never collides with legacy IDs |
| **Overnight Gap Forecast** (Gann/Hurst/FLD/OLS) | `forecast_engine.py`, `portfolio.db`, `kite_mcp_server.py`, `mdr_phases/phase_stocks_and_morning_reconcile.py` | **High** — `underlying` column + **B3** morning-eval spot-scoping fix + BN close seeding | Medium — BN forecast needs banking-pillar confluence (HDFCBANK, ICICIBANK, KOTAKBANK, AXISBANK, SBIN) + BN PCR | `test_139` (BN gap forecast + band at 20:45/08:45 + scoped morning eval) | Same migration pattern; DB-first fallback from `daily_market_snapshot.banknifty_close` if bhavcopy MCP times out |
| **PROACTIVE_CALL_DEFENSE** (Composite Directional Score) | `interval_feedback_loop.py`, `mdr_phases/phase_render_and_dispatch.py` | Low — no DB schema change | **High** — BN legs switch from NIFTY's score to a BN-scoped score; could flip roll/harvest decisions | `test_139` (divergent scores: NIFTY bullish / BN bearish → BN CE leg must NOT inherit NIFTY's PROACTIVE_CALL_DEFENSE) | `ENABLE_BN_SCOPED_DIRECTIVES` env toggle (default on) so a bad calibration can be reverted without a code change |

---

## 5. Acceptance Criteria

1. **Zero Regression on NIFTY Pipelines:** all existing tests (137) pass unchanged; `underlying='NIFTY'` remains the default on all legacy queries and rows; NIFTY Table 4 / Section 6B / forecast ledger / directives are byte-identical when BN data is absent.
2. **B1/B2/B3 fixed and regression-tested:** BN + NIFTY forward-strike rows with identical `(created_date, target_expiry)` coexist; both evaluators select the realized spot per `underlying`.
3. **Visible Bank Nifty Parity:** reports surface Bank Nifty `M1/M2/M3` term-structure OI (Table 4B, no W0/W1), Bank Nifty `M2/M3` OI walls (Section 6B), a Bank Nifty overnight gap forecast + band, and a Bank Nifty-scoped Composite Directional Score line in the feedback section.
4. **Unit Tests (`test_137`–`test_139`):** verify BN Table 4B (`M1/M2/M3` only, no `W0`/`W1`), BN forward-strike persistence + PK coexistence + `spot_map` evaluation, BN overnight gap forecast generation + scoped morning reconciliation, and BN-scoped directional confluence driving BN `PROACTIVE_CALL_DEFENSE` / `PROACTIVE_PUT_DEFENSE`.
5. **Gates:** `python check_undefined_names.py` clean (repo root + `mdr_phases/`); full pytest suite green before each phase commit.