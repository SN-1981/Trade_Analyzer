# UNIVERSAL NIFTY & BANK NIFTY AUTOMATION INTERFACE & DATA PIPELINE PROTOCOL
## Fully Updated & Consolidated Protocol Rules (10-Nov-2026 Release)

### 1. OPERATIONAL SCHEDULE PIPELINE
- **09:02 AM IST | Pre-Open Analysis:** Opening directional gauge mapping via Gift Nifty and pre-open indicative equilibrium discovery (updated from 09:00 AM to allow 2-minute order book price discovery).
- **09:15 AM - 03:30 PM IST | Intraday Options Matrix:** 15-minute quarter-hour intervals targeting 4.0% - 5.0% premium decay per interval.
- **02:15 PM IST | Tactical Surveillance Window:** Pre-close trend audit and tactical stop/exit executions in liquid markets.
- **03:15 PM IST | Pre-Rollover Settlement Audit:** Auditing closing match volume dynamics prior to terminal close.
- **03:30 PM IST | Cash Market Close:** Final cash settlement and terminal strangle harvest.
- **04:30 PM IST | Post-Market Rollover Spectrum:** Closing match volume profiling (>3.5x vs 21-EMA) and Top 10 Stocks Forecast Matrix.
- **08:45 PM IST | Overnight Global Sentiment Pipeline:** Multi-variable macro regressions (DXY, Brent, US 10Y Yields) for next-day gap forecasts.

### 2. CORE ARCHITECTURAL PRINCIPLES
1. **Separation of Concerns:** Mobile push notifications strictly under 200 bytes. Heavy analytical grids stored in local markdown cache.
2. **Dynamic Asynchronous Lifecycles:** No arbitrary fixed lookbacks (e.g. T-3). Every stock and option tracks independently from its unique callout timestamp until target achievement or floor breach.
3. **Two-Stage Graceful Pre-Removal Protocol:** Assets are never dropped abruptly. They are placed in `PRE_REMOVAL_WARNING` probation for one reporting cycle before formal de-weighting.
4. **Data-Grounded Floor Verification:** Floor breaches are audited through objective volume profiling and derivative mechanics, rejecting subjective macro rationalizations.
5. **50% Strangle Harvest Rule:** Moving stop-losses to 09:15 AM entry price (breakeven) the moment cumulative decay reaches 50%.
6. **Frozen 6-Section Reporting Architecture:** Canonical reporting structure locked across all runs.

### 3. DATA PROVIDER ARCHITECTURE: WEB SEARCH FALLBACK & BROKER API
1. **Pre-Broker API Web Search Provider:** Until direct broker socket connections (Kite / Upstox / Breeze) are linked via API keys, the engine routes all data verification through the `WebSearchMarketDataProvider`.
2. **Anti-Simulation Holiday Guard:** The engine executes a mandatory pre-session sanity check against the official NSE holiday calendar. If an exchange holiday (e.g., Diwali Balipratipada) or weekend is detected:
   - All intraday 15-minute simulation loops are automatically halted.
   - The engine locks reporting strictly to the latest verified official closing settlement.
   - The system forbids generating synthetic ticks during non-trading sessions.
3. **Automated Search Query Construction:** Generates standardized keyword queries across official NSE circulars, closing bell summaries, and bhavcopy data to ground all pricing matrices in real exchange numbers.
4. **Seamless Broker API Toggle:** The `UnifiedMarketPipeline` automatically shifts to `BrokerAPIDataProvider` once `BROKER_API_KEY` and `BROKER_ACCESS_TOKEN` environment variables are detected.

### 4. CAPITAL TRANCHES & STATUTORY INDIAN TAXATION (STCG & F&O RULES)
1. **Minimum Capital Allocation Tranches:**
   - **Basket B Equity Delivery Swings:** Standard retail allocation tranche of ₹1,00,000 per setup.
   - **Basket A Index Options Strangles:** Standard 1-Lot SPAN + Exposure Margin requirement (~₹1,15,000 to ₹1,35,000 per index pair).
2. **Indian Statutory Tax Compliance:**
   - **Equity Delivery STCG (Section 111A):** 20.0% base rate + 4% Health & Education Cess = **20.80% effective rate** on equity delivery held < 12 months (Finance Act 2024).
   - **F&O Derivatives:** Treated as Non-Speculative Business Income, taxed at individual income tax slab rates (30.0% bracket + 4% cess = **31.20% effective rate**).
3. **Mandatory Reporting Metrics:** Every ledger and operational audit must state:
   - Capital Allocated & Actual Capital Deployed (₹).
   - Gross Rupee Profit / Loss (₹).
   - Percentage Progress toward Target Band (e.g. 98.4% Met).
   - Statutory Tax Liability (₹).
   - Post-Tax Net Cash in Hand (₹) and Net ROI (%).

### 5. AUTOMATED EMAIL DISPATCH SCHEDULE
- **09:02 AM IST:** Pre-Open Directional Gauge & Indicative Discovery.
- **12:00 PM IST:** Midday Momentum & Intraday Theta Decay Checkpoint.
- **04:30 PM IST:** Post-Market Rollover Spectrum, Volume Profiling & Top 10 Swings.
- **08:45 PM IST:** Overnight Global Macro Regression & Opening Gap Prediction.
- **Target Dispatch Recipient:** Configured via `TARGET_EMAIL` in `.env`

### 6. STRICT READ-ONLY BROKER & MCP SAFETY PROTOCOL
1. **Zero Capital Mutation Policy:** Zerodha Kite MCP and direct broker connections are hard-restricted to **READ-ONLY telemetry and market data**.
2. **Permitted Read Operations:**
   - Real-time index and equity quote feeds (`ltp`, `quote`, `ohlc`).
   - Derivatives term-structure and options chain discovery (`mode="option_chain"`, `mode="search"`).
   - Read-only portfolio status (`holdings`, `positions`) and order status inspection (`mode="list"`, `mode="history"`).
3. **Prohibited Write Operations (Hard Blocked by Proxy):**
   - Order placement (`place_order`, `mode="place"`), order modification (`modify_order`, `mode="modify"`), order cancellation (`cancel_order`, `mode="cancel"`).
   - GTT trigger placement or deletion (`place_gtt`, `delete_gtt`, `mode="place"`, `mode="delete"`).
   - Mutual fund transactional orders or SIP creation.
   - Any programmatic transaction capable of moving capital or altering live brokerage positions.
4. **Architectural Enforcement:** `ReadOnlyKiteConnectProxy` programmatically intercepts all connection requests, throwing a fatal `PermissionError` on any mutation method. `KITE_READ_ONLY=true` is enforced across all environments.
