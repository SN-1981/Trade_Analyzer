# SYNTHETIC SMOKE TEST — Walk-Forward Backtest (NOT Real NIFTY 50 Data)

> **Warning (`V-23` / `V-50`):** This file records a **synthetic smoke test**, **not** an empirical NIFTY 50 market backtest. A real 3–5 year NIFTY 50 backtest requires real `daily_bars` (`run_historical_walkforward_backtest(daily_bars=...)`).

- **Run Type:** `SYNTHETIC_SMOKE_TEST`
- **Data Source:** Synthetic GARCH-like random series (`seed=42`, built-in `+0.02%` daily drift — **not** NSE/NIFTY 50 data)
- **Date Range:** `N/A` (726 synthetic out-of-sample bars; `3` synthetic years)
- **Smoke Test Hit Rate (includes flat days under pre-V-51 definition):** 56.75% (Wilson 95% CI: [53.1%, 60.3%])
- **Model MAE:** 106.31 pts | **Naive MAE:** 106.0 pts | **Skill Score:** -0.0029 *(no better than predicting zero)*
- **Brier Score:** 0.25 | **Pinball Loss:** 35.11 | **Interval Coverage:** 88.57%
