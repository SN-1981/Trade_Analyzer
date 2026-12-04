# SuTrAna — Sunil's Trade Analyzer

## Overview
Automated Nifty & Bank Nifty trading analysis engine with closed-loop forecasting, options strangle management, and 6-section institutional reports.

## Tech Stack
- Python 3.10+, numpy, pandas
- SQLite (WAL mode) portfolio persistence
- Kite Remote MCP (`option_chain` + `quote`, strict read-only) + NSE CM-Market / Bhavcopy MCP + HTTP fallback
- LLM commentary waterfall (Google Gemini Direct / OpenRouter)
- HTML email reports (self-contained, dark/light safe)

## Project Layout
- `forecast_engine.py` — Overnight gap prediction, Bayesian bias, EWMA sigma, Gann Square of 9, walk-forward OLS
- `cycle_regime_analyzer.py` — Hurst exponent, FLD trend bias, Pring K-cycle regime
- `trading_automation_engine.py` — Core engine, report assembler, flexible swing & expiry-day reporting
- `mobile_desktop_runner.py` — Scheduler, dashboard HTTP, MCP bridge (90m stale refresh), pre-open & expiry guards
- `interval_feedback_loop.py` — Inter-interval adaptive learning & OI squeeze directives
- `derivatives_engine.py` — Live OI matrix, futures buildup, heavyweights confluence
- `technical_indicators.py` — RSI, Bollinger, Heikin-Ashi, VWAP
- `options_greeks.py` — Black-Scholes Greeks, IV, gamma risk
- `rollover_transition_analyzer.py` — Term structure, PCR, carry
- `report_html_renderer.py` — Markdown → HTML email & intelligence banner
- `portfolio_manager.py` — SQLite book, expiry auto-settlement (`EXPIRED_SETTLED`), realized trades ledger
- `tests/test_sutrana.py` — 73 unit tests
- `adr/` & `docs/` — Architecture Decision Records (`ADR-001`, `ADR-002`), [ARCHITECTURE_HLD.md](file:///c:/Users/sunil/OneDrive/trade-analysis/latest/docs/ARCHITECTURE_HLD.md), [STRATEGY_AND_LLD.md](file:///c:/Users/sunil/OneDrive/trade-analysis/latest/docs/STRATEGY_AND_LLD.md), & implementation plans

## Status
- Phases A–U & ENH-01..ENH-09 + TODO-P7..P19, P24–P31 + Phase 1B (`V-02`, `V-44..V-46`) + Phase 2 (`V-34`, `V-37`, `V-38`, `V-43`) + Phase 3 (`V-32`, `V-33`) + Phase 4 (`V-04/V-05`) + Phase 5 (`V-20..V-23`) + Phase 6 (`V-35`, `V-36`, `V-39`) + Phase 7 (`V-40..V-42`): COMPLETE (**73/73 unit tests passing**; `pytest` `test_exchange_specs.py` runs in CI)
- Live Kite Option Chain OI (`ATM ± 8`), live PCR/Max Pain, and Call Unwinding alerts: Active
- Stock-Specific F&O Futures Derivatives (`STOCK_FNO` basis, CoC %, OI delta for all F&O stocks): Active
- Forward Multi-Horizon Strike Forecast (`WK1`/`WK2`/`M1`), `M2/M3` Institutional OI Walls, & Closed-Loop Containment Learning: Active
- Expiry-day options callout (`15:00 PM`) & auto-settlement (`≥ 15:15 PM`): Active
- Flexible Swing Equities (no 10-stock cap; `4–6w` primary / `8–12w` max horizon): Active
- Android/Chaquopy & Modularization blueprints: `docs/ADR-001-IMPLEMENTATION-PLAN.md`, `docs/ADR-002-IMPLEMENTATION-PLAN.md`
