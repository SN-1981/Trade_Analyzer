# SuTrAna — Testing

## Test Suite
- Files: `tests/test_sutrana.py`, `tests/test_one_minute_report.py`, `tests/test_render_report.py`, `tests/test_settlement_safety.py`, `tests/test_exchange_specs.py`
- Run: `python -m pytest tests/ -q`
- Current (2026-12-10): **175 passed, 0 failed** (full suite, daemon running concurrently)

## Recent Coverage Additions (`test_39`–`test_62`)
| Test | Area |
|---|---|
| `test_39` | Target-achieved swings: Strong Hold Runner (`HOLD`) vs `TARGET_ACHIEVED_EXIT` |
| `test_40` | Bank Nifty OTM drift guard, single-wing roll, 45m/1-roll cooldown, 2-table consolidation |
| `test_41` | Missed-session overnight forecast guard (`count_trading_days > 2` → `EXPIRED_UNGRADED`) |
| `test_42` | `STOCK_FNO` expiry fallback fix & pre-breach `PARTIALLY_EXIT` |
| `test_43` | Deterministic ATR-Renko swing trend filter |
| `test_44` | Ichimoku `9/26/52` cloud, GARCH(1,1) vol clustering, Ridge/Huber Robust OLS |
| `test_45` | No-BSM-entry-on-quote-failure (`require_live_quote=True`), HTML banner & Acronym Glossary |
| `test_46` | Most Active Calls, Puts & Futures ranking across tracked F&O universe |
| `test_47` | Swing Portfolio & Multi-Factor Matrix `HOLD (WATCHLIST)` consistency |
| `test_48` | LLM `<think>`/truncation guard & top collapsible HTML commentary |
| `test_49` | `09:15` open calibration cap exclusion & loss-minimization bypass (`can_roll_wing`) |
| `test_50` | Autonomous self-healing closed-loop feedback (`2`-slice escalation & `1.30x` `width_scale`) |
| `test_51` | Options Table 2.1 & 2.2 `Entered At`, `15m Decay %`, `Trade Decay %`, `Expiry`, `🟢 NEW_ENTRY`, and `🔄 ROLLED_OUT` badges (clock-pinned deterministic fixture) |
| `test_52` | 2-Tier hard stop with Oversold/OI-Wall reversal guard (`REVERSAL_SUPPORT_HOLD` vs ITM Tier-2) |
| `test_53` | Term-Structure expiry overlay (`Desk Activity` strike labels, `15m/Day` & `Since-Trade` decay %, `Feedback Risk / Exit Callout`) |
| `test_54` | Forward Multi-Horizon Strike Forecast `Forecast / Entry Date`, `Breakeven Band`, & Desk/Feedback overlay |
| `test_55` | EMA bias clamp (`±25 pts`), `09:20+` open calibration deferral, realized dedup, & `|Δ|<=0.25` strike guard |
| `test_56` | `V-04/V-05`: Dated 1-Apr-2026 STT (`0.15%` rupee-rounded) & aggregate F&O + equity STCL/LTCG `TaxProfile` |
| `test_57` | `V-15/V-16`: `NO_DATA` spot/VIX providers & `adaptive_thresholds.vix_source` tracking |
| `test_58` | `V-06`: Bracketed IV solver `>=99.9%` round-trip accuracy & `n/a` display on `FALLBACK_VIX` |
| `test_59` | `TODO-P31`: Underlying-scoped `PutWall`/`CallWall` guard (NIFTY wall never holds BANKNIFTY roll) |
| `test_60` | `V-03/V-16`: BANKNIFTY last-Tuesday monthly expiry & `SEED`/`UNKNOWN` `adaptive_thresholds.vix_source` |
| `test_61` | `V-08..V-14`: Per-underlying deltas, IST DTE, `lots*lot_size`, GEX `lot_size`, VWAP proxy, pop std BB, rollover `NO_DATA` |
| `test_62` | `V-07, V-18..V-24`: Black-76 forward pricing, `n/a (n=0)`, max-pain docstring, gated bias, CI/Brier/skill, walk-forward, LLM model audit |

## Planned Kite v3 Integration Tests (`TODO-P20`–`P23`)
- Mocked `GET /instruments/NFO` CSV parser & `08:30 AM` daily cache hit/miss.
- Mocked `GET /instruments/historical/:token/:interval` feeding `compute_atr_chandelier_floor()`, `compute_renko_signal()`, and `compute_ichimoku_signal()`.
- Mocked `GET /quote` `depth` wide bid-ask spread rejection (`> 3%` spread blocks strangle entry).
- Rate-limit/timeout degradation test ensuring zero silent BSM entry and clean `STALE_BRIDGE_CACHE` / `WARN` behavior.

## Test Coverage
| Test | Area |
|------|------|
| test_01 | Holiday calendar integrity |
| test_02 | IST trading days counter |
| test_03 | Lot sizes & P&L math |
| test_04 | Push alert byte ceiling |
| test_05 | Portfolio baskets capacity |
| test_06 | Options first-class schema |
| test_07 | MCP failover & staleness honesty |
| test_08 | Top-10 baskets table generation |
| test_09 | LLM telemetry logging |
| test_10 | Inter-interval feedback loop |
| test_11 | Startup seeding & afterhours tape (KNOWN FAIL: bridge None outside market hours) |
| test_12 | Email trigger criteria |
| test_13 | Index pillars, tax, options directives |
| test_14 | Technical indicators engine |
| test_15 | Options Greeks engine |
| test_16 | Report table totals & bottom appendix |
| test_17 | Derivatives engine & surface |
| test_18 | Adaptive thresholds Fibonacci |
| test_19 | Forecast engine & closed-loop learning |
| test_20 | SQLite zero-loss migration |
| test_25 | Proactive roll triggers & realized ledger |
| test_26–test_101 | Live OI, expiry auto-settlement, forward forecast, `V-02..V-29`, `V-32..V-53`, live India VIX, VIX-enhanced forecast/strangle, Kite index OHLC, Bank Nifty OI/Futures, ENH-14, Phase 1C, Phase 1D, Phase 4, Phase 8 & ENH-16 WP-A..WP-H (`101/101` pass in temp DB) |
| test_102–test_107 | Scheduler symbols, stale-feed forecast withholding (`test_103`), CAS timetable labels (`test_104`), CAS-3/CAS-5 settlement mechanics (`test_105`), runner lock (`test_106`), `atomic_write_json` (`test_107`) |
| test_108 | Static undefined-name gate (`symtable`) — blocks `9638413`-class regressions |
| test_109–test_113 | WP-A IV wiring, startup backfill guard (attempt-once), WP-G baseline compare, WP-F weekly digest, evening legacy slots non-runnable |
| test_114–test_115 | Catalog E1 (snapshot-preferring close readers) & E2 (`volatility_context`/`macro_vix_regime` in `interval_kpis` JSON) |
| test_116 | Option B email-safe CSS inlining for PRIMARY one-minute body (vars → light palette, class rules → inline `style=`, `<style>`/font stripped, disk untouched, kill-switch) |
| test_117 | Scheduler resume guard: stale non-critical slices (>10m) skipped after OS suspend; critical tags never skipped |
| test_118 | Catalog E3 (RV post-close store gate) + E5 (WP-B regime event alerts: negative VRP/backwardation/extreme VIX pct, dedup) |
| test_119 | Catalog E7: ATM-IV percentile from `iv_snapshot` history (≥20 gate) + history reader |
| test_120 | Catalog E6: `chain_summary` history context (PCR percentile, max-pain migration, NO_DATA honesty) |
| test_121 | Catalog E4: WP-C distribution walk-forward (pinball/coverage/CI; champion gates; scorecard integration) |
| test_122 | Catalog E8: gated second-source backfill probe (disabled-by-default honesty, mocked reachability) |
| test_123 | Protocol: live-session wall-clock guard (09:15–15:45) for defense mutations — stale slices cannot roll/harvest |
| test_124 | Protocol: email subject carries the push `ACTION:` headline (distribute seam regression) |
| test_125 | Protocol: banner PRE-OPEN/POST-CLOSE honesty + feed-age/session-aware "Live Streamed Feed" label |
| test_126 | Protocol: LLM single-line logging (injected logger) + sparse 15-min heartbeat guard in scheduler |
| test_127 | Decay-verdict split (ENH-16 §7.4): measured-flat resets expansion streak, no-data holds it, genuine expansion increments; realized-loss widening unchanged |
| test_one_minute_report.py | ENH-16 §7.1 one-minute view: flag gating, shadow gen, PRIMARY body replacement + fallback, dashboard route, distribute regression |
| test_render_report.py | Sample-engine `parse/track/build` + CSP + first-interval `P=None` |
| test_settlement_safety.py | ENH-17/V-54–V-56 settlement safety, CAS rules-as-data (incl. `SNAPSHOT_CLOSE` from `daily_market_snapshot`) |

## Known Failure
- `test_11_startup_seeding_and_afterhours_tape`: `bridge is None` — Kite/MCP unavailable outside market hours. Not a code bug; expected behavior.
- Tests must be **live-DB-state isolated** (temp copies + fixture-owned counts): several tests copy `portfolio.db` while the daemon writes to it. See `test_05`/`test_20`/`test_36` isolation notes (2026-12-10) — asserting on live counts races live settlements.
'

## Planned Enhancement Tests (T‑E01 – T‑E11)

| ID | Area | Description |
|----|------|-------------|
| T‑E01 | Stale feed guard | No forecast emitted; `WITHHELD_STALE_DATA`; no actionable. ✅ **COMPLETE** |
| T‑E02 | Tax computation | `compute_fno_leg_costs` + `compute_fno_aggregate_tax`; tax = 31.2% × (gross − charges). ✅ **COMPLETE** |
| T‑E03 | Email size | Generated HTML email body < 100 KB after B‑02 CSS. ✅ **COMPLETE** |
| T‑E04 | Ridge/Huber OLS + quantiles | Champion beats baseline on ≥250 OOS days; band coverage ≈ nominal. ✅ **COMPLETE** |
| T‑E05 | Factor attribution diff | Top 3 factor Δpts displayed. ✅ **COMPLETE** |
| T‑E06 | Push alert payload ≤200 bytes | Assert `len(msg.encode()) ≤ 200`. ✅ **COMPLETE** |
| T‑E07 | Multi‑horizon coherence | Contradictory horizons → WARN. ✅ **COMPLETE** — `test_E07_multi_horizon_coherence`; provisional closing-price fallback (`test_E08b_provisional_closing_price_fallback`) & 15:45 idx renumber (`test_E08_timetable_has_1545`) |
| T‑E08 | Data health banner | Stale feed shows `DATA DEGRADED`, no forecast. |
| T‑E09 | Reliability table | `forecast_rolling_metrics` stats rendered. ✅ **COMPLETE** — `test_E09_reliability_table` |
| T‑E10 | Dashboard drill‑down | Filters work; export button functional. ✅ **COMPLETE** — Export JSON/CSV buttons, interval filter dropdown in `webapp_dashboard.html` |
| T‑E11 | Walk‑forward backtest | Runs nightly, stores results, reports last date. |

## Non‑Regression Test Gates

- Full suite: `python -m unittest discover -s tests -p "test_*.py"` must pass.
- `python -m py_compile` on all modified `.py` files.
- HTML email body `< 100_000` bytes.
- Stale feed → `WITHHELD_STALE_DATA`; no actionables.
- Determinism: identical `current_interval.json` and report for identical inputs.
- Schema safety: no SQLite schema change without migration + backward‑compat shim.


## SA-42 / SA-43 / SA-44 (Dec 2026) — Testing

- New golden test file: `tests/test_golden_viewmodel_consolidation.py` (4 tests, all passing).
- SA-43 import fallback covered by `tests/test_exchange_specs.py`.
- SA-44 outbox/retry idempotency in `mobile_desktop_runner.py:201-274`: **UNCOVERED** — `TESTING.md` line 121 claimed "covered by `tests/test_catchup_bounds.py`"; that file tests scheduler catchup/bridge budget/log handlers, NOT outbox/retry. Behavioral test missing.

| Test | Current Status | Type | Remediation Path |
|------|----------------|------|-----------------|
| **SA-43** (`test_29_forecast_ledger_pollution_guard`, line 1063-1098) | PASSING but **brittle** | Source-pin (`inspect.getsource(mdr)` asserts `is_overnight_prod` in `mdr_phases/phase_forecasts_and_paper_horizons.py`) | Replace with **behavioral test**: run `--test` interval on temp DB, assert `forecast_ledger` row count unchanged; drop `inspect.getsource` |
| **SA-44** (outbox/retry idempotency in `mobile_desktop_runner.py:201-274`) | **UNCOVERED** — `TESTING.md` line 121 claims "covered by `tests/test_catchup_bounds.py`" but that file tests scheduler catchup/bridge budget/log handlers, NOT outbox/retry | Missing | Add behavioral test: temp `STATE_DIR`, call `_run_interval_with_outbox` with failing `dispatch_fn`, verify `outbox_YYYY-MM-DD.json` records `PENDING`→`RETRYABLE_FAILURE`→`PERMANENT_FAILURE` after 3 attempts; verify `SENT` on success; verify idempotency skip on replay |
