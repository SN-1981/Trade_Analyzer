# SuTrAna — Forecasting Enhancement Analysis: Cycle / Time-Based Methods (2026-11-25)


## Executive Summary
Current deterministic engine: GIFT spread, basis, macro, heavyweights, futures, VWAP, PCR, IV skew + OLS, Bayesian bias, quantile bands.


## Method Analyses & Verdicts
### 1. Hurst's Time Cycle — Verdict: ADOPT LATER (band adjuster, regime persistence)
- Basis: Hurst exponent (R/S), fractal market hypothesis.
- Deterministic: R/S regression.
- Role: band_width_factor via persistence regime.
- Gap horizon mismatch: low marginal value for overnight gap.
### 2. Lunar Cycle — Verdict: SKIP
- Basis: synodic month phase (29.53d), vol/dir modulation.
- Deterministic: astronomical phase calc.
- Verdict rationale: negligible effect size (~5-10 pts vs 100+ noise), no causal mechanism.
### 3. FLD Indicator — Verdict: ADOPT LATER (09:15 AM opening bias, fade vs go)
- Basis: Williams fractals, FLD regression.
- Deterministic: fractal detection + polyfit.
- Gap magnitude low value; post-gap bias utility medium.
### 4. Pring Special K — Verdict: ADOPT LATER (positional/multi-day regime, via feedback loop)
- Basis: weighted sum of ROCs (252/126/63/21 days).
- Deterministic: ROC sums + weights.
- Horizon mismatch (months vs hours); better as composite regime signal.
### 5. Gann Square of 9 — Verdict: ADOPT NOW (strike selection / band anchoring / magnet levels)
- Basis: price-time squaring, cardinal angles, rings.
- Deterministic: geometric math.
- Workflow-aligned value: nearest resistance/support for strangle strike guidance (sell call >= resistance, sell put <= support).


## Final Recommendation Matrix
| Method | Verdict | Primary Role | Gap Horizon Match | Implementation Effort | Risk |
|--------|---------|--------------|--------------------|----------------------|------|
| Hurst | ADOPT LATER | Band width adjuster | Low | Medium | Low |
| Lunar | SKIP | - | None | Trivial | High |
| FLD | ADOPT LATER | 09:15 AM opening bias | Low | Medium | Low |
| Pring K | ADOPT LATER | Multi-day regime | Low | Low | Low |
| Gann 9 | ADOPT NOW | Strike selection/anchoring | High (strikes) | Low | Medium |


## Implementation Roadmap
- Phase 1 (Week 1): **COMPLETE** — Gann Square of 9 integration (`forecast_engine.py`, `execute_0845pm_analysis.py`, `report_html_renderer.py`; `GannSquare9` class, `gann_reference_price`, `gann_rings_out`, `gann_tolerance_pct`, `gann_*` output fields, `gap_modifier_from_gann`, bounded +-8 pts proximity guard preserving core VWAP/OI/Macro weights undiluted).
- Phase 2 (Weeks 2-3): **COMPLETE** — Hurst + FLD via `cycle_regime_analyzer.py` (`CycleRegimeAnalyzer`, `compute_hurst_exponent`, `compute_fld_indicator`; `band_width_factor` 0.90x–1.10x and `fld_opening_bias` integrated into `forecast_engine.py` and `mobile_desktop_runner.py` with zero dilution to `predicted_gap_pts` or VWAP/OI/RSI/BB).
- Phase 3 (Month 2): **COMPLETE** — Pring Special K via `interval_feedback_loop.py` (`compute_pring_special_k`, `mobile_desktop_runner.py` historical close series feed, rendered in Adaptive Desk Feedback section).
- Phase 4: Lunar — **SKIPPED** (decided).
- Phase 5 (Week 4 — 2026-11-25): **COMPLETE** — Five data-quality and model-activation improvements:
  - ENH-05: Fix forecast ledger pollution (`is_overnight_prod` guard) & `prev_close` reconstruction from DB (`get_snapshot_close_for_date`).
  - ENH-06: Wire live GIFT Nifty via NSE cmmkt MCP (`query_nse_gift_nifty_mcp`) + source `macro_shifts` from `mcp_live_feed.json` (not hardcoded).
  - ENH-07: Seed 6-month NIFTY 50 daily closes from bhavcopy MCP `get_index_history` (`query_nse_index_history`) → unlock Hurst/Pring with 60–120 bars.
  - ENH-08: Context-aware Gann Square of 9 — suppress resistance/support fade when `FLD_BULLISH_GO` + bullish VWAP (or `FLD_BEARISH_GO` + bearish VWAP) align.
  - ENH-09: Activate walk-forward OLS regression (`estimate_coefficients_from_history`) once 5+ clean eval pairs exist + audit row + Pring K HTML badge.


## Testing Checklist
- [x] Unit Gann levels: `GannSquare9.key_levels_from_reference(18800, 3)` (`test_27_gann_square9_and_pring_special_k`).
- [x] Unit Gann nearest: `GannSquare9.nearest_gann_levels(25144, 18800)`.
- [x] Unit Gann modifier: `GannSquare9.gap_modifier_from_gann(state, +100)`.
- [x] Integration forecast output includes `gann_*` fields; predicted gap bounded near S/R without diluting VWAP/HW/Futures/PCR.
- [x] Report rendering: Gann section in `render_markdown_forecast_audit`, `execute_0845pm_analysis.py`, and `report_html_renderer.py`, plus Pring Special K in `interval_feedback_loop.py`.

---

## Renko & Elliott Wave Evaluation (2026-12-01)
*Git history check (`git log -S "renko"` / `git log -S "elliot"` across `7b7bac7..6b79a51`): neither Renko nor Elliott Wave was ever committed in this repository; all existing indicators (RSI, VWAP, BB, Heikin-Ashi, Greeks, Fibonacci, Gann Sq9, Hurst, FLD, Pring K) remain intact.*

| Method | Verdict | Primary Role | Gap Forecast Impact | Accuracy Risk |
|---|---|---|---|---|
| **Renko Bricks** (`0.5 × ATR_14`) | **ADOPT AS ADDITIVE SWING FILTER** | Noise-filtered swing trend confirmation (`2+` reversal bricks for early trim; green bricks for `RUNNER_HOLD`) | **None** (do not inject into `ForecastEngine.predicted_gap_pts`) | **Low** (deterministic `O(N)` price-step bricks) |
| **Elliott Wave** (5-Wave / ABC Counter) | **SKIP FULL COUNTER** (Use ZigZag HH/LL + existing Fibonacci/Gann/FLD) | Multi-swing structure | **Negative if forced** (repainting wave counts flip `1–5` vs `A–B–C`) | **High** (subjective/non-unique ZigZag labeling) |
| **Ichimoku Kinko Hyo** (`9/26/52` Cloud) | **ADOPT LATER (Swing Cloud Filter)** | Multi-week swing regime (`Spot > Kumo` = runner hold; `Spot < Kumo` = early exit) | **None** (keep out of `ForecastEngine.predicted_gap_pts`) | **Low** (deterministic rolling midpoints) |
| **Time-Series: Ridge/Huber OLS + GARCH(1,1)** | **RECOMMENDED NEXT** | Robust small-$N$ regression & asymmetric vol clustering for quantile bands / strangle sizing | **High** (reduces outlier sensitivity in OLS & EWMA $\sigma$) | **Low** (pure `numpy`/scipy) |
| **Time-Series: ARIMA / LSTM** | **SKIP** | Autoregressive lag modeling | **Low/Negative** (overnight gaps driven by exogenous GIFT/macro, not AR lags) | **Medium** (overfitting at $N < 100$) |
