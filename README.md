# SuTrAna — Sunil's Trade Analyzer (Version 19)
## Autonomous Nifty & Bank Nifty Trading Desk Automation Protocol

SuTrAna (Sunil's Trade Analyzer) is an institutional-grade, deterministic trading desk monitor engineered for NSE Nifty 50 and Bank Nifty index derivatives and equity portfolios. Operating strictly in **read-only mode**, SuTrAna ingests real-time exchange ticks, maintains a persistent SQLite asset ledger, executes 32 scheduled operational intervals each trading day (timetable idx 0–30 intraday + idx 40 overnight; 9 legacy evening slots are non-runnable), computes statutory tax liabilities, and renders multi-format audit reports (.md, .html, .json) with AI market synthesis.

---

## 1. System Architecture & Workflow

```
[ Zerodha Kite Connect ]       [ NSE MCP #1 ]                   [ NSE MCP #2 ]
  (Level-1/2 Live Ticks)        (Session Cookie Bridge)           (Direct Index Endpoints)
             │                              │                                 │
             ▼                              ▼                                 ▼
       ┌────────────────────────────────────────────────────────────────────────┐
       │             MULTI-MCP DATA CONNECTOR (`kite_mcp_server.py`)            │
       │    • Strict Read-Only Guard (Hard blocks all capital order mutations)  │
       │    • Cascading Failover: Kite MCP ➔ NSE MCP #1 ➔ NSE MCP #2 ➔ Baseline │
       │    • Market-Hours Staleness Awareness (Live: 300s | After-Hours: Tape) │
       └───────────────────────────────────┬────────────────────────────────────┘
                                           │
                                           ▼
       ┌────────────────────────────────────────────────────────────────────────┐
       │             CONTINUOUS SCHEDULER (`mobile_desktop_runner.py`)          │
       │    • Dynamic Monthly NSE Holiday Calendar Refresh (holidays_YYYY.json)  │
       │    • 32 Daily Operational Milestones (09:02 AM Pre-Open to 08:45 PM; idx 0–30 + 40)    │
       │    • Mid-Day Launch Startup Seeding (Zero catch-up burst replay)       │
       │    • Pre-Interval MCP Bridge & Connection Pre-fetch (60–120s window)   │
       │    • Staged Heartbeat: Idle (30s), Approaching (10s), Final (5s tick)  │
       └───────────────────────────────────┬────────────────────────────────────┘
                                           │
                                           ▼
       ┌────────────────────────────────────────────────────────────────────────┐
       │           FULL-SPECTRUM TRADING ENGINE (`trading_automation_engine.py`) │
       │    • 20-Asset MTM Ledger: Top 10 Heavyweights + Top 10 Swings          │
       │    • Section 111A STCG (20.80%) & F&O Business Income (31.20%) Taxes   │
       │    • Adaptive Strangle Engine: Dynamic OTM Strike Calibration           │
       │    • Loss-Cutting on Breached Wings & Profit Harvesting on Decayed Legs│
       │    • Two-Stage Graceful Pre-Removal Floor Breach Surveillance          │
       └───────────────────────────────────┬────────────────────────────────────┘
                                           │
                     ┌─────────────────────┴─────────────────────┐
                     ▼                                           ▼
       ┌───────────────────────────┐               ┌───────────────────────────┐
       │  AI QUALITATIVE SYNTHESIS │               │   DISTRIBUTION & AUDIT    │
       │ (`llm_market_analyst.py`) │               │  • Native Alerts (<200 B) │
       │ • Google Gemini Direct    │               │  • Milestone Emails (SMTP)│
       │ • OpenRouter Waterfall    │               │  • Webapp Cockpit (:8080) │
       │ • Inter-Interval Feedback │               │  • Dated Reports & Logs   │
       └───────────────────────────┘               └───────────────────────────┘
```

---

## 2. Core Capabilities & What's New in Version 19

### A. Dual NSE MCP & Multi-Tier Ingestion
* **Primary Provider**: Zerodha Kite Connect MCP (`kite_mcp_server.py`). Strictly wrapped in `ReadOnlyKiteConnectProxy` preventing any accidental order mutation.
* **Secondary Provider**: NSE MCP #1, streaming through the session-authenticated `mcp_live_feed.json` bridge.
* **Tertiary Provider**: NSE MCP #2, performing direct queries against NSE's unified `allIndices` endpoint with automatic cookie jar handshakes.
* **Honest Staleness Detection**: Clearly flags data provenance (`[LIVE]` vs `[STALE - prior close]`), distinguishing between active market hours and valid after-hours exchange closing settlement tape. The bridge snapshot records its actual `source` (`KITE_REMOTE_MCP`, `NSE India HTTP / BS Greeks`, or `STALE_BRIDGE_CACHE`), and the Kite status reflects whether Kite Remote MCP was truly the active provider.

### B. 20-Asset Portfolio with Full Capital & Taxation Accounting
* **Top 10 Index Pillars (Heavyweights)**: HDFCBANK, RELIANCE, ICICIBANK, INFY, ITC, TCS, LT, AXISBANK, KOTAKBANK, SBIN.
  * Capital allocated: Standard tranche of ₹1,00,000 per setup (₹10,00,000 total).
  * Real-time mark-to-market gross profit/loss.
  * Statutory capital gains deduction: **Sec 111A/112A (ITA 1961) / Sec 196/198 (Income-tax Act 2025)**: STCG @ **20.80%** (with STCL set-off) & LTCG **12.50%** above ₹1.25L, plus dated equity delivery STT (`0.10%` each side).
  * Action callouts: `HOLD`, `TARGET_ACHIEVED`, `PRE_REMOVAL_WARNING`.
* **Flexible-Capacity Swing Equities (`4–6w` primary / `8–12w` max horizon)**: DIXON, HAL, MARUTI, BEL, TRENT, M&M, EICHERMOT, BAJAJ-AUTO, POWERGRID, MAXHEALTH, BHARTIARTL, SUNPHARMA, LTM (live-tracked with no fixed 10-stock cap).
  * Capital allocated: Standard tranche of ₹1,00,000 per setup.
  * Section 111A STCG (20.80%) deduction.
  * Target-achieved lifecycle: Strong-momentum swings (`composite_score >= entry_threshold`) hold as **`🚀 RUNNER_HOLD`** with a `97%` trailing floor; weaker target-achieved swings auto-exit (`TARGET_ACHIEVED_EXIT`) into `swing_realized_trades` and drop out of subsequent scheduled runs.
  * Days active counter skipping weekends and official exchange holidays (`holidays_2026.json`).
* **Section 6A Unified Floor Breach Surveillance**:
  * Monitors **both** Index Pillars and Swings for structural safe-floor breaches.

### C. Adaptive Options Engine, Greeks Sensitivity & Intelligent Strike Migration
* **2026 Revised Lot Sizes (`exchange_specs.py`)**: Nifty = **65**, Bank Nifty = **30**, MIDCPNIFTY = **120** (effective-dated Jan-2026); Weekly/Monthly expiry rules (`NIFTY` Tuesday weekly, `BANKNIFTY`/`MIDCPNIFTY` last Tuesday monthly, holiday rollback).
* **Cost & Tax Model (`cost_and_tax_model.py`, `V-04` / `V-05`)**:
  * **Dated Transaction Costs (`CostModel`)**: Post 1-Apr-2026 STT (`0.15%` options sell, `0.05%` futures sell, `0.15%` option exercise, `0.10%` equity delivery) with exchange `ROUND_HALF_UP` rupee rounding, brokerage, NSE txn, SEBI fee, stamp duty, and 18% GST.
  * **Aggregate F&O Business Income Tax (`TaxProfile`)**: Taxed on aggregate net F&O income (`profits − losses − costs` @ configurable slab, default 30% + 4% cess = `31.20%`); unrealized tax is explicitly labeled **`Indicative Tax`**.
* **Quantitative Option Greeks & Bracketed IV Solver (`options_greeks.py`, `V-06`)**:
  * **Delta (Δ)**, **Gamma (Γ)**, **Theta (Θ)** (daily + 15m slice), **Vega (ν)**, and **Gamma Risk Level Badges** (`SAFE`, `MODERATE`, `ELEVATED`, `EXTREME`).
  * **Bracketed IV Solver**: Fast Newton-Raphson (`1e-9`) with bisection fallback on `[0.01, 3.0]` enforcing exact Black-Scholes arbitrage bounds; tracks `iv_source` (`SOLVED` / `FALLBACK_VIX`) and displays **`n/a`** instead of fake IV on fallback.
* **Autonomous Defense, Self-Healing & 2-Tier Reversal Guard (`TODO-P24`–`P30`)**:
  * **Anti-Churn Single-Wing Roll**: Rolls only the tested wing (`|Δ| ≥ 0.35` or `≥ 50%` OTM buffer breached) with a 45-min cooldown and max 1 roll/day/leg (`< 09:20` open calibration excluded from cap).
  * **2-Tier Hard Stop & Oversold/OI-Wall Reversal Guard (`TODO-P27`)**: Tier-1 (`1.50×` credit / `|Δ| ≥ 0.40` / 2-slice escalation) holds when `RSI ≤ 32` or `%B ≤ 0.10` + Put-Wall support + `composite_score ≥ +25` align on still-OTM wings (`REVERSAL_SUPPORT_HOLD`); Tier-2 (`2.00×` credit or ITM `dist ≤ 0`) is unconditional.
  * **Self-Healing Feedback (`TODO-P25`)**: 2-interval persistence escalation (`FEEDBACK_ESCALATION_OVERRIDE`), dynamic `1.30×` OTM `width_scale` on realized F&O losses or `PREMIUM_EXPANSION`, `|Δ| ≤ 0.25` strike targeting (`TODO-P30`), and `[SELF_AUDIT_WARN]` checks.
* **No-Fallback & No-BSM Guards (`V-15` / `V-16`)**: Never opens option legs on theoretical BSM fallback when live Kite quotes fail (`[QUOTE_FAILURE_SKIP]`); spot/VIX providers return explicit `NO_DATA` / `MISSING_NO_DATA` (zero hardcoded `25044.65` / `15.5` defaults) and store `vix_source` on `adaptive_thresholds`.
* **Post-Open Calibration (`09:20–09:35 IST`) & Unified Reporting (`TODO-P26`, `P28`, `P29`, `P30`)**: Defers open strangle calibration past opening-bell spreads; Section 2 consolidates into **Table 2.1** (`Entered At`, `15m Decay %`, `Trade Decay %`, `Indicative Tax`) and **Table 2.2** (`Expiry`, `Exit Status / Reason`, `Closed At`), with expiry-matched Desk/Feedback overlays (including explicit strike labels) in Term-Structure Rollover & Forward Multi-Horizon Strike Forecast.

### D. Quantitative Technical Indicators & Directional Regime Engine
* **Relative Strength Index (RSI - 14 Period)**: Measures momentum velocity across Nifty 50 and Bank Nifty (Overbought >65, Oversold <35, Centerline 50 baseline).
* **Bollinger Bands (20 Period, 2 Standard Deviations)**: Monitors volatility expansions, contractions, %B oscillator positioning, and upper/lower band pierces.
* **Heikin-Ashi Trend Candlestick Smoothing**: Filters out intraday noise to identify pure institutional buying pressure (green shaven bottom without lower wick), selling pressure (red shaven head without upper wick), or consolidation dojis.
* **Volume-Weighted Average Price (VWAP)**: Institutional intraday anchor determining order flow dominance (Spot > VWAP = bullish control; Spot < VWAP = supply pressure).
* **Composite Directional Consensus & Strangle Skew**: Synthesizes the 4 technical indicators into an objective score (-100 to +100), assigning actionable strangle skew directives:
  * `SKEW_PUTS_UP`: Bullish regime; widens Call wings and rolls Put wings closer to spot.
  * `SKEW_CALLS_DOWN`: Bearish regime; widens Put wings and rolls Call wings closer to spot.
  * `SYMMETRIC_STRANGLE`: Rangebound/consolidation regime; maintains balanced delta wings.
* **Section 1 Market Radar Integration**: Renders a dedicated Technical Directional Radar table in both `.md` ledgers and styled `.html` cockpits.

### E. Inter-Interval Adaptive Feedback & Learning Loop
* Compares current interval $t$ against $t-1$ from `current_interval.json`.
* Measures benchmark momentum drift, audits theta decay velocity against the institutional [4.0% – 5.0%] band, and records leg-level strike migration directives.
* Injects continuous learning memory into Google Gemini and OpenRouter LLMs for calibrated qualitative commentary.
* Appends rolling records to dated journals under `logs/YYYY/MM/DDMMYYYY/feedback_journal_DDMMYYYY.json`.

### F. Executive Trade Ledgers & Mandatory Table Totals
* **Mandatory In-Table Total Rows**: Every active trade table features a bold in-table summary row:
  * **Options Book**: `| **TOTAL / OPTIONS BOOK** | **₹480,000** | **210** | ... | Gross P&L | Tax Provision | Net P&L | ACTIVE_STRANGLE |`
  * **Index Pillars**: `| **TOTAL / INDEX PILLARS** | **55.10%** | ... | **₹1,000,000** | Gross P&L | STCG (20.80%) | Net P&L | — | Cushion | CORE_HOLD |`
  * **Swing Equities**: `| **TOTAL / SWING EQUITIES** | ... | **₹961,922** | ... | Gross P&L | STCG (20.80%) | Net P&L | Net Return % | ACTIVE_SWINGS |`
  * **Option Greeks**: `| **TOTAL / PORTFOLIO GREEKS** | Net Delta | Total Gamma | Daily Theta | 15m Theta | Vega | Risk Badges |`
* **Executive Placement**: Active positions and trading ledgers are placed at the top of the report immediately beneath Market Radar for instant executive situational awareness.
* **Combined Portfolio Overview**: Features a dedicated `### COMBINED PORTFOLIO CAPITAL & P&L TOTALS` summary card displaying total allocated capital, gross MTM profit/loss, statutory tax reserve, and net take-home capital return.

### G. Informational Reference Appendix Architecture
* **Structural Separation**: Informational and analytical reference tables are cleanly anchored at the bottom of the audit under `### QUANTITATIVE BENCHMARKS & INFORMATIONAL REFERENCE (APPENDIX)`:
  1. **Quantitative Option Greeks & Sensitivity Matrix**: Detailed Delta, Gamma curvature, Daily & 15m Theta decay, Vega, Newton-Raphson IV, and Gamma risk badges.
  2. **Quantitative Technical Directional Radar**: Multi-timeframe VWAP, RSI (14), Bollinger Bands (20, 2), and Heikin-Ashi candlestick metrics.
  3. **Term-Structure Expiry Rollover & 2-3 Month Money Migration**: Near, Next, and Far expiry volume/OI migration pace.
  4. **Real-Time Macro 3σ Deviation Monitor**: Statistical divergence monitors for US 10Y yields, Brent crude, DXY, and India VIX.
  5. **Quantitative Derivatives & Rollover Surface Intelligence**: Live Spot, Futures, Basis (pts), Annualized Cost of Carry (CoC %), PCR (OI), Net Gamma Exposure (GEX), and Max Pain Strike.
  6. **Forecast Accuracy, Prediction Error & Continuous Learning Audit**: Realized vs predicted opening gaps, Directional Hit (1/0), Amplitude Accuracy %, Composite Success Score (CSS %), and real-time bias adjustment ($\mu_{err}$).
* Keeps active operational ledgers clean, readable, and free of extraneous noise.

### H. Quantitative Derivatives & Rollover Surface Engine
* **Futures Basis & Annualized Cost of Carry (CoC)**:
  $CoC = \left( \frac{F - S}{S} \right) \times \left( \frac{365}{DTE} \right) \times 100\%$. Identifies institutional carry expansion ($CoC > +7.5\%$) vs bearish discount unwinding ($CoC < -2.0\%$).
* **Open Interest & Volume Put-Call Ratios**: Real-time $PCR_{OI}$ and $PCR_{VOL}$ equilibrium monitoring.
* **Max Pain Equilibrium Strike**: Numerical minimization of cumulative intrinsic option payouts.
* **Net Gamma Exposure (GEX)**: Differentiates between Long Gamma (volatility dampening / mean-reverting) and Short Gamma (volatility expansion cascade) market regimes.

### I. Fibonacci-Volatility Adaptive Thresholds & 6-Action Stock Decision Matrix
* **Harmonic Base Anchors**: Derived from Fibonacci proportions: $+61.8$ (Golden Pocket Entry), $+38.2$ (Accumulation), $-23.6$ to $+38.2$ (Consolidation Hold), $-38.2$ (Defensive Trim), and $-61.8$ (Structural Invalidation Exit).
* **Volatility Elasticity Multiplier ($\mathcal{M}_{vol}$)**:
  $\mathcal{M}_{vol}(T) = \text{clamp}\left( (VIX/14.5)^{0.35}, 0.786, 1.272 \right)$. Calibrated at market open (whenever no row exists for the current trading date) and refreshed at after-hours settlement (`04:30 PM` / `08:45 PM`), avoiding intra-day threshold jitter.
* **6 Discrete Action Directives**: Maps each of the 20 assets into `ENTRY`, `PARTIALLY_ACCUMULATE`, `HOLD`, `PARTIALLY_EXIT`, `EXIT`, or `FULL_SETTLE`.

### J. Predictive Multi-Factor Overnight Gap Forecasting & Closed-Loop Learning Audit
* **08:45 PM Multi-Factor Institutional Forecasting Engine**: Combines multi-pillar market variables instead of naive basis:
  $$\widehat{\Delta S}_{\text{gap}} = 0.30 \cdot \text{GIFT}_{\text{spread}} + 0.15 \cdot \text{Basis} + 0.15 \cdot \text{Macro} + S_{\text{Heavyweights}} + S_{\text{Futures}} + \Delta_{\text{VWAP}} + S_{\text{PCR}} - \text{IV}_{\text{skew}} + \mu_{\text{bias}}$$
  * **Heavyweights Confluence ($S_{\text{Heavyweights}}$)**: Scales $\pm 30\text{ pts}$ from weighted directional flow across the top 10 index pillars (HDFCBANK, RELIANCE, ICICIBANK, INFY, TCS, LT, AXISBANK, KOTAKBANK, SBIN, ITC).
  * **Futures 4-Quadrant Buildup ($S_{\text{Futures}}$)**: Scales $\pm 20\text{ pts}$ reflecting institutional positioning (`LONG_BUILDUP`, `SHORT_COVERING`, `SHORT_BUILDUP`, `LONG_UNWINDING`).
  * **Intraday VWAP Closing Deviation ($\Delta_{\text{VWAP}}$)**: Incorporates late-session institutional closing discount/premium ($\pm 30\text{ pts}$).
  * **Options PCR Open Interest Skew ($S_{\text{PCR}}$)**: Accounts for smart-money put writing support floors vs call resistance caps ($\pm 12\text{ pts}$).
  * **Factor Decomposition Inline**: Renders exact point attribution directly into the Section 6 audit table (e.g. `*(Confluence: HW: +21.6p | Fut: +0.0p | VWAP: +0.0p | PCR: +3.0p)*`), eliminating black-box flat equilibrium traps.
* **09:02 AM / 09:15 AM Reconciliation**: Realized gap vs forecast evaluated via Directional Hit Rate and Bounded Amplitude Accuracy.
* **Continuous Exponential Bias Calibration (Bounded `±25 pts`)**:
  $\mu_{err, t+1} = \text{clamp}\big((1 - 0.15) \cdot \mu_{err, t} + 0.15 \cdot \epsilon_t,\ -25,\ +25\big)$. Automatically adjusts future forecasts while preventing multi-day outage gaps from skewing bias (`TODO-P30`).

### K. Explicit Contract Expiry Dates & Sanity-Guarded BSM Quotes
* **Explicit Expiry Date & Rollover Target Calling**: Every monitored and traded options leg explicitly shows exact contract expiry (e.g., `26-Nov-2026`) and calls out designated rollover targets (`03-Dec-2026 (Next Weekly) / 31-Dec-2026 (Monthly)`).
* **Penny Quote & BSM Fair Value Sanity Guard**: Prevents illiquid near-zero bid/ask ticks (e.g. ₹1.35 on near-ATM strikes) from polluting entry credits or triggering erroneous defensive hold flags; automatically falls back to theoretical Black-Scholes fair pricing.

### K. High-Performance Zero-Data-Loss SQLite Persistence (WAL Mode)
* **Automated Pre-Migration Snapshots**: Timestamped backup taken before any schema modification.
* **WAL Mode & Compound B-Tree Indexing**: `PRAGMA journal_mode = WAL;` and compound indexes on `(trading_date, interval_id)` guaranteeing sub-50ms query latency.
* **Normalized Ledgers**: `derivatives_snapshot`, `forecast_ledger`, `forecast_evaluation`, `stock_decision_matrix`, `adaptive_thresholds`, and `forecast_rolling_metrics`.

### L. Distribution & Reporting Architecture
* **Decoupled Push Alerts**: Hard-capped strictly under the 200-byte mobile notification ceiling (`assert byte_len <= 200`).
* **Milestone Email Cascading & Dynamic Subject Line**: Dispatches complete markdown audit ledgers and styled HTML cockpits as attachments to configured recipients on major milestones (`09:02 AM`, `10:00 AM`, ..., `08:45 PM`) and during `--test` runs. The email subject line dynamically cascades core intelligence across 3 operational phases:
  * **Morning Pre-Open (09:02 / 09:15 AM)**: `SuTrAna - 09:02 AM | Nifty 25,514.30 | Recon: HIT (CSS 92%) | 7 Entry, 8 Accum`
  * **Intraday Session (09:30 AM – 03:15 PM)**: `SuTrAna - 11:30 AM | Nifty 25,514.30 | Trend: MILD BULLISH (+0.25%) | 7 Entry, 8 Accum`
  * **After-Hours / Evening (03:30, 04:30, 08:45 PM)**: `SuTrAna - 08:45 PM | Nifty 25,514.30 | Next Open: FLAT (+20 pts) | 7 Entry, 8 Accum`
* **Top-Level HTML Email Intelligence Card**: Immediately below the Flash Alert box, the HTML email body renders an executive 4-column intelligence cockpit tailored to the active market regime:
  1. **Phase-Aware Forecast Column**: Switches between **Pre-Open Reconciliation** (09:02 / 09:15 AM), **Intraday Trend & Volatility Corridor** (09:30 AM – 03:15 PM), and **Overnight Gap Forecast for Next Open** (03:30, 04:30, 08:45 PM).
  2. **Closed-Loop Learning**: 7-day rolling composite success %, active bias offset adjustment ($\mu_{err}$), and streak count.
  3. **Multi-Factor Stock Directives**: Instant tally of triggered Breakout Entries, Accumulations, Holds, and Trims.
  4. **Derivatives Carry & GEX**: Futures basis points, annualized Cost of Carry %, Put-Call Ratio (OI), and Net Gamma Exposure regime.
* **Styled HTML Cockpits**: Built-in CSS highlighting for summary rows (`border-top: 2px solid #cbd5e1`, `#f8fafc` background shading).
* **Sandboxed Localhost Dashboard**: Built-in HTTP server (`http://localhost:8080/webapp_dashboard.html`) binding exclusively to `127.0.0.1` with 60-second polling refresh and strict directory traversal protection.
* **Dedicated Daily Partitions**:
  * Reports: `reports/YYYY/MM/DDMMYYYY/interval_HHMM_am.md`, `.html`, `.json`
  * Logs: `logs/YYYY/MM/DDMMYYYY/telemetry_DDMMYYYY.log`

---

### M. Triple-MCP Live Data Layer & Microstructure Depth Imbalance
* **Triple-MCP Architecture**: Cascades across **Zerodha Kite Connect / Remote MCP** (`mcp.kite.trade/mcp`), **NSE MCP #1** (`cm-market`), and **NSE MCP #2** (`nse-bhavcopy`), backed by official NSE settlement telemetry.
* **Orderbook Microstructure Imbalance**: Ingests live 5-level bid/ask depth and total buy/sell quantities on active strikes (`derivatives_engine.py`). Calculates the **Orderbook Imbalance Ratio** $\left(\frac{\sum \text{Bids}}{\sum \text{Asks}}\right)$ to detect aggressive institutional accumulation ($\ge 1.35$) vs heavy supply walls ($\le 0.75$) minutes before spot breakouts occur.

### N. Macro Volatility (India VIX & Percentile) & Market Breadth Regime
* **Live India VIX & 1-Year Percentile Ranking**: Ingests real-time India VIX level and 1-year historical range percentile from `get_market_mood`.
* **Vega Expansion Protection (`VEGA_EXPANSION_ALERT`)**: When VIX $> 16.5$ or percentile $> 70\%$ (e.g. 17.32, 78.5th percentile), automatically applies a **$1.20\times$ to $1.35\times$ corridor multiplier** to widen initial strangle wings and tightens delta defense triggers from $|\Delta| \ge 0.30$ to $|\Delta| \ge 0.25$.
* **Advance/Decline Breadth Divergence (`BREADTH_DIVERGENCE_WARNING`)**: Ingests total advances, declines, and A/D ratio across all 3,742 listed stocks from `get_market_breadth`. Flags artificial heavyweight squeezes (e.g. Nifty $+1.12\%$ with A/D $< 0.70$), warning against false breakout chasing.

### O. Mathematical Strike Defense, Proactive Delta Re-centering & Realized Options Ledger
* **Eradication of Arbitrary Barriers**: Legacy 400-point static thresholds permanently eliminated in favor of market-derived mathematical triggers:
  * **Delta Exposure Threshold ($|\Delta| \ge 0.30$)**: Proactive defense triggers the moment any short leg delta exceeds $0.30$.
  * **Dynamic Strike Proximity ($\le 75\text{ pts}$ / $0.3\%$ of Spot)**: Defense activates if spot moves within 75 points of an active strike.
  * **Proactive Wing Rolling (Delta Re-centering)**: Decayed wings ($\Delta < 0.10$ with $\ge 60\%$ profit captured) are rolled toward spot to collect fresh premium, neutralize directional delta, and hedge the threatened wing.
* **Session Realized Options Settlement Ledger (`portfolio.db`)**: Dedicated `options_realized_trades` SQLite table tracking every closed/rolled option contract with entry, exit, gross P&L, 31.20% F&O business income tax, and net realized P&L. Embedded into Section 2 of all audit reports with a unified take-home cash flow row.


---

### P³. Operational Excellence Layer (P1–P3)
* **Structured Logging + Correlation IDs** (`structured_logging.py`): JSON logs with a fresh correlation context per interval (`INTERVAL_START` → `INTERVAL_COMPLETE`); lazy file-handler init so importing the runner creates zero files.
* **Fail-Fast Config Validation** (`config_validator.py`): typed env parsing with range + cross-dependency checks at startup (`ConfigValidationError` → exit 1), including `MAX_MEMORY_MB`, `MAX_CPU_PERCENT`, `MCP_RATE_LIMIT_PER_MINUTE`, `NSE_RATE_LIMIT_PER_MINUTE`, `MCP_CIRCUIT_*`, and `ENABLE_AUTO_RESTART` (default `false`).
* **Rate Limiting + Circuit Breakers** (`rate_limiter.py`, `circuit_breaker.py`): token-bucket limiting (MCP `30/min`, NSE `20/min`) inside circuit breakers on all 11 MCP call sites — slow/dead providers fail fast instead of cascading.
* **Resource Monitoring** (`resource_monitor.py`): 60s daemon snapshots (memory/CPU/disk/threads/files) with deduped CRITICAL/WARNING alerts.
* **Observability Endpoints** (loopback dashboard `:8080`): `GET /health`, `GET /ready` (DB + bridge), `GET /metrics` (Prometheus text: resources, circuit states/failures, process — `prometheus_metrics.py`).
* **Config-Drift Watchdog** (`config_drift.py`): fingerprints the validated config at startup and re-checks every 900s; drift is WARN-only (restart to apply).
* **Health Watchdog** (`health_watchdog.py`): probes DB/bridge/circuits every 300s; sustained un-readiness alerts, and restarts via `os.execv` (1800s cooldown) **only** when `ENABLE_AUTO_RESTART=true`.
* **Graceful Shutdown**: `SIGTERM`/`SIGINT`/`SIGBREAK` handlers release the runner lock and stop the resource monitor + metrics collector.

**Desktop launch (working directory unchanged):** double-click `Start-SuTrAna.cmd` on the Desktop, or run `.\Start-SuTrAna.ps1 [-Mode run|test|clean] [-Days 7]` from the repo root — it `cd`s to this workspace, ensures `psutil` is installed, and delegates to `mobile_desktop_runner.py`. Dashboard: `http://127.0.0.1:8080/webapp_dashboard.html` · Metrics: `http://127.0.0.1:8080/metrics`.

---

## 3. Operational Master Timetable (32 Daily Intervals)

| # | Trigger (IST) | Operational Milestone Description | Email Trigger |
| :-: | :-: | :--- | :-: |
| 0 | **09:02 AM** | Pre-Open Gap & Indicative Equilibrium Discovery | **YES** |
| 0B | **09:10 AM** | Locked Pre-Open Equilibrium & Pre-Bell Directive Surveillance | **YES** |
| 1 | **09:20 AM** | Post-Open Tick & Strangle Calibration | No |
| 2–3 | **09:30 / 09:45 AM** | Intraday Surveillance Slices #2, #3 | No |
| 4 | **10:00 AM** | Hourly Audit #4 (Decay Velocity Check) | **YES** |
| 5–7 | **10:15–10:45 AM** | Morning Slices #5, #6, #7 | No |
| 8 | **11:00 AM** | Hourly Audit #8 (Mid-Morning Cushion) | **YES** |
| 9–11 | **11:15–11:45 AM** | Late Morning Slices #9, #10, #11 | No |
| 12 | **12:00 PM** | Midday Checkpoint #12 (European Open) | **YES** |
| 13–15 | **12:15–12:45 PM** | Midday Slices #13, #14, #15 | No |
| 16 | **01:00 PM** | Hourly Audit #16 | **YES** |
| 17–19 | **01:15–01:45 PM** | Active Matrix Slices #17, #18, #19 | No |
| 20 | **02:00 PM** | Hourly Audit #20 | **YES** |
| 21 | **02:15 PM** | Tactical Surveillance #21 (European Midday) | **YES** |
| 22–23 | **02:30 / 02:45 PM** | Intraday Slices #22, #23 | No |
| 24 | **03:00 PM** | Pre-Close Auction #24 | **YES** |
| 25 | **03:15 PM** | Terminal Square-Off Warning #25 | No |
| 26 | **03:30 PM** | Cash Market Close & Intraday MTM Settlement | **YES** |
| 27 | **04:30 PM** | Official Closing Settlement & Rollover Spectrum | **YES** |
| 28 | **08:45 PM** | Overnight Global Macro Regression & Opening Gap Forecast | **YES** |

---

## 4. Quick Start & Execution

### Prerequisites
* Python 3.10+ (Python 3.12 recommended)
* Windows, Linux, or macOS environment

### 1. Installation
```powershell
# Clone or navigate to the repository
cd trade-analysis/latest

# Install dependencies
pip install -r requirements.txt
```

### 2. Environment Configuration
Create or configure your `.env` file in the root workspace:
```ini
# --- Target Recipient & Mail Credentials (copy from env_config_template.txt) ---
TARGET_EMAIL=you@example.com
MAIL_SENDER=you@example.com
MAIL_PASSWORD=your_app_password
SMTP_HOST=smtp.gmail.com
SMTP_PORT=465

# --- LLM Providers ---
GEMINI_API_KEY=your_gemini_api_key
OPENROUTER_API_KEY=your_openrouter_api_key

# --- Zerodha Kite Connect (Optional - Read-Only) ---
KITE_API_KEY=your_kite_api_key
KITE_ACCESS_TOKEN=your_kite_access_token
```

### 3. CLI Commands

```powershell
# 1. Run Live Diagnostic Test (Executes immediately for current IST time with email alert)
python mobile_desktop_runner.py --test

# 2. Run Test for Specific Milestone
python mobile_desktop_runner.py --test -i "08:45 PM"

# 3. Test without Sending Email
python mobile_desktop_runner.py --test --no-email

# 4. Rebalance Options Strangle Centered Around Current Spot
python mobile_desktop_runner.py --test --rebalance-options

# 5. Clean Log Archives Older Than 7 Days
python mobile_desktop_runner.py --clean-logs 7

# 6. Start Live Production Monitor (Continuous Scheduled Mode)
python mobile_desktop_runner.py
```

---

## 5. Automated Verification Suite

SuTrAna includes an isolated, deterministic unit test suite (**308/309 tests passing** (test_13_index_pillars_tax_and_options_directives is order-dependent; passes in isolation) across 16 files in `tests/` — `test_sutrana.py` plus `test_sa01_sa02` … `test_catchup_bounds` SA-batch suites, `test_one_minute_report.py`, `test_render_report.py`, `test_settlement_safety.py`, `tests/test_exchange_specs.py` via `PORTFOLIO_DB_PATH` temp fixtures, automated via `.github/workflows/tests.yml`):

```powershell
python -m pytest tests/ -q
```

**Test Coverage (`test_01`–`test_127` + one-minute/render/settlement suites):**
* `test_75`–`test_101`: run-interval smoke (`test_75`), live VIX ingestion (`test_76`), VIX-enhanced bands/width (`test_77`), Kite OHLC (`test_78`), ENH-14/15/16 WP-A..WP-H (`test_79`–`test_101`).
* `test_102`–`test_127`: scheduler symbols, stale-feed withholding, CAS labels/mechanics, runner lock, `atomic_write_json`, undefined-name gate (`test_108`), WP-A IV/backfill wiring, WP-G/WP-F wiring, evening-slot gate, catalog E1/E2 (`test_114`–`test_115`), Option B email CSS inlining (`test_116`), scheduler resume guard (`test_117`), catalog E3/E5/E7 (`test_118`–`test_119`), E6 chain history (`test_120`), E4 WP-C walk-forward (`test_121`), E8 second-source probe (`test_122`), protocol cluster 2026-12-11 (live-session guard, subject headline, banner/feed honesty, single-line logging + sparse heartbeat: `test_123`–`test_126`), decay-verdict split (`test_127`).
* `test_01`–`test_04`: Holiday calendar integrity (`holidays_2026.json`), IST trading days counter, 2026 NSE lot sizes (`Nifty=65`, `Bank Nifty=30`), and `<200B` push alert ceiling.
* `test_05`–`test_20`: Portfolio baskets, first-class options schema, multi-MCP failover, top-10 tables, LLM telemetry, inter-interval feedback, startup seeding, email triggers, technicals, Greeks, derivatives surface, Fibonacci adaptive thresholds, forecast learning, and WAL SQLite migration.
* `test_21`–`test_38`: `09:10 AM` equilibrium convergence, triangulated confluence, dynamic proximity, proactive roll & realized ledger, orderbook depth/VIX/breadth, forecast ledger pollution guard, Gann breakout override, OLS activation, live Kite Option Chain OI, expiry auto-settlement, forward strike forecast + containment loop, `STOCK_FNO` derivatives, and Swing `NEW_ENTRY` / Stage-2 exit.
* `test_39`–`test_50`: Target-achieved `RUNNER_HOLD` vs `FULL_SETTLE`, anti-churn & 2-table options consolidation, missed-session guard, ATR-Renko, Ichimoku + GARCH(1,1) + Ridge/Huber OLS, No-BSM quote guard, Most Active F&O contracts, LLM truncation guard, `09:15` cap exclusion, and `TODO-P25` self-healing closed-loop feedback.
* `test_51`–`test_74`: Options `Entered At` / `Expiry` / `15m & Trade Decay %` (`TODO-P26`), 2-tier Oversold/OI-Wall reversal guard (`TODO-P27`), Term-Structure & Forward Multi-Horizon Desk/Feedback overlays (`TODO-P28`–`P29`), bounded `±25 pts` EMA bias + realized dedup (`TODO-P30`), `TODO-P31` underlying-scoped OI wall + symmetric `50%` harvest + `entered_at` open check, `V-04/V-05` `CostModel` + `TaxProfile`, `V-15/V-16` `NO_DATA` / `vix_source`, `V-06` bracketed IV solver, `V-03` BANKNIFTY monthly expiry, `V-08`–`V-14` calculation correctness, `V-07` Black-76 + `V-18..V-24` CI/Brier/skill/walk-forward/LLM model audit (`test_62`), `V-27/V-28` `_build_stock_decisions_section` helper & narrowed feedback exception logging (`test_63`), `V-02/V-44` roll lot size & no-quote entry skip (`test_64`), `V-45/V-46` partial OHLC `n/a` gaps & same-day per-section cache freshness (`test_65`), `V-34/V-37/V-38/V-43` `TARGET_EMAIL` preservation, HTML XSS escaping + CSP, SMTP retries, `outbox/` queue/flush, and email headers (`test_66`–`test_67`), `V-32/V-33` Data Health banner, `NO_DATA` Greeks guard, `ENTRY/EXIT` suppression, and Wilson CI email subject (`test_68`–`test_69`), `V-04/V-05` Phase 4 aggregate active/realized F&O tax, `TaxProfile.regime` slabs, and equity STT-excluded STCG (`test_70`), `V-20..V-23` significance-gated bias (`n>=30`, `>2*SE`), Wilson `[39.6, 70.5]`, pinball loss/coverage, and multi-year walk-forward backtest (`test_71`), `V-35/V-39` standing disclaimer footer & `HH:MM` email schedule set matching including `09:20 AM` (`test_12`, `test_72`), `V-40..V-42` deduplicated event alerts, safe push dispatch, and Firebase disabled-by-default (`test_73`), and `V-28` characterization + `run_interval` end-to-end smoke test (`test_74`–`test_75`), live India VIX ingestion & bridge persistence (`test_76`), VIX-enhanced forecast bands, multi-horizon strike sigma & macro strangle width scaling (`test_77`), Kite Remote MCP index OHLC extraction for Open/PrevClose gaps (`test_78`), Bank Nifty live option chain OI, Max Pain, Net GEX & futures basis (`test_79`), ENH-14 Phase 1 multi-horizon DB schema, Bank Nifty forward chains & Rollover mode badges (`test_80`), ENH-14 Phase 2 isolated Paper Horizon book, Table 2.3 & embedded horizon feedback loop (`test_81`), ENH-14 Phase 3 `W0→W1`/`M1→M2` calendar rolls & `PAPER→ACTIVE` promotion (`test_82`), live intraday paper bootstrap, `M2_FAR` strike selection & 15m `paper_quotes` bridge marking (`test_83`), and Phase 1C (`V-47` closed-trade horizon feedback + Wilson/tail gates, `V-48` multiplier shrinkage/daily cap, `V-49` live quote/spread/collision/margin promotion, `V-52` composite PK `(name, entered_at)`, `V-44` `None` sentinel, `test_84`–`test_88`), Phase 1D (`V-50` real `daily_bars` / `SYNTHETIC SMOKE TEST` labeling & `V-51` directional hit rate vs base rate + flat-day rate, `test_89`–`test_90`), and Phase 4 remainder (`V-05` stored cross-trade F&O tax set-off + slab rebate/surcharge bands, `V-35`/`V-43` audit, `test_91`), and Phase 8 remainder (`V-53` lazy DB init with zero import-time file side effects, `V-28` `run_interval` decomposed to 30 AST lines, `V-27` zero bare `except Exception: pass` + `logging` across 7 modules, `test_92`–`test_93`), and ENH-16 WP-A Data Foundation (`daily_market_snapshot`, `iv_snapshot`, `chain_summary`, `realized_vol_daily`, multi-year Bhavcopy backfill, `MISSING_GAP` honesty, and Data Health SLOs, `test_94`), and ENH-16 Phase 2 (`WP-B` 252d IV rank/percentile, VRP, term slope/skew, percentile regime, leg `σ-Dist`/`P(ITM)`/`P(Touch)` & `WP-D` Black-76 stress scenarios, Tier-1/2 stops, margin API/`n/a`, expiry/spread flags, `test_95`–`test_96`), and ENH-16 Phase 3 (`WP-E` Tier 1 action push `<=200B`, Tier 2 action-first screen + action-first email subject, Tier 3 collapsible HTML sections + inline SVG charts, `test_97`), and ENH-16 Phase 4 (`WP-C` 6 shadow quantile models + champion-challenger + reliability & `WP-H` evidence-gated `learning_enabled` scorecard + `decision_log` + monthly checklist, `test_98`–`test_99`), and ENH-16 Phase 5 (`WP-F` unified closed-trade ledger, expectancy/drawdown/Wilson CI, Greek P&L attribution, weekly digest & `WP-G` fixed-delta baseline comparison + risk-budget lot sizing, `test_100`–`test_101`).

For architecture, requirements, and full backlog status, see [`docs/ARCHITECTURE_HLD.md`](docs/ARCHITECTURE_HLD.md), [`docs/STRATEGY_AND_LLD.md`](docs/STRATEGY_AND_LLD.md), [`docs/REQUIREMENTS.md`](docs/REQUIREMENTS.md), [`docs/TESTING.md`](docs/TESTING.md), and [`sutrana_fix_status_and_todo.md`](sutrana_fix_status_and_todo.md).
