# SuTrAna — System & Operational Requirements Specification
## Version 19 Architecture & Institutional Compliance Standard

---

## 1. System & Runtime Environment Requirements

| Requirement ID | Specification | Details / Verification |
| :--- | :--- | :--- |
| **REQ-SYS-01** | **Python Runtime** | Python 3.10, 3.11, or 3.12 (Python 3.12 64-bit recommended). |
| **REQ-SYS-02** | **Operating System** | Platform-agnostic: Windows 10/11, Linux (Ubuntu 20.04+), or macOS 12+. |
| **REQ-SYS-03** | **Clock & Timezone** | Strict Indian Standard Time (**IST / UTC+5:30**) synchronization across all runners, loggers, and timestamps. |
| **REQ-SYS-04** | **Persistence Engine** | SQLite 3 (built-in standard library) with WAL (Write-Ahead Logging) compatibility. Database file: `portfolio.db`. |
| **REQ-SYS-05** | **Cockpit HTTP Server** | Local TCP port `8080` binding exclusively to `127.0.0.1` (localhost). Non-routable to external networks. |
| **REQ-SYS-06** | **Filesystem Partitioning & 24h Naming** | Decoupling of reports and logs: Reports in `reports/YYYY/MM/DDMMYYYY/` formatted strictly as `interval_HHMM.md` / `interval_HHMM.html` (standard 24-hour time tag, e.g. `interval_2045.md`, `interval_0902.md`); Logs in `logs/YYYY/MM/DDMMYYYY/`. |

---

## 2. Regulatory & Tax Compliance Requirements

| Requirement ID | Domain | Rule / Compliance Standard | Implementation |
| :--- | :--- | :--- | :--- |
| **REQ-TAX-01** | **Derivatives (F&O)** | Flat **31.20%** F&O Business Income Tax (30% slab rate + 4% Health & Education Cess). | Calculated on gross intraday options decay profit in Section 2. |
| **REQ-TAX-02** | **Swing Equities** | **Section 111A STCG @ 20.80%** (20% base rate + 4% cess) for holdings under 12 months. | Calculated on mark-to-market profits across all 10 Swing assets in Section 4. |
| **REQ-TAX-03** | **Index Pillars** | **Section 111A STCG @ 20.80%** (20% base rate + 4% cess). | Calculated on mark-to-market profits across all 10 Index Pillars in Section 5. |
| **REQ-TAX-04** | **Loss Offsetting** | Tax provision applies strictly to positive gains ($P > 0$). Negative positions incur ₹0.00 tax provision. | Prevents artificial negative tax calculation on losing legs. |
| **REQ-TAX-05** | **2026 Lot Sizes** | NSE Revised 2026 Lot Sizes: **NIFTY = 75**, **BANKNIFTY = 30**. | Strictly enforced in `portfolio.db`, `kite_mcp_server.py`, and test suite. |

---

## 3. Market Data Ingestion & Multi-MCP Layer Requirements

| Requirement ID | Domain | Specification | Behavior |
| :--- | :--- | :--- | :--- |
| **REQ-DAT-01** | **Kite MCP (Primary)** | Zerodha Kite Connect API Level-1 & Level-2 real-time tick ingestion. | Wrapped unconditionally in `ReadOnlyKiteConnectProxy`. |
| **REQ-DAT-02** | **NSE MCP #1 (Secondary)** | NSE MCP #1 streaming via `mcp_live_feed.json`. | Session cookie handshake with homepage warmup to prevent HTTP 403. Honest standby validation when exchange is closed. |
| **REQ-DAT-03** | **NSE MCP #2 (Tertiary)** | NSE MCP #2 querying `https://www.nseindia.com/api/allIndices`. | Primary allIndices query falling back to equity-stockIndices. Honest standby validation when exchange is closed. |
| **REQ-DAT-04** | **Fail-Closed Baseline** | Official exchange closing tape fallback if all network feeds fail. | Clearly labeled as `[STALE - prior close]` to prevent false live claims. |
| **REQ-DAT-05** | **After-Hours Staleness** | 300s freshness enforced during market hours (09:15–15:30 IST); closing tape valid for 18h after hours. | Prevents false staleness drops during 04:30 PM, 08:45 PM, and pre-market runs. |
| **REQ-DAT-06** | **Startup MCP Refresh** | Immediate connection probing and bridge pre-fetch on process launch. | Ensures up-to-date banner and data layer before first interval executes. |

---

## 4. Portfolio Baskets & Risk Management Requirements

| Requirement ID | Component | Specification |
| :--- | :--- | :--- |
| **REQ-PRT-01** | **Index Pillars (Basket A)** | **10 Core Heavyweights**: HDFCBANK (11.6%), RELIANCE (9.2%), ICICIBANK (7.9%), INFY (5.8%), ITC (4.3%), TCS (3.9%), LT (3.6%), AXISBANK (3.2%), KOTAKBANK (2.8%), SBIN (2.6%). Standard allocation: ₹1,00,000 per setup. |
| **REQ-PRT-02** | **Swings (Basket B)** | **10 High-Momentum Swings**: DIXON, HAL, MARUTI, BEL, TRENT, M&M, EICHERMOT, BAJAJ-AUTO, POWERGRID, MAXHEALTH. Standard allocation: ₹1,00,000 per setup. |
| **REQ-PRT-03** | **Two-Stage Safe Floor** | Continuous monitoring against structural safe floors. Spot < Floor triggers `PRE_REMOVAL_WARNING` and logs to `trade_history`. |
| **REQ-PRT-04** | **Options Risk Engine** | Real-time monitoring of strangle wings: Call ITM / Put ITM triggers `CUT_LOSS_AND_ROLL` directive; decay > 75% triggers `HARVEST_PROFIT_AND_ROLL`. |
| **REQ-PRT-05** | **09:15 AM Calibration** | Automated rebalancing of strangle wings around opening spot (Nifty ±250 pts, Bank Nifty ±700 pts) at market open. |
| **REQ-PRT-06** | **Option Greeks & Volatility** | Black-Scholes Greeks calculation: Delta (Δ), Gamma (Γ), Daily & 15-Min Theta (Θ), Vega (ν), and Newton-Raphson IV inversion with Gamma risk classifications. |
| **REQ-PRT-07** | **Penny Quote & BSM Fair Guard** | Rejects illiquid market ticks deviating >75% below theoretical BSM fair value for near-the-money legs; falls back to fair BSM credit. Prevents false defensive hold alerts and artificial -3450% losses. |

---

## 5. Quantitative Technical Directional Engine Requirements

| Requirement ID | Component | Specification |
| :--- | :--- | :--- |
| **REQ-TEC-01** | **RSI Momentum (14)** | Wilder's 14-period RSI calculating overbought (>65), oversold (<35), and centerline 50 momentum bias. |
| **REQ-TEC-02** | **Bollinger Bands (20, 2)** | 20 SMA Middle Band, Upper Band (+2σ), Lower Band (-2σ), %B oscillator position, and bandwidth squeeze detection. |
| **REQ-TEC-03** | **Heikin-Ashi Smoothing** | Candlestick body and shadow evaluation (Green without lower wick = Strong Bullish, Red without upper wick = Strong Bearish, Doji = Consolidation). |
| **REQ-TEC-04** | **Intraday VWAP** | Volume-weighted benchmark assessing institutional order flow control (Bullish above VWAP, Bearish below VWAP, or Equilibrium). |
| **REQ-TEC-05** | **Composite Regime & Skew** | Synthesizes 4-indicator consensus (-100 to +100 score) into actionable strangle skews (`SKEW_PUTS_UP`, `SKEW_CALLS_DOWN`, `SYMMETRIC_STRANGLE`). |
| **REQ-TEC-06** | **Market Radar Section 1** | Embedded markdown & HTML radar table showing live spot, VWAP, RSI, Bollinger Bands, Heikin-Ashi, and Directional Signal. |

---

## 6. Master Timetable & Scheduling Requirements

| Requirement ID | Specification | Details |
| :--- | :--- | :--- |
| **REQ-SCH-01** | **25 Daily Milestones** | Executes intervals from 09:02 AM Pre-Open to 08:45 PM Overnight Macro Regression. |
| **REQ-SCH-02** | **Mid-Day Startup Seeding** | When launched mid-day, automatically pre-seeds all already-elapsed milestones in `executed_today` to prevent catch-up bursts. |
| **REQ-SCH-03** | **Holiday Awareness** | Reads `holidays_YYYY.json` dynamically with monthly auto-refresh; suspends triggers on exchange holidays. |
| **REQ-SCH-04** | **Pre-Fetch Window** | Probes MCP connections and pre-refreshes bridge data 60–120 seconds before every scheduled milestone. |
| **REQ-SCH-05** | **Staged Countdown** | Idle (>120s): 30s sleep; Approaching (60–120s): single log; Final (<60s): 5-second countdown heartbeats. |

---

## 7. Notification & Distribution Requirements

| Requirement ID | Channel | Constraints & Rules |
| :--- | :--- | :--- |
| **REQ-NOT-01** | **Push Notifications** | Strictly capped under **200 UTF-8 bytes** (`assert byte_len <= 200`). Trims with ellipsis if exceeded. |
| **REQ-NOT-02** | **Milestone Emails** | Dispatches multipart email (`.md` text + styled `.html` cockpits as attachments) via SMTP SSL (Port 465). |
| **REQ-NOT-03** | **Test Mode Email** | Running `--test` automatically dispatches the diagnostic email with `[DIAGNOSTIC TEST]` tag unless `--no-email` is set. |
| **REQ-NOT-04** | **Dynamic Subject Line Intelligence** | Subject line dynamically adapts across 3 phases: (1) `Recon: HIT/MISS` at 09:02/09:15, (2) `Trend: DIRECTION` during market hours, and (3) `Next Open: BIAS` after-hours. |

---

## 8. Reporting, Structural Layout & Audit Presentation Requirements

| Requirement ID | Domain | Specification | Details & Enforcement |
| :--- | :--- | :--- | :--- |
| **REQ-REP-01** | **Mandatory In-Table Total Rows** | Every active trade table must conclude with an in-table bold summary row. | Implemented for: `TOTAL / OPTIONS BOOK` (capital, margin, gross P&L, tax, net P&L), `TOTAL / INDEX PILLARS` (capital, gross P&L, 20.80% STCG, net P&L, cushion), `TOTAL / SWING EQUITIES` (capital, gross P&L, 20.80% STCG, net P&L, net return %), and `TOTAL / PORTFOLIO GREEKS` (net delta, gamma, daily/15m theta, vega). |
| **REQ-REP-02** | **Executive Top-Level Ledgers** | Active trade positions and combined portfolio totals anchored at the top. | Market Radar is followed immediately by active trading books (Options, Index Pillars, Swings) and `### COMBINED PORTFOLIO CAPITAL & P&L TOTALS` for rapid executive assessment. |
| **REQ-REP-03** | **Bottom Informational Appendix** | Reference and benchmark tables segregated at report bottom. | `### QUANTITATIVE BENCHMARKS & INFORMATIONAL REFERENCE (APPENDIX)` houses: (1) Quantitative Option Greeks Matrix, (2) Quantitative Technical Directional Radar, (3) Term-Structure Rollover Pace, (4) Real-Time Macro 3σ Monitor, (5) Quantitative Derivatives & Rollover Surface Intelligence, and (6) Forecast Accuracy, Prediction Error & Continuous Learning Audit. |
| **REQ-REP-04** | **HTML Total Row Shading & Styling** | Highlighted CSS rendering for summary lines. | HTML renderer automatically styles cells containing `**TOTAL`, `**COMBINED`, or `**PORTFOLIO` with `#f8fafc` background fill and `border-top: 2px solid #cbd5e1`. |
| **REQ-REP-05** | **Phase-Aware Intelligence & Learning Banner** | Column 1 adapts dynamically: (1) **Pre-Open Reconciliation** (09:02/09:15), (2) **Intraday Trend & Corridor** (09:30–15:15), and (3) **Overnight Gap Forecast** (15:30/16:30/20:45). Columns 2–4 maintain constant surveillance over learning accuracy, stock directives, and derivatives carry. |
| **REQ-REP-06** | **Explicit Expiry Dates & Target Rollovers** | All options tables and F&O execution directive tickets must state exact contract expiry dates (e.g., `26-Nov-2026`) and explicitly specify rollover target expiries (`03-Dec-2026 (Next Weekly) / 31-Dec-2026 (Monthly)`). | Eliminates strike ambiguity for execution desks. |
| **REQ-REP-07** | **Standard 24-Hour Report Artifact Naming** | All generated interval audit reports, HTML dashboards, and JSON states must strictly adhere to 24-hour military timestamp tags (`interval_HHMM.md`, `interval_HHMM.html`, `interval_HHMM.json`). | Replaces legacy `am`/`pm` strings with standard institutional 24h formats (e.g. `interval_2045.md`, `interval_0902.md`). |

---

## 9. Quantitative Derivatives, Adaptive Thresholds & Closed-Loop Forecasting

| Requirement ID | Domain | Specification | Mathematical Formulation & Rule |
| :--- | :--- | :--- | :--- |
| **REQ-DRV-01** | **Futures Basis & Carry** | Real-time Basis ($F - S$) and Annualized Cost of Carry ($CoC$). | $CoC = ((F - S)/S) \times (365 / \max(1, DTE)) \times 100\%$. Bullish Carry: $>+7.5\%$; Bearish Discount: $<-2.0\%$. |
| **REQ-DRV-02** | **Rollover & Surface** | Expiry Rollover Pace, Max Pain Strike, Net GEX, and 25Δ IV Skew. | Roll% = $(OI_{next} + OI_{far}) / OI_{total} \times 100\%$; Net GEX evaluates dealer long/short gamma regimes. |
| **REQ-MOD-01** | **Fibonacci Anchors** | Calibrated discrete action thresholds based on Fibonacci harmonic ratios. | Base anchors: $+61.8$ (Entry), $+38.2$ (Accumulate), $-23.6$ to $+38.2$ (Hold), $-38.2$ (Trim), $-61.8$ (Exit). |
| **REQ-MOD-02** | **Volatility Elasticity Multiplier** | Dynamic scaling of thresholds via VIX elasticity. | $\mathcal{M}_{vol}(T) = \text{clamp}((VIX/14.5)^{0.35}, 0.786, 1.272)$. Evaluated once daily at session close (04:30 PM / 08:45 PM), preventing intra-day jitter. |
| **REQ-MOD-03** | **6 Discrete Stock Actions** | Maps all 20 assets into unambiguous execution actions. | Actions: `ENTRY`, `PARTIALLY_ACCUMULATE`, `HOLD`, `PARTIALLY_EXIT`, `EXIT`, `FULL_SETTLE`. Hard floor breach forces immediate `EXIT`. |
| **REQ-FCST-01** | **Multi-Factor Overnight Gap Prediction** | Predicts domestic opening gap points ($\widehat{\Delta S}_{gap}$) at 08:45 PM. | Multi-factor institutional synthesis: $\widehat{\Delta S}_{\text{gap}} = 0.30 \cdot \text{GIFT}_{\text{spread}} + 0.15 \cdot \text{Basis} + 0.15 \cdot \text{Macro} + S_{\text{Heavyweights}} (\pm 30\text{p}) + S_{\text{Futures}} (\pm 20\text{p}) + \Delta_{\text{VWAP}} (\pm 30\text{p}) + S_{\text{PCR}} (\pm 12\text{p}) - \text{IV}_{\text{skew}} + \mu_{\text{bias}}$. Eliminates flat-equilibrium blindspots. |
| **REQ-FCST-02** | **Morning Reconciliation & Learning** | Evaluates forecast at 09:02 AM / 09:15 AM pre-open equilibrium. | Computes Directional Hit (1/0), Amplitude Accuracy %, Composite Success Score (CSS %), and exponential bias update $\mu_{err}$. |
| **REQ-FCST-03** | **09:10 AM Locked Equilibrium & Directive Surveillance** | Audits pre-market order matching convergence and directive migrations. | Measures convergence velocity $\mathcal{V}_{auction} = (S_{9:10} - S_{9:02})/S_{9:02} \times 100\%$, GIFT anticipation spread, and detects pre-bell action flips (e.g. `HOLD` ➔ `ENTRY`). |
| **REQ-SQL-01** | **Zero-Data-Loss SQLite Persistence** | Automated backup, WAL mode, compound B-tree indexing. | Ensures sub-50ms query latency; preserves all 20 assets, options legs, and trade history across schema upgrades. |

---

## 10. Security & Safety Invariants (Non-Negotiable)

| Invariant ID | Rule | Description |
| :--- | :--- | :--- |
| **INV-SEC-01** | **Strict Read-Only Brokerage** | All mutating Kite Connect methods (`place_order`, `modify_order`, `cancel_order`, `exit_order`, `place_gtt`, etc.) raise `PermissionError`. SuTrAna can NEVER place orders. |
| **INV-SEC-02** | **Dashboard Path Isolation** | `SafeDashboardHandler` whitelists only designated HTML/JSON dashboards and `/reports/` tree. Hard-blocks access to `.env`, `*.py`, `portfolio.db`, and `logs/`. |
| **INV-SEC-03** | **Credential Protection** | API keys and app passwords must reside exclusively in `.env` and must never be committed to git or exposed in client responses. |

---

## 11. Python Package Dependencies (`requirements.txt`)

```text
# Core runtime & HTTP
python-dotenv>=1.0.0
requests>=2.31.0

# Numerical data structures (optional / utility)
pandas>=2.1.0
numpy>=1.26.0

# Market Data & Broker Connectors (locked in strict read-only mode)
kiteconnect>=5.0.1
fastmcp>=0.1.0

# AI Qualitative Synthesis
google-genai>=0.1.0
```

---

## 12. Architecture Backlog (Pending Execution)

| Requirement ID | Domain | Specification | Details & Planned Implementation |
| :--- | :--- | :--- | :--- |
| **REQ-TODO-01** | **JIT Atomic Tick Ingestion** | Eliminate the 60–120s pre-fetch latency gap. | Repurpose $T-60\text{s}$ pre-fetch solely as connection warm-up; enforce an atomic Just-in-Time fresh tick pull at the exact execution second ($T=0\text{s}$) across indices, equities, and options simultaneously. |
