# SuTrAna — Trading Strategy Specification & Low-Level Design (LLD)

> **Version:** v19+ (Dec 2026) | **Parent HLD:** [ARCHITECTURE_HLD.md](file:///c:/Users/sunil/OneDrive/trade-analysis/latest/docs/ARCHITECTURE_HLD.md) | **Backlog:** [sutrana_fix_status_and_todo.md](file:///c:/Users/sunil/OneDrive/trade-analysis/latest/sutrana_fix_status_and_todo.md)

---

## PART I — TRADING STRATEGY SPECIFICATION

### 1. Options Short Strangle Strategy (4–5% Post-Tax Decay Target)

#### 1.1 Core Objective & Philosophy
The Options Engine runs **non-directional short strangles** on **NIFTY** (lot size `75`) and **BANKNIFTY** (lot size `30`) designed to harvest **4–5% post-tax theta decay** per cycle on deployed margin—**not** to scalp 15-minute intraday noise. Excessive 15-minute churning destroys edge through bid-ask slippage, NSE STT/exchange charges, and un-netted tax distortion.

#### 1.2 Strike Selection & Entry Rules
1. **Strict OTM Buffer Validation (`TODO-P7` & `TODO-P11`):**
   - **Call / Put Strike:** Uses **IV-scaled expected move** `Spot * IV * sqrt(DTE/365) * 1.15`, bounded to `[250, 600]` pts for NIFTY (`50` step) and `[700, 1600]` pts for BANKNIFTY (`100` step), aligned with nearest **Gann Square of 9** S/R and **Live OI Call/Put Wall**.
   - **Hard Sanity Guard:** Never select an ITM or same-strike CE/PE pair (preventing the `01-Dec-2026` Bank Nifty `63,000 CE / 63,000 PE` anomaly when spot was `64,787.15`). If live option chain strike resolution fails, skip entry and log a `[STRIKE_RESOLUTION_WARN]` rather than falling back to a stale/default strike.
2. **Delta & IV Regime Filter:**
   - Target initial short leg Delta in `0.14 – 0.22` range (`|Δ| <= 0.25`).
   - Prefer entries when `IV Rank` / `ATM IV` compensates for overnight gap risk (`sigma_estimated`) and `Hurst H <= 0.55` (mean-reverting or neutral regime) or wide quantile bands.
3. **Pre-Open Guard:** No MTM valuation, entry, or defensive roll before `09:15 AM IST`.

#### 1.3 Anti-Churn & Defensive Roll Rules (`TODO-P7`)
To eliminate 15-minute whipsaw rolls (such as `8 Closed` in 30 minutes observed on `01-Dec-2026`):
1. **Single-Wing Roll Only:** When one side is tested, close and roll **only the tested wing** (`CE` or `PE`), keeping the untested profitable wing open to continue decaying—unless the entire strangle hits a portfolio-level hard stop.
2. **Tested-Wing Trigger Thresholds (either condition):**
   - Short leg `|Delta| >= 0.35` (or `>= 0.30` with `[OI_SQUEEZE_ALERT]` Call/Put unwinding against the leg), **OR**
   - Spot consumes `>= 50%` of the entry OTM buffer toward that strike.
3. **Cooldown & Roll Budget:**
   - Minimum **`45 minutes`** cooldown between consecutive defensive rolls on the same underlying/leg.
   - Maximum **`1 defensive roll per leg per trading day`** (excluding `09:15 AM` initial open calibration `< 09:20`).
   - **Loss-Minimization Override:** Cooldown and daily cap are bypassed whenever leg loss reaches **`>= 1.50x` initial credit (`+50%` expansion)**, **`|Delta| >= 0.40`**, or **ITM breach (`dist <= 0`)**.
4. **Target Profit & Decay Exit:**
   - Take profit on a strangle cycle when **net post-tax decay reaches `4–5%`** on margin (or `>= 55–65%` of total collected credit decays with `< 3` DTE).
5. **Expiry-Day Lifecycle:**
   - `15:00 PM IST`: Mandatory `[EXPIRY_CALLOUT]` to close open expiry-day legs before final 30-min gamma/settlement spike.
   - `>= 15:15 PM IST`: Auto-settle remaining expiry-day legs in SQLite as `EXPIRED_SETTLED`.

---

### 2. Statutory Tax Focus (`F&O 31.20%`, `STCG 20.80%`, `LTCG 12.50%`) & No-BSM Quote Guard (`TODO-P17`)

1. **No Silent BSM Entry on Quote Failure:** `rebalance_or_roll_strangle()` must **never** open a new option leg using a theoretical Black-Scholes-Merton (`BSM`) fallback price when live Kite MCP quotes fail (preventing phantom entries like `₹39.02` vs `₹840` live). If live option quotes are unavailable, the entry/roll is skipped and logged loudly as `[QUOTE_FAILURE_SKIP]`. If BSM is ever used for *existing-leg* MTM valuation during a feed outage, it is explicitly flagged `[BSM_FALLBACK_ESTIMATE]`.
2. **Brokerage-Agnostic Statutory Tax Focus:** Because brokerage/platform fees vary by broker, Section 2 and Portfolio ledgers highlight **Statutory Tax Deductions**:
   - **F&O Options & Futures (`31.20%`):** `30%` slab + `4%` cess applied to **aggregate net realized pre-tax P&L** (`max(0, sum(gross_pnl) * 0.312)`), so losing rolls offset winning rolls before tax accrues.
   - **Equity Swings (`20.80%` STCG):** Section 111A Short-Term Capital Gains (`20%` + `4%` cess) for holdings `< 12 months`.
   - **Long-Term Equity (`12.50%` LTCG):** For holdings `>= 12 months` (above ₹1.25L exemption).

---

### 2B. Acronym & Metric Glossary (Used Across Reports & Desk Banner)

| Acronym / Term | Full Meaning & Plain-English Explanation |
|---|---|
| **BSM** | **Black-Scholes-Merton Model** — theoretical option pricing formula using spot, strike, time to expiry, risk-free rate, and volatility. Used for Greeks (`Δ, Γ, Θ, ν`), never as a blind entry price when live quotes fail. |
| **CSS** | **Composite Success Score** — weighted overnight forecast accuracy (`0–100%`) combining **Directional Hit** (right sign `+/-`) and **Amplitude Accuracy** (how close predicted pts were to realized pts). |
| **STCG / LTCG** | **Short-Term / Long-Term Capital Gains** — Indian equity tax slabs (`20.80%` STCG for `< 12m`, `12.50%` LTCG for `>= 12m`). |
| **MTM** | **Mark-to-Market** — unrealized profit/loss calculated at live market price (not booked cash yet). |
| **OI / PCR / Max Pain** | **Open Interest / Put-Call Ratio / Max Pain** — total open contracts, `Put OI ÷ Call OI` sentiment ratio, and the expiry strike where option sellers face minimum payout. |
| **GEX** | **Gamma Exposure** — net dealer gamma sensitivity (`₹ Cr`); positive GEX dampens moves, negative GEX amplifies intraday swings. |
| **CoC** | **Cost of Carry** — annualized futures premium/discount vs cash spot (`%`). |
| **IV / Δ / Γ / Θ / ν** | **Implied Volatility / Delta / Gamma / Theta / Vega** — option market volatility, directional sensitivity (`Δ`), delta acceleration (`Γ`), daily time decay earned (`Θ`), and volatility sensitivity (`ν`). |
| **FLD / Pring K / Hurst H** | **Future Line of Demarcation / Pring Special K / Hurst Exponent** — cycle timing (`FLD`), multi-day momentum (`Pring K`), and trend persistence (`H > 0.5` trending vs `H < 0.5` mean-reverting). |

---

### 3. Equity Swing Strategy & Stock-Specific F&O (`STOCK_FNO`)

1. **Flexible Portfolio Capacity:** No artificial 10-stock cap; positions are sized and held based on conviction and regime rather than forced rotation.
2. **Holding Horizons:**
   - **Primary Horizon:** `4–6 weeks`
   - **Maximum Horizon:** `8–12 weeks` (reviewed for time-stop if thesis stalls)
3. **Stock-Specific Derivatives Confluence (`STOCK_FNO` & Stock Options — `TODO-P10`):**
   - Every F&O-listed equity candidate pulls its own stock futures **Basis (pts & %)**, **Cost of Carry (CoC %)**, and **OI Delta** via `fetch_stock_futures_derivatives()` (fixing the `get_dynamic_expiry_date` import guard so it never silently drops to `INDEX_FALLBACK`), plus per-stock **Options OI / Put-Call Wall** support where available.
   - **Pre-Breach Exit Discipline:** Instead of waiting until `spot < safe_floor` (`compute_floor_score` staying `>= 0` down to `0.01%` cushion) and delaying settlement until `15:30 PM`, swings approaching their floor (`cushion <= 3.0%`) with bearish `STOCK_FNO` buildup (`Short Buildup` / `Long Unwinding`), breached stock-option Put Wall, or per-stock technical breakdown (RSI/20-DMA) trigger early `PARTIALLY_EXIT` (`Trim 50%`) before hitting the floor.
4. **Same-Day Lifecycle, Strong Hold Runner & Stage-2 Realized Ledger:**
   - Fresh entries on the current trading date are tagged `🟢 NEW_ENTRY`.
   - When a swing reaches `>= 100%` of target, `AdaptiveThresholdEngine` checks `composite_score >= entry_threshold`: strong-momentum runners stay open as **`🚀 RUNNER_HOLD`** with a ratcheted `97%` trailing floor, whereas weaker target-met swings (`FULL_SETTLE`) are auto-exited during live market hours (`>= 09:15 AM`) into `swing_realized_trades` (`TARGET_ACHIEVED_EXIT`) and marked `CLOSED` so they drop out of subsequent 15-min runs.
   - Floor-breached swings (`PRE_REMOVAL_WARNING`) settle at `>= 15:30 PM` (`STOP_BREACH_EXIT`) into `swing_realized_trades` with `20.80%` STCG tax.

---

### 4. Overnight Gap & Multi-Horizon Strike Forecast Strategy

1. **Production Grading Cadence:** Only `08:45 AM` and `20:45 PM` (`is_overnight_prod = True`) forecasts enter the `overnight_forecasts` evaluation table.
2. **Signal Stack (Deterministic):**
   - **GIFT Nifty Spread & Macro Shifts:** Live GIFT Nifty via NSE CM-Market MCP + overnight global macro shifts sourced from `mcp_live_feed.json`.
   - **Walk-Forward OLS + Bayesian Bias:** Fits feature weights via `np.linalg.lstsq` once `>= 5` clean evaluation pairs exist; updates directional bias via conjugate Normal-Normal posterior (`bayesian_bias_update`) and residual volatility via EWMA (`update_residual_sigma`).
   - **Quantile Confidence Bands:** Uses empirical `np.percentile` of recent forecast residuals (`>= 5` samples), scaled by `CycleRegimeAnalyzer` Hurst `band_width_factor` (`0.90x–1.10x`).
   - **Gann Square of 9 + FLD Context Gate (`ENH-08`):** Applies bounded `±8 pts` proximity fade near Gann S/R levels, **suppressed** when `FLD_BULLISH_GO` + bullish VWAP (or `FLD_BEARISH_GO` + bearish VWAP) confirms breakout momentum.
   - **Multi-Horizon Forward Strike Containment (`WK1_NEXT`, `WK2_MID`, `M1_MONTHLY`) & `M2_FAR` / `M3_FAR` Walls:** Projects expected index ranges and tracks containment accuracy in `forward_strike_forecasts`.

---

## PART II — LOW-LEVEL DESIGN (LLD)

### 5. Module-by-Module Design Map

| File | Key Classes / Functions | Exact Responsibilities & State |
|---|---|---|
| `mobile_desktop_runner.py` | `refresh_mcp_bridge()`, `run_interval()`, `SafeHTTPHandler`, scheduler loop | Refreshes Kite Remote MCP (`15s` timeout) & NSE MCPs into `mcp_live_feed.json`; flags `STALE_BRIDGE_CACHE` / `WARN` on fallback; runs `08:45`/`20:45` and `09:20–15:30` intervals; **32 runnable milestones/day** (idx 0–30 + 40; 9 legacy evening slots non-runnable, `DAY_INTERVAL_TOTAL=40`); critical (`04:30 PM`, `08:45 PM`) startup/resume catch-up bounded to **60m** (`CRITICAL_CATCHUP_GRACE_MINUTES`, skip persisted); serves loopback HTTP `127.0.0.1:8080`. |
| `ist_clock.py` | `now_ist()`, `override_now()`, `clear_override()` | Single injectable IST clock (fixed UTC+05:30, SA-10): all production `now()` sites route here; test pins stay naive by design. |
| `state_io.py` | `atomic_write_json()` | Atomic JSON writes (pid+uuid temps, fsync, `os.replace`) with retry/backoff surviving OneDrive locks; runner-decoupled (SA-16) via stdlib logging + optional `on_retry` callback. |
| `report_priority_layer.py` + `report_view_model.py` | `render_priority_layer()`, `build_view_model(kpis)` | One-minute priority layer (ENH-19, kill switch `SUTRANA_PRIORITY_LAYER`, default staged `0` in `.env`): typed ViewModel from interval JSON overlaid on markdown parse (markdown authoritative for state block/ladders); never raises. |
| `directive_presenter.py` | `present_stock_directive()` | Single stock-directive presenter (SA-02): one harvest threshold (`HARVEST_TARGET_PROGRESS_PCT=70.0`) shared by all surfaces; missing callout metadata renders `n/a` (SA-25). |
| `kite_mcp_server.py` | `ReadOnlyKiteConnectProxy`, `query_kite_remote_mcp()`, `fetch_nifty_option_chain_with_oi()`, `fetch_forward_horizon_chains()`, `fetch_stock_futures_derivatives()` | Enforces read-only Kite access; fetches `ATM ± 8` option chain OI, multi-expiry `WK1`–`M3` chains, and stock-specific futures OI/basis with `15s` MCP timeout. |
| `forecast_engine.py` | `ForecastEngine`, `GannSquare9`, `walkforward_ols()`, `quantile_bands()`, `evaluate_realized_forecast()` | Computes overnight gap prediction, stores `previous_close` explicitly, updates EWMA sigma & bounded (`±25 pts`) EMA Bayesian bias (`TODO-P30`), applies context-aware Gann Square of 9 modifiers, and renders Forward Multi-Horizon Strike Forecasts with `Forecast / Entry Date`, `Breakeven Band`, and Desk/Feedback overlay (`TODO-P29`). |
| `cycle_regime_analyzer.py` | `CycleRegimeAnalyzer`, `compute_hurst_exponent()`, `compute_fld()`, `compute_zigzag()` | **P4:** Computes Hurst $H$ from 6M Nifty daily closes for `band_width_factor`; enhanced `compute_fld()` returns enriched signature `(cycle_phase, zigzag_pivot, half_cycle_anchor, trend_strength)` where `cycle_phase ∈ {EXPANSION, CONTRACTION, TRANSITION, INVALID}`, ZigZag(5%) identifies swing pivots, half-cycle anchor measures half-cycle duration, trend_strength ∈ [0,1] quantifies directional persistence. FLD opening bias (`FLD_BULLISH_GO` / `FLD_BEARISH_GO` / fade) gates Gann Square of 9 fade suppression. |
| `derivatives_engine.py` | `DerivativesEngine` | Builds live OI matrix, `PCR_OI`, `PCR_Vol`, true OI Max Pain, Call/Put walls, heavyweight confluence, `[OI_SQUEEZE_ALERT]` signals, and Most Active Calls/Puts/Futures ranking (`TODO-P18`). |
| `options_greeks.py` | `OptionsGreeks` | Black-Scholes IV solver, Delta, Gamma, Theta, Vega, and gamma-risk scoring for open strangle legs and candidate strikes. |
| `rollover_transition_analyzer.py` | `RolloverTransitionAnalyzer` | Analyzes `WK1`/`WK2`/`M1`/`M2`/`M3` term structure, rollover cost/carry, far-month institutional walls, and overlays expiry-matched desk Entry/Exit activity with strike labels, `15m/Day` & `Since-Trade` decay %, and `InterIntervalFeedbackLoop` risk/exit callouts (`TODO-P28`). |
| `stock_action_engine.py` | `StockActionEngine` | Evaluates swing equities (`4–6w` / `8–12w`), fuses `STOCK_FNO` derivatives data, emits `🟢 NEW_ENTRY` and exit calls. |
| `portfolio_manager.py` | `PortfolioManager`, `rebalance_or_roll_strangle()`, `calculate_fno_charges()`, `settle_expired_options()` | SQLite WAL manager (`portfolio.db`); tracks open/closed strangles (`entered_at`, `expiry_date`), enforces anti-churn cooldowns & single-wing rolls, computes NSE F&O charges + net `31.20%` tax / `20.80%` STCG, auto-settles expiry (`EXPIRED_SETTLED`), and writes `swing_realized_trades`. |
| `interval_feedback_loop.py` | `IntervalFeedbackLoop`, `compute_pring_special_k()` | Grades intraday drift, tracks forward strike containment (`forward_strike_forecasts`), computes Pring Special K regime, drives autonomous self-healing roll escalation & OTM `width_scale` (`TODO-P25`), and evaluates underlying-scoped Oversold/OI-Wall reversal confluence (`TODO-P27`/`P31`). |
| `adaptive_thresholds_engine.py` | `AdaptiveThresholdsEngine` | Adjusts intraday sensitivity thresholds based on recent interval accuracy and volatility regime. |
| `llm_market_analyst.py` | `LLMMarketAnalyst` | Generates concise 3-bullet desk commentary via Gemini Direct (`maxOutputTokens=4096`, `thinkingBudget=256`, truncation/preamble guard) with OpenRouter & Pure Python fallback. |
| `trading_automation_engine.py` | `CanonicalReportAssembler.assemble_report()` | Assembles the 6-section canonical markdown report (including Section 2 Options Engine consolidation into 2 tables with `Entered At`, `15m Decay %`, `Trade Decay %`, `Expiry`, and `ENTRY`/`EXIT` badges) and persists `current_interval.json`. |
| `report_html_renderer_v2.py` (modularized from `report_html_renderer.py`) | `convert_report_markdown_to_html()`, `fit_email_body()` + component functions | **P3:** Converts canonical markdown into self-contained dark/light-safe email HTML with Top Intelligence Banner (Gann, Hurst, FLD, Pring K). CSS class-based rendering (`tbl`, `tbl-th`, `pill`, `num`, `num.pos/neg`, `bg-alt`, `bold-row`) from single `<style>` block; `fit_email_body(html, max_bytes=102_000)` preserves priority layer + footer, drops trailing `<details>` with notice — email body **~16.6 KB** vs 50+ KB pre-P3. |
| `structured_logging.py` | `StructuredLogger`, `correlation_id_var`, `log_telemetry()`, `new_correlation_context()` | JSON log records (`timestamp/level/category/message/correlation_id`) to console + dated file; **lazy** file-handler init (import must create zero files — `test_92`); `run_interval()` opens a fresh correlation context per interval. Logger API is 2-arg: `logger.info(category, message)` — 1-arg calls raise `TypeError`. (2026-12-16: file-handler-once leak fixed — `_file_handler_added` now set, was adding a handler per call.) |
| `config_validator.py` | `ConfigValidator`, `validate_config()` | Typed env parsing (bool/int/float/email/path) with ranges + cross-rules (e.g. `ENABLE_ONE_MINUTE_PRIMARY` requires view; email features require mail secrets); fail-fast at startup (`main()` exits `1` on `ERROR`). Registry includes `ENABLE_AUTO_RESTART` (default `false`). |
| `rate_limiter.py` | `TokenBucket`, `RateLimiter`, `MCPRateLimiter` | Token bucket (capacity = per-minute + burst, refill = per-minute/60 per sec). `kite_mcp_server.py` acquires `_kite_rate_limiter` (`MCP_RATE_LIMIT_PER_MINUTE`, default 30) / `_nse_rate_limiter` (default 20) **inside** `_rate_limited_call()` before `*_CIRCUIT.call(...)`, timeout 5s. |
| `circuit_breaker.py` | `CircuitBreaker`, `KITE_CIRCUIT`/`NSE_CIRCUIT`/`MCP_CIRCUIT` | CLOSED→OPEN at `failure_threshold` (Kite/MCP 3, NSE 5), HALF_OPEN after `timeout_seconds` (60s), CLOSED after `success_threshold` (2) probes. `state` property is the read API; `_failure_count` feeds metrics. |
| `resource_monitor.py` | `ResourceMonitor`, `RESOURCE_MONITOR`, `start/stop_resource_monitoring()` | Daemon thread snapshots RSS/CPU/disk/threads/files every 60s (validated `MAX_MEMORY_MB`/`MAX_CPU_PERCENT` thresholds); deduped CRITICAL/WARNING alerts + optional callback; `get_current_usage()` is the metrics/watchdog read API. |
| `prometheus_metrics.py` | `PrometheusMetrics`, `init_prometheus_metrics()` | Gauge store + collector registry, Prometheus text rendering (`# HELP`/`# TYPE` + labelled series), background collection every 30s. Served at `GET /metrics`; collectors: resources, circuits, process. |
| `config_drift.py` | `snapshot_baseline()`, `check_drift()`, `start_drift_watchdog()` | SHA-256 fingerprint of validated config at startup; every 900s re-validates env and diffs — WARN-only (running process keeps startup config; restart to apply). |
| `health_watchdog.py` | `evaluate_health()`, `HealthWatchdog`, `start_health_watchdog()` | Probes DB (`SELECT 1`) + bridge existence + circuit states every 300s; after 3 consecutive unready probes logs ERROR **once per episode** (both modes; re-alert only after cooldown). Restart (`os.execv`, 1800s cooldown) only if `ENABLE_AUTO_RESTART=true`; default alert-only. |

---

### 6. Data Persistence (`portfolio.db` & JSON State)

All persistent state lives in SQLite WAL mode (`portfolio.db`) plus two runtime JSON snapshots:

```mermaid
erDiagram
    positions {
        int id PK
        text symbol
        text asset_class
        text status
        real entry_price
        real current_price
        int qty
        text expiry
        text opened_at
    }
    realized_trades {
        int id PK
        text symbol
        real gross_pnl
        real charges
        real net_pretax_pnl
        real tax_allocated
        text exit_reason
        text closed_at
    }
    swing_realized_trades {
        int id PK
        text symbol
        real entry_price
        real exit_price
        int qty
        real gross_pnl
        real stcg_tax_20_8
        text exit_reason
        text closed_at
    }
    overnight_forecasts {
        int id PK
        text forecast_date
        real previous_close
        real predicted_gap_pts
        real realized_gap_pts
        real sigma_estimated
        int is_overnight_prod
    }
    forward_strike_forecasts {
        int id PK
        text horizon
        real low_strike
        real high_strike
        real realized_close
        int contained
    }
```

- **`mcp_live_feed.json`:** Latest snapshot from `refresh_mcp_bridge()`, carrying `source` (`KITE_REMOTE_MCP` | `NSE India HTTP / BS Greeks` | `STALE_BRIDGE_CACHE`), timestamp, Nifty/BankNifty spots, macro shifts, stock quotes, and option chains. The `source` field now records the actual provider that produced the snapshot (Kite Remote MCP, the NSE HTTP/BS Greeks fallback, or a stale cache reuse) instead of the generic `MCP_BRIDGE` tag.
- **`current_interval.json`:** Latest assembled report payload consumed by the local HTTP dashboard (`127.0.0.1:8080`) and HTML email renderer.

---

### 7. Section 2 Report Consolidation Spec (`TODO-P9`)

To eliminate the 4 overlapping tables currently rendered in Section 2 (`📋 F&O EXECUTION DIRECTIVE & TRADE ADVISORY TICKET`, Active Open Strangle Book, `EXECUTIVE F&O RECONCILIATION & POSITION ARCHITECTURE`, `🚨 RECENT DEFENSIVE ROLL / EXIT`), Section 2 is standardized to **exactly 2 tables**:

1. **Table 2.1 — Active Strangle Book & Action Plan**
   - Columns: `Underlying | Leg (Strike / Expiry) | Qty | Entry Credit | Live LTP | Delta | OTM Buffer | 4–5% Decay Progress | Action / Cooldown Status`
   - Purpose: Single operational view of live open legs, margin/credit efficiency, proximity to roll triggers, and whether cooldown is active.
2. **Table 2.2 — Realized Closed Rolls & Net Post-Tax P&L Ledger**
   - Columns: `Closed Leg | Reason / Roll Type | Qty | Gross P&L | NSE Charges (Brok/STT/Exch/GST) | Net Pre-Tax P&L | Net Tax (31.20%) | Post-Tax Cash`
   - Footer Summary Row: Totals across all closed legs in the cycle, showing exact **Net-of-Loss 31.20% Tax** and **True Post-Tax Return % on Margin**.

---

### 8. Daily Execution Timeline (IST)

| Time (IST) | Trigger | Actions Executed |
|---|---|---|
| **08:45 AM / 09:02 AM** | Pre-Market Overnight Eval | Refresh MCP bridge → grade prior `20:45` forecast → emit `08:45` `is_overnight_prod` forecast, opening FLD/Gann levels, and calibrate today's `adaptive_thresholds` if missing. |
| **09:20 AM – 15:30 PM** | 15-Min Intraday Cycle | Refresh MCP bridge (`15s` Kite timeout) → MTM open strangles & swings → evaluate anti-churn roll rules (only if `>= 09:20` and outside cooldown) → update OI Matrix / `STOCK_FNO` / Feedback Loop → assemble 6-section report → send HTML email + `<200B` push alert. |
| **15:00 PM** | Expiry-Day Callout | Emit `[EXPIRY_CALLOUT]` warning for any same-day expiring options legs. |
| **15:15 PM** | Expiry Auto-Settlement | Auto-settle remaining expiry-day legs as `EXPIRED_SETTLED` with full NSE charges + net `31.20%` tax. |
| **20:45 PM** | Post-Market Overnight Forecast | Seed/refresh Bhavcopy 6M closes → evaluate realized close vs morning forecast → run Walk-Forward OLS / Bayesian Bias / EWMA Sigma / Gann Sq9 / Forward Strike forecasts (`WK1`/`WK2`/`M1`). |

---

### 9. Kite Connect v3 Read-Only API Roadmap & Known Limitations (`TODO-P20`–`P23`)

| Planned Endpoint | Role in SuTrAna | Rate Limit / Constraint | Optimization Plan |
|---|---|---|---|
| `GET /instruments/historical/:token/:interval` (`day`, `15minute`, `oi=1`, `continuous=1`) | Live OHLCV + OI for ATR(14) Chandelier, Renko, Ichimoku (9/26/52), RSI(14), 20-DMA, GARCH(1,1), Hurst | `3 req/sec`; intraday bar window limits | Cache `day` candles in `portfolio.db` (`TODO-P20`); fetch only missing tail bars per session. |
| `GET /instruments/NFO` & `/NSE` | Authoritative `instrument_token`, `tradingsymbol`, `expiry`, `lot_size` | Large gzipped CSV (~MBs) | Download **once daily at ~08:30 AM** (`TODO-P21`) into local cache. |
| `GET /quote` (`depth`, `average_price`) | 5-level bid/ask spread guard for options; intraday VWAP for swings | `1 req/sec`, max `500` instruments; **API capped at 5 depth levels** (20-level is UI-only) | Batch all tracked equities/options in a single `/quote` call (`TODO-P22`). |
| `POST /margins/basket` | Exact live SPAN + Exposure margin for `4–5%` decay-on-margin target | Read-only calculation; requires active Kite session | Query only on strangle entry/roll, never every 15-min tick (`TODO-P23`). |

### 10. Enhancement LLD Notes (E‑01, E‑02, E‑03, P3, P4)

- **E‑01** – `forecast_engine.py` clamps `new_bias_offset` to `[-25.0, +25.0]`; `record_forecast_evaluation()` applies the offset only when `n >= 30` and `|mean_error| > 2 * SE`; `mobile_desktop_runner.py` suppresses actionables when `data_is_stale=True` or `confidence_score` below threshold.
- **E‑02** – New `action_engine.py` (or extension of `trading_automation_engine.py`) builds a canonical Action Card: strike, premium, lot size, entry credit, live LTP, delta, OTM buffer, decay %, action, cooldown, tax‑adjusted net P&L, breakeven band, POP. `CanonicalReportAssembler.assemble_report()` injects the card into Section 2 and `format_decoupled_push_alert()` uses the action summary.
- **E‑03** – `report_html_renderer_v2.parse_markdown_table_to_html()` uses CSS classes (`tbl`, `tbl-th`, `pill`, `num`, `num.pos/neg`, `bg-alt`, `bold-row`) from a single `<style>` block; removes per‑cell inline `style=`; keeps HTML email < 100 KB.

- **P3 — Compact HTML Email Body (✅ COMPLETE Dec 2026)**
  - **Module:** `report_html_renderer.py` (original) / `report_html_renderer_v2.py` (modularized production)
  - **Key Changes:**
    - CSS class-based table rendering: single `<style>` block with classes `tbl`, `tbl-th`, `tbl-td`, `pill`, `num`, `num.pos`, `num.neg`, `bg-alt`, `bold-row` — eliminates per-cell inline `style=` bloat
    - `fit_email_body(html: str, max_bytes: int = 102_000) -> str` — prioritizes keeping Top Intelligence Banner + Section 1 (forecast) + Section 2 (options tables) + footer; drops trailing `<details>` (commentary/glossary) with `<!-- [Section N truncated – see full report on dashboard] -->` notice
    - Result: **~16.6 KB** HTML email vs 50+ KB pre-P3 (well under Gmail 102 KB clipping limit)
    - Env override: `SUTRANA_EMAIL_BODY_MAX_BYTES` (default 102,000)
  - **Tests:** `test_round2.py::test_fit_email_body_truncates`, `test_round2.py::test_fit_email_body_preserves_priority`

- **P4 — FLD Time-Cycle Upgrade (✅ COMPLETE Dec 2026)**
  - **Module:** `cycle_regime_analyzer.py`
  - **Key Changes:**
    - `compute_fld(close: np.ndarray, fld_len: int = 10) -> dict` now returns enriched signature:
      ```python
      {
        "cycle_phase": "EXPANSION" | "CONTRACTION" | "TRANSITION" | "INVALID",
        "zigzag_pivot": float,        # last ZigZag(5%) pivot price
        "half_cycle_anchor": int,     # bars since last half-cycle turn
        "trend_strength": float       # ∈ [0, 1] directional persistence
      }
      ```
    - New `compute_zigzag(close: np.ndarray, pct: float = 5.0) -> list[float]` identifies swing highs/lows using 5% ZigZag filter
    - `cycle_phase` logic: EXPANSION (higher highs + higher lows), CONTRACTION (lower highs + lower lows), TRANSITION (mixed), INVALID (insufficient data)
    - `trend_strength` = normalized directional persistence score (0 = choppy, 1 = strong trend)
    - Consumed by `forecast_engine.py` Gann Square of 9 fade suppression gate: `FLD_BULLISH_GO` + bullish VWAP or `FLD_BEARISH_GO` + bearish VWAP suppresses ±8 pts Gann fade
  - **Tests:** `test_sa15.py::test_fld_return_signature`, `test_sa15.py::test_zigzag_pivot_detection`, `test_sa15.py::test_cycle_phase_enum`

---


## SA-42 / SA-43 / SA-44 (Dec 2026) — Completed
- **SA-42 (P1):** one-minute report now renders from the typed ViewModel (`report_view_model.build_view_model()`); VM values override markdown-parsed fields; golden tests in `tests/test_golden_viewmodel_consolidation.py`.
- **SA-43:** exchange-spec roll thresholds with ImportError fallback (125.0 / 350.0).
- **SA-44:** outbox/retry integration for dispatch notifications.
- **Shell integration:** two-stage ingestion (T−60s pre-warm + T=0 JIT tick).
