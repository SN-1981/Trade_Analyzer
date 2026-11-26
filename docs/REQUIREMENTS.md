# SuTrAna — Requirements

## Functional Requirements

| ID | Requirement | Status |
|----|-------------|--------|
| FR-01 | Live index quotes (Nifty, Bank Nifty) with staleness honesty | ✅ |
| FR-02 | Mark-to-market all positions each interval | ✅ |
| FR-03 | Options Greeks (Δ, Γ, Θ, ν) with gamma risk surveillance | ✅ |
| FR-04 | Overnight gap forecast (08:45 PM → 09:02/09:15 AM) | ✅ |
| FR-05 | Directional Hit, Amplitude Accuracy %, Composite Success Score | ✅ |
| FR-06 | Bayesian bias update + quantile prediction bands | ✅ |
| FR-07 | Walk-forward OLS coefficient estimation | ✅ |
| FR-08 | Technical indicators (RSI, BB, HA, VWAP) | ✅ |
| FR-09 | Strike-wise ΔOI matrix (ATM ± 5) | ✅ |
| FR-09 | Live Kite Option Chain OI matrix (`ATM ± 8`), live PCR & OI Max Pain | ✅ |
| FR-10 | Futures 4-Quadrant Buildup classifier | ✅ |
| FR-11 | Top-5 Heavyweights derivatives confluence | ✅ |
| FR-12 | Composite Directional Regime synthesis | ✅ |
| FR-13 | Proactive strangle defense (|Δ| ≥ 0.30 or proximity trigger) | ✅ |
| FR-13 | Proactive strangle defense (`|Δ| ≥ 0.30`, proximity, or Call Unwinding squeeze) | ✅ |
| FR-14 | Profitable put-wing roll-up (≥70% decay) | ✅ |
| FR-15 | Cumulative Realized F&O P&L ledger | ✅ |
| FR-16 | 6-section institutional markdown + HTML report | ✅ |
| FR-17 | <200 byte push alert | ✅ |
| FR-18 | Safe dashboard (127.0.0.1:8080, no secrets served) | ✅ |
| FR-19 | LLM commentary waterfall (OpenRouter/Gemini) | ✅ |
| FR-20 | 26 unit tests (25 passing, 1 pre-existing infra fail) | ✅ |
| FR-20 | 38 unit tests (38/38 passing) | ✅ |
| FR-21 | Pre-open options MTM session guard (`< 09:15 AM` preserves prior close) | ✅ |
| FR-22 | Expiry-day `15:00 PM` callout & `≥ 15:15 PM` `EXPIRED_SETTLED` auto-settlement | ✅ |
| FR-23 | Flexible Swing Equities capacity (`4–6w` primary / `8–12w` max horizon) | ✅ |
| FR-24 | Cycle/Macro/OLS overlays (ENH-05..ENH-09: Hurst/FLD, Gann, GIFT/Bhavcopy, OLS) | ✅ |
| FR-25 | Forward Multi-Horizon Strike Forecast (`5–21 DTE`), `M2/M3` OI Walls & Containment Learning Loop | ✅ |
| FR-26 | Stock-Specific F&O Futures Derivatives (basis, CoC %, OI buildup per F&O stock) | ✅ |
| FR-27 | Swing `NEW_ENTRY` tagging & Stage-2 `STOP_BREACH_EXIT` realized ledger (`swing_realized_trades`) | ✅ |

## Non-Functional Requirements
- Deterministic / no-black-box ML
- Sub-50ms SQLite query latency
- Zero hardcoded fallback prices (Phase S/T)
- Dark/light email-safe HTML
'
