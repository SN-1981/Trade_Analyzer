# SuTrAna — Sunil's Trade Analyzer

## Overview
Automated Nifty & Bank Nifty trading analysis engine with closed-loop forecasting, options strangle management, and 6-section institutional reports.

## Tech Stack
- Python 3.10+, numpy, scipy, pandas
- SQLite (WAL mode) portfolio persistence
- Kite Connect API (read-only) + NSE HTTP MCP fallback
- LLM commentary waterfall (OpenRouter / Gemini)
- HTML email reports (self-contained, dark/light safe)

## Project Layout
- `forecast_engine.py` — Overnight gap prediction + realized evaluation
- `trading_automation_engine.py` — Core engine, report assembler, data providers
- `mobile_desktop_runner.py` — Scheduler, dashboard HTTP, MCP bridge
- `interval_feedback_loop.py` — Inter-interval adaptive learning
- `derivatives_engine.py` — OI matrix, futures buildup, heavyweights confluence
- `technical_indicators.py` — RSI, Bollinger, Heikin-Ashi, VWAP
- `options_greeks.py` — Black-Scholes Greeks, IV, gamma risk
- `rollover_transition_analyzer.py` — Term structure, PCR, carry
- `report_html_renderer.py` — Markdown → HTML email
- `portfolio_manager.py` — SQLite book, realized trades ledger
- `tests/test_sutrana.py` — 26 unit tests
- `docs/` — This documentation folder

## Status
- Phases A–T: COMPLETE (21/21 tests passing)
- Phase U: Integrated (TODO-U1..U8 complete)
- Forecast engine: Enhanced (walk-forward OLS, Bayesian bias, quantile bands)
- Gann Square of 9: Design complete, implementation ready
