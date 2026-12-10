# SuTrAna Monthly Review Checklist (ENH-16 WP-H)

Run this checklist at the end of each calendar month before changing any risk budgets, model flags, or promotion settings.

**Companion:** [`DATA_ANALYSIS_CATALOG.md`](DATA_ANALYSIS_CATALOG.md) — which analysis reads which WP-A table, at what cadence, surfacing where; enhancement backlog E1–E8.

## 1. Data Foundation & Feed Health (WP-A)
- [ ] `daily_market_snapshot` valid-row count reviewed against the accumulation path (Bhavcopy caps at ~246; `meets_750_row_slo` flips only after ~2 years of daily capture — see catalog §1). Track the count trend, not just the boolean.
- [ ] Last 30 trading days missing-gap rate (`pct_missing_30d`) is `< 5%`.
- [ ] `iv_snapshot`, `chain_summary`, and `realized_vol_daily` are current as of the latest trading date.
- [ ] Zero fabricated rows in any snapshot or report during feed outages (`MISSING_GAP` / `NO DATA` only).

## 2. Volatility & Risk Calibration (WP-B / WP-D)
- [ ] VIX regime uses 252-day percentile (`regime_basis == "VIX_PERCENTILE_252D"`).
- [ ] Active book stress losses at `Spot ±2%` and Tier-1/Tier-2 stops remain within configured capital risk budget.
- [ ] Margin figures come from broker/leg margin (or show `n/a`), with no hardcoded per-lot margin assumptions.

## 3. Distribution Forecast Champion-Challenger (WP-C)
- [ ] Out-of-sample evaluation window has `n_oos >= 250` real trading days.
- [ ] Stated 90% prediction band coverage over the last 120 days is within `±3.0%` of `90.0%`.
- [ ] A challenger model is promoted (`learning_enabled == True`) **only if** paired pinball loss vs `vix_implied` baseline has a 95% CI strictly below `0`.
- [ ] If no model beats baseline, headline stays `vix_implied` / `NO_MODEL_BEATS_BASELINE`.

## 4. Horizon Book & Trade Ledger (WP-F / WP-G / V-47..V-49)
- [ ] Closed paper trades (`n >= 30` per horizon & underlying), Wilson lower bound > 80% baseline, positive expectancy, and tail check verified before `promotion_ready`.
- [ ] `ENABLE_AUTO_PROMOTION` remains `false` unless explicitly approved after review.
- [ ] Stored `decision_log` records replay cleanly against the month's `daily_market_snapshot` and `options_realized_trades`.
