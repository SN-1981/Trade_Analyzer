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
- `tests/test_sutrana.py` — 101 unit tests
- `adr/` & `docs/` — Architecture Decision Records (`ADR-001`, `ADR-002`), [ARCHITECTURE_HLD.md](file:///c:/Users/sunil/OneDrive/trade-analysis/latest/docs/ARCHITECTURE_HLD.md), [STRATEGY_AND_LLD.md](file:///c:/Users/sunil/OneDrive/trade-analysis/latest/docs/STRATEGY_AND_LLD.md), & implementation plans

## Status
- Phases A–U & ENH-01..ENH-14 + ENH-16 WP-A..WP-H complete (Data Foundation, Volatility Analytics, Black-76 Risk Engine, Action-First 3-Tier Reporting, Distribution Shadow Models, Governance Scorecard, Trade Ledger/Weekly Digest, & Horizon Baseline/Risk-Budget Sizing) + Phase 1C (`V-47`, `V-48`, `V-49`, `V-52`, `V-44`) + Phase 1D (`V-50`, `V-51`, `V-23`) + Phase 4 (`V-05`, `V-35`, `V-43`) + Phase 8 (`V-27`, `V-28`, `V-53`) + TODO-P7..P19, P24–P31 + Phases 1B–7 (`V-02..V-26`, `V-29..V-46`): **101/101 unit tests passing** (`pytest` `test_exchange_specs.py` runs in CI)
- Live Kite Option Chain OI (`ATM ± 8`), live PCR/Max Pain, and Call Unwinding alerts: Active
- Stock-Specific F&O Futures Derivatives (`STOCK_FNO` basis, CoC %, OI delta for all F&O stocks): Active
- Forward Multi-Horizon Strike Forecast (`WK1`/`WK2`/`M1`), `M2/M3` Institutional OI Walls, & Closed-Loop Containment Learning: Active
- Expiry-day options callout (`15:00 PM`) & auto-settlement (`≥ 15:15 PM`): Active
- Flexible Swing Equities (no 10-stock cap; `4–6w` primary / `8–12w` max horizon): Active
- Android/Chaquopy & Modularization blueprints: `docs/ADR-001-IMPLEMENTATION-PLAN.md`, `docs/ADR-002-IMPLEMENTATION-PLAN.md`

## SA-42 / SA-43 / SA-44 (Dec 2026) — Completed
- **SA-42:** One-minute report consolidated on the typed ViewModel (`report_view_model.build_view_model()`); golden tests in `tests/test_golden_viewmodel_consolidation.py` (VM numeric override, empty/zero fall-through, no-VM markdown path, VM flash override).
- **SA-43:** `report_view_model.py` imports roll thresholds from `exchange_specs` with `ImportError` fallback (defaults 125.0 / 350.0).
- **SA-44:** Idempotent outbox + retry (`outbox_YYYY-MM-DD.json`, state `PENDING`/`SENT`/`RETRYABLE_FAILURE`/`PERMANENT_FAILURE`).
- **Shell integration:** two-stage ingestion (T−60s pre-warm handshake + T=0 JIT atomic bridge tick inside `run_interval()`).
