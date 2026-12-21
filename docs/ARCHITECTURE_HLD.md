# SuTrAna — Overall System Architecture & High-Level Design (HLD)

> **Version:** v19+ (Dec 2026) | **Companion Docs:** [STRATEGY_AND_LLD.md](file:///c:/Users/sunil/OneDrive/trade-analysis/latest/docs/STRATEGY_AND_LLD.md) · [REQUIREMENTS.md](file:///c:/Users/sunil/OneDrive/trade-analysis/latest/docs/REQUIREMENTS.md) · [ADR-002-IMPLEMENTATION-PLAN.md](file:///c:/Users/sunil/OneDrive/trade-analysis/latest/docs/ADR-002-IMPLEMENTATION-PLAN.md) · [sutrana_fix_status_and_todo.md](file:///c:/Users/sunil/OneDrive/trade-analysis/latest/sutrana_fix_status_and_todo.md)

---

## 1. Architectural Vision & Core Principles

**SuTrAna (Sunil's Trade Analyzer)** is a deterministic, closed-loop Indian derivatives & swing-equity decision-support system built around five non-negotiable architectural principles:

1. **Deterministic Alpha First (No ML Black Boxes):** Overnight gap forecasts, option Greeks, OI walls, cycle indicators (Hurst, FLD, Pring Special K, Gann Square of 9), and walk-forward OLS run locally with pure math (`numpy`/`pandas`). The LLM layer (`llm_market_analyst.py`) is strictly narrative commentary on top of verified numbers.
2. **Unconditional Read-Only Execution Safety:** `ReadOnlyKiteConnectProxy` blocks any order placement, modification, or cancellation at the proxy boundary. SuTrAna generates auditable execution directives and simulated/tracked paper-or-desk books—never autonomous live orders.
3. **Zero Silent Stale or BSM Disguise:** If Kite Remote MCP (`15s` timeout) or NSE CM-Market/Bhavcopy MCP degrades, fallback data is explicitly tagged `STALE_BRIDGE_CACHE` / `[STALE - prior close]` in logs and reports. New options strangle entries **never** enter silently on Black-Scholes-Merton (`BSM`) theoretical fallback when live Kite quotes fail (`[QUOTE_FAILURE_SKIP]`).
4. **Closed-Loop Accountability:** Every `08:45 AM` / `20:45 PM` overnight forecast, every 15-minute intraday interval, every forward-horizon strike range (`WK1`/`WK2`/`M1`), and every closed options roll or equity swing exit is persisted in SQLite (`portfolio.db`) and graded against realized market closes.
5. **Post-Tax Net-Return Discipline & Clean Collapsible Reporting:** Options strangles target **4–5% post-tax theta decay** per cycle with anti-churn cooldowns. Tax reporting focuses on statutory slabs (`31.20%` F&O net-of-loss, `20.80%` Equity STCG, `12.50%` LTCG) rather than brokerage-specific fees, with clean executive tables and collapsible `<details>` commentary/glossary blocks.

---

## 2. High-Level System Architecture

```mermaid
flowchart TD
    subgraph Ingestion ["1. Market Data & MCP Bridge Layer"]
        KITE["Kite Remote MCP (option_chain, quote, 15s timeout)"]
        NSE_CM["NSE CM-Market MCP (GIFT Nifty, breadth, movers)"]
        NSE_BHAV["NSE Bhavcopy MCP (6M Nifty history, actions)"]
        HTTP_FB["NSE HTTP Fallback (stale-labeled)"]
        BRIDGE["MCP Bridge -> mcp_live_feed.json"]
        KITE --> BRIDGE
        NSE_CM --> BRIDGE
        NSE_BHAV --> BRIDGE
        HTTP_FB --> BRIDGE
    end

    subgraph Analytics ["2. Deterministic Analytics & Strategy Engines"]
        FE["ForecastEngine (Walk-Forward OLS, Bayesian Bias, EWMA Sigma, Gann Sq9)"]
        CRA["CycleRegimeAnalyzer (Hurst H, FLD Opening Bias, Pring Special K)"]
        DE["DerivativesEngine (Live ATM+-8 OI Matrix, Max Pain, Call Unwinding, STOCK_FNO)"]
        RTA["RolloverTransitionAnalyzer (WK1/WK2/M1/M2/M3 Term Structure & Carry)"]
        OG["OptionsGreeks (Black-Scholes IV, Delta, Gamma, Theta, Vega)"]
        SAE["StockActionEngine (Flexible 4-6w / 8-12w Swings + STOCK_FNO Confluence)"]
        TI["TechnicalIndicators (VWAP, RSI, Bollinger, Heikin-Ashi)"]
    end

    subgraph Portfolio ["3. Portfolio, Anti-Churn & Tax Ledger (SQLite WAL)"]
        PM["PortfolioManager (portfolio.db)"]
        AC["Anti-Churn Strangle Guard (Single-Wing Roll, 45-60m Cooldown, OTM Validation)"]
        TAX["NSE F&O Cost & Net-Loss Tax Engine (Brokerage+STT+GST + 31.20% Net Tax | 20.80% STCG)"]
        EXP["Lifecycle Settlement (15:00 Callout, >=15:15 EXPIRED_SETTLED, Stage-2 Swing Ledger)"]
        PM <--> AC
        PM <--> TAX
        PM <--> EXP
    end

    subgraph Feedback ["4. Closed-Loop Learning & Reporting"]
        IFL["IntervalFeedbackLoop (Intraday drift, OI squeeze alerts, Forward Strike Eval)"]
        ATE["AdaptiveThresholdsEngine (Regime-tuned bands)"]
        LLM["LLMMarketAnalyst (Gemini Direct -> OpenRouter fallback)"]
        CRA_REP["CanonicalReportAssembler (6-Section Markdown + 2-Table Options Engine)"]
        HTML["ReportHTMLRenderer (Dark/Light Email HTML + Intelligence Banner)"]
        ALERT["Dispatch Native Alert (<200B Push) + Email + Local HTTP (127.0.0.1:8080)"]
    end

    BRIDGE --> Analytics
    Analytics --> Portfolio
    Portfolio --> Feedback
    Analytics --> Feedback
    IFL --> CRA_REP
    ATE --> CRA_REP
    LLM --> CRA_REP
    CRA_REP --> HTML --> ALERT
```

---

## 3. Component Boundaries & Responsibilities

| Layer | Core Modules | Primary Responsibility |
|---|---|---|
| **Orchestration & Scheduling** | `mobile_desktop_runner.py` | 15-min intraday loop (`09:20–15:30`, Milestone #1 deferred from `09:15` to `09:20` via `TODO-P30`), `entered_at`-based open calibration & symmetric `>=50%` CE/PE profit harvest (`TODO-P31`), pre-open guard (`<09:15`), `holidays_YYYY.json` standby guard, daily `adaptive_thresholds` calibration (open + EOD), `08:45 AM` / `20:45 PM` forecast runs, MCP bridge refresh, local safe HTTP dashboard (`127.0.0.1:8080`). |
| **Data & MCP Integration** | `kite_mcp_server.py`, `mcp_live_feed.json` | Read-only Kite Remote MCP (`option_chain`, `quote`), NSE CM-Market (GIFT Nifty, movers), NSE Bhavcopy (6M daily closes), honest `STALE_BRIDGE_CACHE` / `KITE_REMOTE_MCP` / `NSE India HTTP / BS Greeks` fallback handling, and planned Kite v3 Historical/Instruments/Depth/Margin integration (`TODO-P20`–`P23`). Daily-history persistence (ENH-16 WP-A): `daily_market_snapshot` (1 row/day, backfilled ~12mo via Bhavcopy + live capture), `iv_snapshot`, `chain_summary`, `realized_vol_daily` — see [`DATA_ANALYSIS_CATALOG.md`](DATA_ANALYSIS_CATALOG.md) for consumers/cadence. Close-series readers prefer `daily_market_snapshot` (merge-by-date, `derivatives_snapshot` fallback) since E1 (`ef2be08`). |
| **Forecast & Cycle Regime** | `forecast_engine.py`, `cycle_regime_analyzer.py` | Deterministic overnight gap prediction (`±` pts, quantile bands), walk-forward OLS, Bayesian bias, Gann Square of 9 (with FLD-aligned fade suppression), forward multi-horizon strike forecasts with entry dates/breakevens/desk overlay (`TODO-P29`), **P4: Enhanced FLD return signature (cycle_phase, zigzag_pivot, half_cycle_anchor, trend_strength) + Hurst exponent, FLD opening bias, and Pring Special K.** |
| **Derivatives & Options** | `derivatives_engine.py`, `options_greeks.py`, `rollover_transition_analyzer.py` | Live `ATM ± 8` OI matrix, `PCR_OI`/`PCR_Vol`, true OI Max Pain, Call/Put walls, `[OI_SQUEEZE_ALERT]`, `WK1`/`WK2`/`M1`/`M2`/`M3` multi-horizon strike walls with expiry-matched Entry/Exit & feedback risk callouts (`TODO-P28`), `STOCK_FNO` futures basis/CoC/OI, and Black-Scholes Greeks. |
| **Equity Swing Engine** | `stock_action_engine.py`, `technical_indicators.py` | Multi-factor swing scoring (`4–6w` primary / `8–12w` max, uncapped flexible capacity), `STOCK_FNO` futures + options OI confluence, pre-breach floor-approach trim, ATR(14) Chandelier trailing floor, EMA-slope velocity, `🟢 NEW_ENTRY` tagging, and exit directives. |
| **Portfolio & Tax Ledger** | `portfolio_manager.py` | SQLite WAL persistence (`portfolio.db`), options strangle lifecycle & anti-churn roll rules, NSE F&O statutory charges + net-of-loss `31.20%` tax, `20.80%` equity STCG, `EXPIRED_SETTLED` auto-settlement, and Stage-2 `swing_realized_trades`. |
| **Closed-Loop & Reporting** | `interval_feedback_loop.py`, `adaptive_thresholds_engine.py`, `llm_market_analyst.py`, `trading_automation_engine.py`, `report_html_renderer_v2.py` (modularized from `report_html_renderer.py`) | Inter-interval accuracy grading, self-healing roll escalation & dynamic OTM `width_scale` (`TODO-P25`), 2-tier reversal-guarded hard stop (`TODO-P27`), forward strike containment learning, 6-section canonical markdown report (with consolidated 2-table Options Engine & entry/exit timestamp + expiry traceability), **P3: CSS class-based HTML email rendering (~16.6 KB vs 50+ KB), `fit_email_body()` 102 KB budget guard, `<200B` native push alerts.** Structured KPI contract: `interval_kpis` JSON (`current_interval.json`) carries `volatility_context` + `macro_vix_regime` (E2, `ef2be08`) alongside feedback/greeks/thresholds — consumed by the one-minute PRIMARY email body and dashboard without HTML scraping. |
| **Operational Excellence (P1–P3)** | `structured_logging.py`, `config_validator.py`, `rate_limiter.py`, `resource_monitor.py`, `circuit_breaker.py`, `prometheus_metrics.py`, `config_drift.py`, `health_watchdog.py` | Cross-cutting layer under every tier above: JSON structured logging with per-interval correlation IDs; fail-fast startup config validation (typed env parsing + cross-dependency rules); token-bucket rate limiting (MCP `30/min`, NSE `20/min`) evaluated *inside* circuit breakers (`KITE_CIRCUIT`/`NSE_CIRCUIT`/`MCP_CIRCUIT`, CLOSED/OPEN/HALF_OPEN) on all 11 MCP call sites; background resource monitoring with thresholds; Prometheus-text `GET /metrics` on the loopback dashboard; config-drift fingerprinting (WARN-only); alert-first health watchdog (process re-exec restart only when `ENABLE_AUTO_RESTART=true`). |

---

## 4. Security, Reliability & Target Modular Topology

### 4.1 Security & Data-Integrity Controls
- **Read-Only Kite Proxy:** Unconditional proxy guard; zero write/order endpoints exposed.
- **Local HTTP Dashboard (`127.0.0.1:8080`):** Bound to loopback only; returns `403 Forbidden` on `.env`, `*.py`, and `logs/` paths. Observability endpoints on the same server: `GET /health` (`{"status":"ok"}`), `GET /ready` (DB + bridge checks, `503` when not ready), `GET /metrics` (Prometheus text exposition — resources, circuit states/failures, process; loopback-only like the rest of the dashboard).
- **Production Forecast Ledger Guard:** Only `08:45 AM` and `20:45 PM` (`is_overnight_prod`) runs write to the `overnight_forecasts` grading ledger, preventing intraday test runs from polluting OLS/bias history.
- **Pre-Open & Expiry Guards:** Options MTM and roll logic are suppressed before `09:15 AM`; expiry-day positions trigger a `15:00 PM` close-out callout and auto-settle as `EXPIRED_SETTLED` at `>= 15:15 PM`.
- **Known API Limitations:** Kite v3 enforces `3 req/s` on historical candles, `1 req/s` on `/quote` (`<= 500` instruments/call), and no market-wide NSE F&O leaderboard exists in MCP; therefore SuTrAna batches quotes, caches daily `NFO` instruments & candles in SQLite, and scopes Most Active rankings to the tracked universe.

### 4.2 Target Evolution (`ADR-002` → `ADR-001`)
Per [ADR-002-IMPLEMENTATION-PLAN.md](file:///c:/Users/sunil/OneDrive/trade-analysis/latest/docs/ADR-002-IMPLEMENTATION-PLAN.md) and [ADR-001-IMPLEMENTATION-PLAN.md](file:///c:/Users/sunil/OneDrive/trade-analysis/latest/docs/ADR-001-IMPLEMENTATION-PLAN.md):
- **Phase 0–6 Modularization (`TODO-P6`):** Strangler-Fig extraction of root scripts into a clean `sutrana/` package (`AppPaths`, `Notifier`, `runner/`, `storage/`, `mcp/`) with root compatibility shims so existing CLI/scheduler entrypoints and `tests/test_sutrana.py` remain unbroken.
- **Android / Chaquopy Port (`ADR-001`):** Once `sutrana/` decouples desktop file paths and OS notifications behind `AppPaths` and `Notifier`, the deterministic Python core embeds directly inside an Android host app.

## 5. Enhancement Roadmap Integration

| Enhancement | Primary Module(s) | Subgraph Affected | Status |
|-------------|-------------------|-------------------|--------|
| **P3 — Compact HTML Email Body** | `report_html_renderer_v2.py` (modularized from `report_html_renderer.py`), `trading_automation_engine.py` | Closed-Loop Reporting | ✅ COMPLETE (Dec 2026) |
| **P4 — FLD Time-Cycle Upgrade** | `cycle_regime_analyzer.py`, `forecast_engine.py`, `trading_automation_engine.py` | Forecast & Cycle Regime | ✅ COMPLETE (Dec 2026) |

## 6. Testing Plan (T‑E01 … T‑E11)

| ID | Area | Description | Status |
|----|------|-------------|--------|
| T‑E01 | Stale feed guard | No forecast emitted; `WITHHELD_STALE_DATA`; no actionable. | ✅ |
| T‑E02 | Tax computation | `compute_fno_leg_costs` + `compute_fno_aggregate_tax`; tax = 31.2% × (gross − charges). | ✅ |
| T‑E03 | Email size | Generated HTML email body < 100 KB after P3 CSS class-based rendering. | ✅ (16.6 KB) |
| T‑E04 | Ridge/Huber OLS + quantiles | Champion beats baseline on ≥250 OOS days; band coverage ≈ nominal. | ✅ |
| T‑E05 | Factor attribution diff | Top 3 factor Δpts displayed. | ✅ |
| T‑E06 | Push alert payload ≤200 bytes | Assert `len(msg.encode()) ≤ 200`. | ✅ |
| T‑E07 | Multi‑horizon coherence | Contradictory horizons → WARN. | ✅ |
| T‑E08 | Data health banner | Stale feed shows `DATA DEGRADED`, no forecast. | ✅ |
| T‑E09 | Reliability table | `forecast_rolling_metrics` stats rendered. | ✅ |
| T‑E10 | Dashboard drill‑down | Filters work; export button functional. | ✅ |
| T‑E11 | Walk‑forward backtest | Runs nightly, stores results, reports last date. | ✅ |
| T‑E12 | P3 HTML email compaction | `fit_email_body()` preserves priority layer + footer, drops trailing sections | ✅ (test_round2.py) |
| T‑E13 | P4 FLD return signature | `compute_fld()` returns (cycle_phase, zigzag_pivot, half_cycle_anchor, trend_strength) | ✅ (test_sa15.py) |
| T‑E14 | P4 ZigZag pivot detection | ZigZag(5%) identifies correct swing highs/lows | ✅ (test_sa15.py) |
| T‑E15 | P4 Cycle phase enum | Values: EXPANSION / CONTRACTION / TRANSITION / INVALID | ✅ (test_sa15.py) |

*Document version 2.0 — P3/P4 updates included (Dec 2026) — ready for commit.*


## SA-42 / SA-43 / SA-44 (Dec 2026) — Completed
- **SA-42 (P1):** `report_priority_layer.render_priority_layer()` builds the priority layer from the typed ViewModel; VM fields override markdown-parsed values; `report_view_model.py` `build_view_model()` kept as the ViewModel contract; golden tests `tests/test_golden_viewmodel_consolidation.py` added (4 tests).
- **SA-43:** `report_view_model.py` wraps `from exchange_specs import roll_threshold_*` in try/except with defaults 125.0 / 350.0.
- **SA-44:** idempotent outbox/retry integration in `mobile_desktop_runner.py` (`_run_interval_with_outbox`).
- **Shell integration:** two-stage data ingestion (pre-warm handshake + JIT atomic tick).
