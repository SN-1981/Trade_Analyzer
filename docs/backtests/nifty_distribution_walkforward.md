# Nifty 50 Distribution Walk-Forward Backtest Report (ENH-16 WP-C)

> **Run Type:** `SYNTHETIC SMOKE TEST (NOT REAL NIFTY MARKET DATA)` until `daily_market_snapshot` is populated with `>= 250` real Bhavcopy OHLC + VIX rows.
> **Data Source:** Synthetic GARCH-like series (`seed=42`, `786` bars, `n_oos=756`) used for causal pipeline verification; real-data runs must pass `daily_bars` from WP-A `daily_market_snapshot`.
> **Models Evaluated:** `vix_implied` (baseline), `ewma`, `har_rv`, `garch_11`, `blend_iv_rv`, `gap_challenger`.
> **Quantiles:** `(q05, q25, q50, q75, q95)` for 1-day close-to-close Nifty move.

## Champion-Challenger Rule
A challenger becomes the headline forecast **only if**:
1. `n_oos >= 250` out-of-sample days on real data (`synthetic=False`),
2. Paired mean pinball loss difference vs `vix_implied` has a 95% confidence interval strictly below `0.0`, AND
3. 90% interval coverage (`[q05, q95]`) is within `±3.0` percentage points of `90.0%`.

## Outcome
- **Current Outcome:** `NO_MODEL_BEATS_BASELINE` (`headline_allowed = False`, `learning_enabled = False`).
- **Interpretation:** Until 250+ real `daily_market_snapshot` days are backfilled via `fetch_multi_year_market_bars()` and evaluated, `vix_implied` remains the sole baseline and no directional/challenger model is promoted.
