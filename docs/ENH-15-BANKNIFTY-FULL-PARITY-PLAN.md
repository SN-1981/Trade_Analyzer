# ENH-15: Bank Nifty Full Analytical & Forecasting Parity (`Table 4B`, `Section 6B`, Overnight Gap Forecast & Scoped OI Confluence)

**Status:** `PLANNED` (Created `2026-12-04`)  
**Owner:** SuTrAna Core Pipeline  
**Files in Scope:** `kite_mcp_server.py`, `rollover_transition_analyzer.py`, `forecast_engine.py`, `derivatives_engine.py`, `interval_feedback_loop.py`, `portfolio_manager.py`, `trading_automation_engine.py`, `mobile_desktop_runner.py`, `tests/test_sutrana.py`

---

## 1. Why Bank Nifty Still Appears Secondary in Some Report Sections
While `ENH-13` (live Bank Nifty `ATM ± 8` option chain OI, `PCR`, `Net GEX`, `Max Pain`, and `banknifty_fut`) and `ENH-14` (Bank Nifty `M1` `ACTIVE` / `M2` `PAPER` / `M3` `MONITOR_ONLY` forward chains) added core Bank Nifty data, four analytical/reporting pipelines remain **NIFTY-only**:

1. **Table 4 (Term-Structure Expiry Rollover):** `trading_automation_engine.py` only runs `RolloverTransitionAnalyzer("NIFTY 50")` using NIFTY's `horizons_raw`. Bank Nifty's `M1 / M2 / M3` live OI & rollover pace have no dedicated Table 4B section.
2. **Section 6B (Forward Multi-Horizon Strike Forecasts & Institutional Walls):** `mobile_desktop_runner.py` records and renders `fwd_strikes_analysis` only for NIFTY (`_bn_fwd` is computed only internally to open the `PAPER` `M2` leg and is not displayed or logged in `forward_strike_forecasts`).
3. **Overnight Gap Forecast & Cycle Regime (`Gann` / `Hurst` / `FLD` / `OLS`):** `ForecastEngine.generate_overnight_gap_forecast()` and `hist_closes` (`6-month` bhavcopy seed) only run on `NIFTY 50`, not `NIFTY BANK`.
4. **Directional Confluence Score (`PROACTIVE_CALL_DEFENSE`):** `deriv_bundle` passes NIFTY's `strike_oi_analysis` and `fut_buildup` into `Composite Directional Score`, so Bank Nifty short-call/put defense directives still reference NIFTY's directional score instead of a Bank Nifty-specific confluence score.

---

## 2. Target Enhancements (`ENH-15` Scope)

### Component 1 — Bank Nifty Term-Structure Table (`M1 / M2 / M3`)
- Run `RolloverTransitionAnalyzer("NIFTY BANK")` with `_bn_horizons` (`M1_MONTHLY`, `M2_FAR`, `M3_FAR`, omitting weekly `W0`/`W1` rows per NSE monthly-only rules).
- Render a compact **Bank Nifty Term-Structure (`M1 / M2 / M3`)** block beneath NIFTY Table 4 showing Bank Nifty's live `M1/M2/M3` OI, PCR, and `ACTIVE` / `PAPER` / `MONITOR_ONLY` status.

### Component 2 — Bank Nifty Forward Strike Forecasts & `M2/M3` Institutional Walls (`Section 6B`)
- Add `underlying` column (`DEFAULT 'NIFTY'`) to `forward_strike_forecasts` in `portfolio.db`.
- Persist and display Bank Nifty's `M1_MONTHLY`, `M2_FAR` strike targets and `M2/M3` Call/Put OI walls in Section 6B alongside NIFTY.

### Component 3 — Bank Nifty Overnight Gap Forecast & 6-Month Close History
- Seed `NIFTY BANK` 6-month closes via `query_nse_index_history(index_name="Nifty Bank", months=6)`.
- Add `underlying` column (`DEFAULT 'NIFTY'`) to `forecast_ledger` and generate a parallel Bank Nifty overnight gap forecast + band at `20:45` / `08:45` using Bank Nifty spot/futures basis, VIX, banking heavyweight confluence (`HDFCBANK`, `ICICIBANK`, `KOTAKBANK`, `AXISBANK`, `SBIN`), and Bank Nifty `PCR`.

### Component 4 — Bank Nifty-Scoped `Composite Directional Score`
- Compute `bn_fut_buildup` (using `banknifty_fut` / `banknifty_fut_oi`) and `bn_composite_regime` (using `bn_strike_oi_analysis` + `bn_fut_buildup` + banking pillar confluence + `banknifty_tech`) so Bank Nifty `PROACTIVE_CALL_DEFENSE` / `PROACTIVE_PUT_DEFENSE` uses Bank Nifty's own institutional flow.

---

## 3. Acceptance Criteria
1. **Zero Regression on NIFTY Pipelines:** All existing `83/83` tests pass unchanged; `underlying='NIFTY'` remains the default on all legacy queries.
2. **Visible Bank Nifty Parity:** Reports surface Bank Nifty `M1/M2/M3` term-structure OI, `M2/M3` OI walls, Bank Nifty overnight gap forecast, and Bank Nifty-scoped `Composite Directional Score`.
3. **Unit Tests (`test_84`–`test_85`):** Verify Bank Nifty Table 4B (`M1/M2/M3` only, no `W0/W1`), Bank Nifty forward-strike persistence, and Bank Nifty-scoped directional confluence.
