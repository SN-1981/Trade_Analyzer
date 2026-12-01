# SuTrAna — Sunil's Trade Analyzer (Version 19)
## Autonomous Nifty & Bank Nifty Trading Desk Automation Protocol

SuTrAna (Sunil's Trade Analyzer) is an institutional-grade, deterministic trading desk monitor engineered for NSE Nifty 50 and Bank Nifty index derivatives and equity portfolios. Operating strictly in **read-only mode**, SuTrAna ingests real-time exchange ticks, maintains a persistent SQLite asset ledger, executes 25 scheduled operational intervals each trading day, computes statutory tax liabilities, and renders multi-format audit reports (.md, .html, .json) with AI market synthesis.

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
       │    • 25 Daily Operational Milestones (09:02 AM Pre-Open to 08:45 PM)    │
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
* **Honest Staleness Detection**: Clearly flags data provenance (`[LIVE]` vs `[STALE - prior close]`), distinguishing between active market hours and valid after-hours exchange closing settlement tape.

### B. 20-Asset Portfolio with Full Capital & Taxation Accounting
* **Top 10 Index Pillars (Heavyweights)**: HDFCBANK, RELIANCE, ICICIBANK, INFY, ITC, TCS, LT, AXISBANK, KOTAKBANK, SBIN.
  * Capital allocated: Standard tranche of ₹1,00,000 per setup (₹10,00,000 total).
  * Real-time mark-to-market gross profit/loss.
  * Statutory capital gains deduction: **Section 111A STCG @ 20.80%** (20% base + 4% cess).
  * Action callouts: `HOLD`, `TARGET_ACHIEVED`, `PRE_REMOVAL_WARNING`.
* **Flexible-Capacity Swing Equities (`4–6w` primary / `8–12w` max horizon)**: DIXON, HAL, MARUTI, BEL, TRENT, M&M, EICHERMOT, BAJAJ-AUTO, POWERGRID, MAXHEALTH, BHARTIARTL, SUNPHARMA, LTM (live-tracked with no fixed 10-stock cap).
  * Capital allocated: Standard tranche of ₹1,00,000 per setup.
  * Section 111A STCG (20.80%) deduction.
  * Target-achieved lifecycle: Strong-momentum swings (`composite_score >= entry_threshold`) hold as **`🚀 RUNNER_HOLD`** with a `97%` trailing floor; weaker target-achieved swings auto-exit (`TARGET_ACHIEVED_EXIT`) into `swing_realized_trades` and drop out of subsequent scheduled runs.
  * Days active counter skipping weekends and official exchange holidays (`holidays_2026.json`).
* **Section 6A Unified Floor Breach Surveillance**:
  * Monitors **both** Index Pillars and Swings for structural safe-floor breaches.

### C. Adaptive Options Engine, Greeks Sensitivity & Intelligent Strike Migration
* **2026 Revised Lot Sizes**: Nifty = 75, Bank Nifty = 30.
* **F&O Business Taxation**: Flat 30% slab + 4% cess = **31.20%**.
* **Quantitative Option Greeks & Sensitivity Matrix**:
  * **Delta (Δ)**: First-order directional price sensitivity; position delta measures exact underlying share equivalent exposure to maintain delta neutrality.
  * **Gamma (Γ)**: Second-order curvature (acceleration of delta). Monitors the exponential danger zone near ATM where short option losses explode.
  * **Theta (Θ)**: Deterministic time decay rate calculated in daily cash flow (+₹/day) and 15-minute operational interval slices (+₹/slice) as positive income for the short strangle book.
  * **Vega (ν)**: Sensitivity to a 1.0% shift in Implied Volatility (-₹/1% IV expansion).
  * **Implied Volatility (IV)**: Numerical Newton-Raphson solver to extract market-implied volatility from live premiums.
  * **Gamma Risk Level Badges**: Classifies each leg into `SAFE (Deep Extrinsic OTM)`, `MODERATE`, `ELEVATED`, or `EXTREME (ATM Breach Zone)`.
* **Anti-Churn Single-Wing Defense & OTM Sanity Guard**: Rolls **only the tested wing** (`|Δ| ≥ 0.35` or `≥ 50%` OTM buffer breached) with a **45-minute cooldown** and **max 1 roll/day/leg** (bypassed only on `≥ 2.0×` credit hard stop). Rejects stale/truncated option-chain matches (`resolve_dynamic_option_contract` OTM drift guard).
* **Statutory Tax Focus (`F&O 31.20%`, `STCG 20.80%`, `LTCG 12.50%`) & No-BSM Quote Guard**: Never opens option legs on theoretical Black-Scholes-Merton (`BSM`) fallback when live Kite quotes fail (`[QUOTE_FAILURE_SKIP]`). Highlights net-of-loss statutory taxes rather than broker-specific fees, with collapsible `<details>` commentary and an acronym glossary (`BSM`, `CSS`, `STCG`, `LTCG`, `GEX`, `PCR`, `FLD`).
* **Automated 09:15 AM Strangle Calibration**: Dynamically calculates IV-scaled Out-Of-The-Money (OTM) expected-move wings around opening spot (`Spot * IV * sqrt(DTE/365) * 1.15`, bounded `[250, 600]` Nifty / `[700, 1600]` Bank Nifty) and consolidates Section 2 into **2 clean tables** (`Table 2.1 Active Strangle Book & Action Plan` and `Table 2.2 Realized Closed Rolls & Net Post-Tax P&L Ledger`).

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
* **Continuous Exponential Bias Calibration**:
  $\mu_{err, t+1} = (1 - 0.15) \cdot \mu_{err, t} + 0.15 \cdot \epsilon_t$. Automatically adjusts future forecasts based on past realization errors.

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

## 3. Operational Master Timetable (25 Daily Intervals)

| # | Trigger (IST) | Operational Milestone Description | Email Trigger |
| :-: | :-: | :--- | :-: |
| 0 | **09:02 AM** | Pre-Open Gap & Indicative Equilibrium Discovery | **YES** |
| 0B | **09:10 AM** | Locked Pre-Open Equilibrium & Pre-Bell Directive Surveillance | **YES** |
| 1 | **09:15 AM** | Opening Tick & Dynamic Strangle Entry | No |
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
# --- Target Recipient & Mail Credentials ---
TARGET_EMAIL=sunilnpunjabi@gmail.com
MAIL_SENDER=your_email@gmail.com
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

SuTrAna includes an institutional unit test suite (**38/38 tests passing**) verifying all core mathematical, architectural, and safety guarantees:

```powershell
python -m unittest discover -s tests -p "test_*.py" -v
```

**Test Coverage (26 Tests):**
* `test_01_holiday_calendar_integrity`: Dynamic monthly NSE holiday calendar validation.
* `test_02_ist_trading_days_active_counter`: Trading day calculation skipping weekends & holidays.
* `test_03_lot_sizes_and_pnl_math`: 2026 NSE lot sizes (Nifty=75, Bank Nifty=30) and 31.2% tax math.
* `test_04_push_alert_byte_ceiling`: Decoupled push notification <200 byte limit enforcement.
* `test_05_portfolio_baskets_capacity`: Capacity verification of 10 Heavyweights + `>= 10` Swings (flexible capacity) + active or settled Options.
* `test_29_forecast_ledger_pollution_guard` through `test_38_swing_entry_badge_and_stage2_exit_settlement`: Overnight ledger guard, live GIFT/Macro & Bhavcopy seeding, Gann breakout override, OLS activation, live Kite Option Chain OI matrix, expiry-day auto-settlement, forward multi-horizon strike forecasting + containment learning loop, stock-specific F&O futures derivatives, and Swing `NEW_ENTRY` / Stage-2 exit ledger.
* `test_06_options_first_class_schema`: SQLite schema verification for derivatives columns.
* `test_07_mcp_failover_and_staleness_honesty`: Multi-MCP cascading failover & staleness tagging.
* `test_08_top_10_baskets_table_generation`: Markdown table formatting and cushion delta calculation.
* `test_09_llm_telemetry_logging`: Gemini direct calls and OpenRouter waterfall logging.
* `test_10_inter_interval_feedback_loop`: Inter-interval momentum, theta velocity, and feedback metrics.
* `test_11_startup_seeding_and_afterhours_tape`: Mid-day launch milestone pre-seeding and after-hours tape validity.
* `test_12_email_trigger_criteria`: Milestone schedule matching and test-mode email dispatch.
* `test_13_index_pillars_tax_and_options_directives`: Index Pillars 20.80% STCG taxation and options strike migration directives.
* `test_14_technical_indicators_engine`: RSI (14), Bollinger Bands (20, 2), Heikin-Ashi candlestick smoothing, and Intraday VWAP.
* `test_15_options_greeks_engine`: Black-Scholes Greeks (Delta, Gamma, Theta, Vega), Newton-Raphson IV, and portfolio aggregation.
* `test_16_report_table_totals_and_bottom_appendix`: Mandatory in-table bold TOTAL rows across all trade tables and bottom informational appendix layout.
* `test_17_derivatives_engine_and_surface`: Quantitative derivatives math: Basis, Cost of Carry, Rollover Pace, PCR, Max Pain, and Net GEX.
* `test_18_adaptive_thresholds_fibonacci`: Fibonacci harmonic thresholds (+61.8, +38.2, -23.6, -38.2, -61.8), VIX elasticity scaling, and 6-action mapping.
* `test_19_forecast_engine_and_closed_loop_learning`: Overnight gap forecasting, morning reconciliation, accuracy scoring (Directional Hit, Amplitude Accuracy, CSS %), and bias update.
* `test_20_sqlite_zero_loss_migration_and_query_performance`: Zero data loss migration, WAL mode, compound indexes, and sub-50ms query performance.
* `test_21_pre_market_0910_locked_equilibrium_convergence`: 09:10 AM locked equilibrium convergence velocity ($\mathcal{V}_{auction}$), GIFT anticipation spread, and pre-bell directive migration detection.
* `test_22_triangulated_confluence_components`: Verification of strike OI matrix, futures buildup quadrant, and heavyweight confluence scoring.
* `test_23_dynamic_proximity_and_wing_defense`: Dynamic proximity trigger (<75 pts Nifty, <200 pts Bank Nifty) and delta threshold (|Delta| >= 0.30) replacing arbitrary point barriers.
* `test_24_composite_regime_synthesis_and_directives`: Directional confluence score synthesis and actionable strangle adjustment directives.
* `test_25_proactive_strangle_defense_and_realized_ledger`: Proactive strangle roll, options_realized_trades table logging, and Section 2 realized settlement ledger.
* `test_26_orderbook_depth_and_macro_vix_breadth_regime`: Microstructure orderbook depth imbalance, macro VIX vega expansion, and advance/decline breadth divergence.
