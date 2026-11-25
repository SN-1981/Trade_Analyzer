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
- Phase 1 (Week 1): Gann Square of 9 integration (forecast_engine.py + execute_0845pm_analysis.py; add gann_reference_price, gann_rings_out, gann_tolerance_pct, gann_* output fields, GannSquare9 class, gap_modifier_from_gann).
- Phase 2 (Weeks 2–3): Hurst + FLD via new cycle_regime_analyzer.py module; band adjuster / opening bias.
- Phase 3 (Month 2): Pring Special K via interval_feedback_loop.py composite regime.
- Phase 4: Lunar — skip (decided).


## Testing Checklist
- Unit Gann levels: GannSquare9.key_levels_from_reference(18800, 3).
- Unit Gann nearest: GannSquare9.nearest_gann_levels(25144, 18800).
- Unit Gann modifier: GannSquare9.gap_modifier_from_gann(state, +100).
- Integration forecast output includes gann_* fields; predicted_gap adjusted near S/R.
- Report rendering: Gann section in execute_0845pm report.
