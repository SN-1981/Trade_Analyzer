# Data Analysis Catalog — WP-A Tables × Analyses × Cadence × Surfaces

**Status:** Reference (2026-12-10). Companion to [`ENH-16-ANALYSIS-FORECAST-REPORTING-PLAN.md`](ENH-16-ANALYSIS-FORECAST-REPORTING-PLAN.md) §7.2/§7.3.
**Scope:** the four ENH-16 WP-A tables in `portfolio.db` (gitignored) and every analysis that reads them — what runs **today**, how often, **where** it surfaces, and what enhancement each dataset enables next. "Today" means verified in code (`mobile_desktop_runner.py` lines cited; re-verify before citing).

## 1. The datasets

| Table | Grain | Columns (key) | Writer | Cadence written |
|---|---|---|---|---|
| `daily_market_snapshot` | 1 row / trading day (`trading_date` PK) | Nifty + BankNifty O/H/L/C, India VIX, `source` (`LIVE_MCP`/`BHAVCOPY_MCP`/`MISSING_GAP`) | `_run_phase_oi_and_snapshot` (every interval, upsert) + startup backfill | every 15-min tick (same day overwritten) |
| `iv_snapshot` | 1 row / interval / underlying / expiry | ATM IV, 25Δ put/call IV, forward, horizon tag (W0/M1…), source | B1 wiring in `_run_phase_oi_and_snapshot` from live book Greeks | every interval |
| `chain_summary` | 1 row / interval / underlying / expiry | PCR-OI, PCR-vol, max pain, call/put walls, net GEX (₹cr) | `_run_phase_oi_and_snapshot` | every interval (chain available) |
| `realized_vol_daily` | 1 row / day / underlying (PK) | `rv_10d`, `rv_20d`, `garman_klass_20d`, `parkinson_20d` | `compute_and_store_realized_vol_daily()` in OI phase | every interval (same day overwritten) |

Backfill reality (2026-12-10): Bhavcopy MCP `get_index_history` caps at ~12 months (~246 bars) regardless of `months`. Store holds 246 valid rows (one year) and grows +1/trading-day via live capture. The 750-row SLO is therefore a multi-year accumulation target, not a fetch target (attempt-once marker, `FORCE_WP_A_BACKFILL=true` to retry).

## 2. Analyses running today (verified wiring)

| # | Analysis | Function | Inputs | Cadence | Surfaces |
|---|---|---|---|---|---|
| A1 | Realized vol suite (10d/20d close-to-close, Garman-Klass 20d, Parkinson 20d) | `compute_and_store_realized_vol_daily()` `portfolio_manager.py:3271` | last 25 daily bars | every interval | `realized_vol_daily` table → A2 |
| A2 | Volatility context: VIX rank/percentile (252d), VRP 10d/20d + regime, term slope (W0 vs M1/M2), 25Δ skew, expected move | `compute_volatility_context()` `derivatives_engine.py:331`, called `mobile_desktop_runner.py:3243` | `_vix_hist` (252d from `daily_market_snapshot`), latest `iv_snapshot` ×10, latest RV row | every interval | Report Tier-2 §4 *Volatility Context* + appendix block (`assemble_report(volatility_context=…)`, runner:2821); email-subject VIX percentile via A3 |
| A3 | Macro VIX regime → strangle width multiplier | `evaluate_macro_regime()` `derivatives_engine.py:414`, called runner:3255 | live VIX + `_vix_hist` (≥20 pts → percentile regime replaces static 16.5 rule) | every interval | Telemetry `MACRO_VIX_REGIME`; `effective_width_scale` (0.85–1.50×) drives roll strike selection in `_run_phase_options_defense_and_rolls` |
| A4 | Data Health SLOs | `compute_data_health_slos()` `portfolio_manager.py:3354`, called runner:2820 | all 4 tables (valid rows, last-30d missing %, latest timestamps) | every interval (report assembly) | Report *Data Health & Execution Guard* banner; monthly checklist (`docs/MONTHLY_REVIEW_CHECKLIST.md`) |
| A5 | Settlement fallback close lookup | `get_snapshot_close_for_date()` `portfolio_manager.py` (E1 ✅ 2026-12-10: prefers `daily_market_snapshot`, falls back to `derivatives_snapshot`) | per-date close | on expiry settlement + morning forecast reconciliation | `settle_expiring_options()` provisional/final booking (already snapshot-based internally) |
| A6 | Historical closes for feedback/forecast | `get_historical_nifty_closes(limit=180)` `portfolio_manager.py` (E1 ✅: merge-by-date, snapshot wins), topped up from Bhavcopy `query_nse_index_history` when <60 | runner:3194–3206 | every interval | `close_series` → Hurst/FLD + Pring-K in feedback loop; overnight gap forecast `close_series` |

> E1 correction (2026-12-10): settlement's internal price resolution already read `daily_market_snapshot` (`SNAPSHOT_CLOSE`/`CLOSING_PRICE_PROVISIONAL` paths in `_price_for`); E1 closed the remaining two public readers (A5/A6 above).

## 3. Cadence map (what runs when)

| Cadence | Analyses | Trigger |
|---|---|---|
| Every interval (15-min ticks, 09:02–15:45) | A1 (recompute same-day row), A2, A3, A4 (via report assembly), daily/IV/chain writes | `_run_phase_derivatives_and_feedback` + `_run_phase_oi_and_snapshot` |
| Milestone emails only (13/day) | A2/A4 rendered; VIX percentile in subject | `EMAIL_SCHEDULE` via `_run_phase_distribute` |
| 08:45 PM | A2 with fresh GIFT/macro context; forecast bands scaled by VIX | overnight milestone |
| Friday 20:45 | WP-F weekly digest (ledger + metrics; *not* WP-A tables) | `_run_phase_distribute` |
| Monthly (operator) | SLO review: valid rows, 30d missing %, table freshness | `docs/MONTHLY_REVIEW_CHECKLIST.md` |
| Startup (once) | Backfill if <750 valid rows (attempt-once marker) | `main()` |

Design note: interval cadence is **correct for display/width decisions** (A2/A3 must react to live VIX) but **wasteful for pure-history stats** — A1 recomputes identical RV rows ~30×/day; only the final row matters. Cheap today (25-row SQL), listed in §4.

## 4. Enhancement opportunities (ranked)

### E1 — Wire `daily_market_snapshot` into A5/A6 readers (S) ✅ DONE 2026-12-10 (`ef2be08`, `test_114`)
`get_historical_nifty_closes()` and `get_snapshot_close_for_date()` read `derivatives_snapshot` (one possibly-stale tick per day from *live runs only* — 5 days of history existed on 10-Dec) while `daily_market_snapshot` now holds 246 authoritative OHLC closes.
- **Change:** prefer `daily_market_snapshot.nifty_close` (source ≠ `MISSING_GAP`), fall back to `derivatives_snapshot`.
- **Win:** Hurst/Pring/forecast close_series and settlement's provisional close become correct on day one, including after weekends/restarts; forecast evaluation stops depending on whether the daemon happened to run that day.
- **Risk:** low — read-path swap with fallback; cover with `test_settlement_safety`-style fixture.

### E2 — `volatility_context` into `interval_kpis` JSON (S) ✅ DONE 2026-12-10 (`ef2be08`, `test_115`)
A2 output never enters `interval_kpis` (verified absent from the dict at runner:2933+), so the one-minute view and dashboard JSON cannot show VIX-percentile/VRP/term-slope/skew/expected-move as structured fields — only the markdown block carries them.
- **Change:** add `"volatility_context": volatility_context` (+ `macro_vix_regime`) to `interval_kpis`; surface in one-minute hero/context grid and dashboard.
- **Win:** PRIMARY emails and dashboard show the WP-B story without HTML scraping; enables E5 alerting on structured fields.

### E3 — RV cadence: compute once post-close (S)
A1 fires every interval but the row only changes after 15:30. Move the *store* to the 15:30/16:30 milestones (keep in-memory compute if a consumer needs intraday RV — today only A2 consumes it, at interval cadence, using the latest stored row).
- **Win:** removes ~30 identical upserts/day; `realized_vol_daily` history becomes one clean row/day with no intraday churn in `updated_at`.
- **Risk:** A2's intraday RV goes stale by ≤1 day — acceptable (RV is a daily statistic); note in §2 if changed.

### E4 — WP-C distribution forecast on real bars (M, gate ≈254 rows)
`forecast_move_quantiles()` exists (`forecast_engine.py`) with **zero runner call sites**; the walk-forward harness was removed in Group-A, and `docs/backtests/nifty_distribution_walkforward.md` still says "SYNTHETIC SMOKE TEST until ≥250 real rows". At 246 rows + ~4 trading days we cross that gate.
- **Change:** restore a *minimal* real-data walk-forward (or nightly job) over `daily_market_snapshot`: VIX-implied baseline vs EWMA/HAR-RV/GARCH/blend; pinball loss + coverage per model; champion only per WP-C rule (≥250 OOS days, CI excludes zero, coverage ±3pts).
- **Surfaces:** 08:45 PM forecast appendix (quantile band beside the point forecast), governance scorecard `learning_enabled`.
- **Honest expectation:** likely outcome is "no model beats baseline" — that is a *result*, and WP-H already encodes it.

### E5 — Event alerts from WP-B regimes (S, unblocked by E2 ✅)
New `evaluate_event_alerts` rules on structured fields: VRP20 crosses below 0 (`NEGATIVE_VRP_CAUTION`), term slope < −0.5 (`BACKWARDATION_INVERSION`), VIX percentile ≥ 90 or ≤ 10. Today these exist only as report text.
- **Cadence:** every interval evaluation (already the alert cadence); surfaces: push + email `[WARN]` fold-in (now actually delivered post-`01cfdb2`).

### E6 — `chain_summary` history analysis (M)
Written every interval, read by **nothing** live (`get_chain_summaries` was deleted as dead in Group-A/B2 — the writer remains). The table is accumulating a per-interval PCR/max-pain/wall/GEX time-series nobody queries.
- **Options:** (a) intraday regime features — PCR percentile vs its own history, max-pain migration, call-wall distance in σ; (b) EOD summary row in the 16:30 report; (c) decide to stop writing if unused after E6 review.
- **First step:** restore a read helper + percentile computation in `compute_volatility_context`-style block; surface at 16:30 milestone only (avoid interval noise).

### E7 — IV percentile from `iv_snapshot` history (S/M)
A2 uses VIX-history percentile; the `iv_snapshot` table now accumulates per-interval ATM IV from 10-Dec onward, enabling a true **ATM-IV percentile per horizon** (WP-B's original wording) once ~60 intervals exist (~3 trading days), and IV-vs-VIX basis tracking.
- **Surfaces:** volatility-context block (`IV Pct (W0)` beside `VIX Pct`), width multiplier could key off IV percentile instead of VIX percentile.

### E8 — Backfill ceiling: second source for years 2–3 (M, optional)
NSE bhavcopy daily files (CM equity-derivatives archives) via direct HTTPS would lift the 12-month cap toward the original 3-year/750-row SLO. Only worth it if E4 needs >250 OOS days sooner than daily capture allows (~2 years). Defer unless E4 justifies it.

## 5. Non-goals / honesty rules (unchanged)

- Missing days stay `MISSING_GAP`/NULL — never interpolated (A4 counts them; that visibility is the point).
- Percentile/regime outputs are **descriptive**, shown with sample size; they never auto-change sizing beyond the existing clamped width multiplier (A3) without a WP-G-style gate.
- Any new surface must degrade to `n/a (NO_DATA)` with <20 history points, matching A2/A3 behaviour.

## 6. Verification for this catalog

- Reader/writer call sites re-grepped 2026-12-10 (`daily_market_snapshot`, `realized_vol_daily`, `iv_snapshot`, `chain_summary`, `compute_volatility_context`, `compute_data_health_slos`).
- ⚠ items (A5/A6 source tables) confirmed in `portfolio_manager.py` source.
- Row counts read live from `portfolio.db` (read-only): 246 valid rows, range 2025-12-10 → 2026-12-10.
