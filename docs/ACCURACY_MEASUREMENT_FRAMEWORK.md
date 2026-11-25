# SuTrAna — Forecast Accuracy Measurement Framework (2026-11-25)

## Objective
Quantify % forecasting accuracy improvement from each enhancement; link to continuous feedback loop learning.

## Baseline Metrics (current engine, test_19 passing)
- Composite Success Score (CSS %) = 0.5*directional_hit + 0.5*amplitude_accuracy_pct
- Directional Hit Rate
- Amplitude Accuracy % = max(0, (1 - abs_error/(2*benchmark_sigma))*100)
- Mean Absolute Error (MAE) in pts

## Measurement Method (walk-forward backtest)
1. Split historical realized-forecast pairs into train/test by date.
2. Fit baseline coefficients (walk-forward OLS) on train; predict gap on test.
3. Apply enhancement (e.g., Gann gap_modifier, Bayesian bias update, quantile bands) on same train/test split.
4. Compare: ΔCSS, Δdirectional_hit%, ΔMAE, Δband_coverage (realized within band).
5. Report as % uplift = (enhanced - baseline)/baseline * 100.

## Expected Accuracy Impact by Enhancement (estimated, requires backtest to confirm)
| Enhancement | Primary Metric Affected | Expected Direction | Basis | Confidence |
|---|---|---|---|---|
| Walk-forward OLS | Amplitude Accuracy %, CSS | +5–15% CSS | Data-driven weights vs hand-tuned | Medium |
| Bayesian bias update | Directional Hit Rate | +3–8% hit rate | Adaptive bias correction per regime | Medium |
| Quantile bands | Band coverage accuracy | Better calibrated coverage | Empirical percentiles vs fixed 1.96σ | Medium |
| Gann Square of 9 | Strike-win rate (theta capture), not gap magnitude | +10–25% strike-pin accuracy | Geometric S/R aligned with strike grids | Low-Medium |
| Hurst / FLD / Pring K | Multi-day regime filter | regime alignment | Horizon mismatch for overnight gap | Low |

## Continuous Feedback Loop Integration
Each enhancement feeds the closed loop at a specific stage:
1. Walk-forward OLS → updates coefficient weights each cycle; fed back via `estimate_coefficients_from_history`.
2. Bayesian bias update → `mu_err(t+1)` replaced with conjugate posterior; stored as `new_bias_offset`, reused as `rolling_bias_offset` next forecast.
3. EWMA sigma (`update_residual_sigma`) → benchmark_sigma in amplitude accuracy adapts to regime volatility.
4. Quantile bands → empirical `sigma_estimated` replaces fixed DEFAULT_SIGMA for band width.
5. Gann gap_modifier → scales `predicted_gap` before band estimation; error flows back into residuals → sigma/bias updates.
6. Composite regime (Phase U) → `current_bias_offset` and CSS feed rolling metrics → audit table.

## Accuracy Threshold for Acceptance
An enhancement is accepted only if backtest shows:
- ΔCSS >= +2% AND
- No degradation in Directional Hit Rate > -2% AND
- Band coverage within +/-5% of nominal 95%.

## Backtest Schedule
- Run nightly on `tests/test_sutrana.py` baseline + any new backtest fixture.
- Re-run after any enhancement closure before marking AUDITED.
