# Project flaws — SuTrAna (v19)

**Workspace:** `trade-analysis/latest`  
**Reviewed:** 18 November 2026  
**Evidence:** Python modules, `portfolio.db` / `portfolio_state.json`, `mcp_live_feed.json`, and `reports/2026/11/18112026` (including `current_interval.md`).

This is an audit of **code and produced reports**, not a trading recommendation.

## Core failure

The pipeline **formats a live-looking desk report around frozen seed data**. It is not marked to market.

The 18 Nov **04:30 PM** report still prints **Nifty 25,291.10 / Bank Nifty 61,575.90** — the **16 Nov** close in `mcp_live_feed.json` — under “NSE LIVE SETTLEMENT & REAL-TIME BENCHMARK TELEMETRY”. Option premiums, heavyweight spots, and swing prices match the SQLite seed from 15 Nov, not 18 Nov tape.

Labels say live MCP / official tape. The numbers do not move with the market.

## Snapshot from the 18 Nov 04:30 PM report

| Surface | What it claims | What it actually is |
|---|---|---|
| Index radar | Live Nifty / Bank Nifty | 16 Nov official close (`25,291.10` / `61,575.90`) |
| Options book | Intraday strangle + ₹2,295.86 net | Same four seed legs as `portfolio_state.json` (15 Nov) |
| Term structure | Exchange OI / PCR / carry | Literals in `rollover_transition_analyzer.py`; W0 DTE still `2d`; M2 and M3 both `2027-01-25` |
| Dashboard | `LIVE DATA CONNECTED` | Static 02:30 PM mock in `webapp_dashboard.html` |

## Counts

| Severity | Count |
|---|---|
| Critical | 8 |
| High | 9 |
| Medium | 6 |
| **Total** | **23** |

---

## Critical

### C1. Fallback prices are frozen 16 Nov closes, labeled as live tape

**Where:** `kite_mcp_server.py` (`get_spot_indices_impl`), `mcp_live_feed.json`, `current_interval.md`

When Kite and NSE HTTP fail, the engine returns Nifty **25,291.10** / Bank Nifty **61,575.90**. The 18 Nov 04:30 PM report uses those exact numbers and still claims real-time telemetry.

**Impact:** Every interval after the feed dies reprints a two-day-old close as if it were the current print.

### C2. Web-search and broker providers never fetch market data

**Where:** `trading_automation_engine.py` — `WebSearchMarketDataProvider`, `BrokerAPIDataProvider`

`get_spot_indices()` hardcodes Nifty **25,044.65** / Bank Nifty **59,741.25** (comment: 09-Nov-2026). `BrokerAPIDataProvider` prints “connected successfully” then returns the same constants. `parse_web_closing_data` exists but is never called.

**Impact:** The documented “web search fallback until broker API” path is a stub. Setting `BROKER_API_KEY` does not produce live quotes.

### C3. Portfolio spots and option premiums are never marked to market

**Where:** `portfolio_manager.py`, `mobile_desktop_runner.py` (`run_interval`)

`run_interval` reads SQLite legs and never calls `update_spot` or `get_strangle_chain_impl`. Seeded DIXON **12,992**, HAL **4,610**, HDFCBANK **1,794.50** are unchanged across 18 Nov reports. Options stay at **9.80 / 11.40 / 34.50 / 40.20**.

**Impact:** P&L, decay, floor status, and “50% breakeven lock” are computed on stale seed rows.

### C4. NSE MCP #2 Bank Nifty is a hardcoded default, not a quote

**Where:** `kite_mcp_server.py` NSE MCP #2 branch

Only NIFTY 50 is requested. `bnifty` is initialized to **61,518.50** and only overwritten if that same payload happens to contain BANKNIFTY. The MCP #2 options path returns call **9.80** / put **11.40** and logs SUCCESS.

**Impact:** Backup “live” feed can mix a real Nifty print with a fake Bank Nifty and fake option LTPs.

### C5. Tax and harvest figures are applied to paper, unrealized books

**Where:** `TaxAndCapitalCalculator`, `CanonicalReportAssembler`, 18 Nov reports

STCG **20.8%** and F&O **31.2%** are multiplied onto mark-to-market (including DIXON’s unrealized loss shown as `+₹-2,996`). Indian F&O is business income on realized books, not a per-interval withholding. Losses do not offset.

**Impact:** Net cash / ROI in every report is not a tax-correct ledger.

### C6. Rollover / OI / PCR / carry are simulated constants

**Where:** `rollover_transition_analyzer.py` (`analyze_term_structure`)

Call/put OI, turnover crores, DTE (**2 / 8 / 16 / 44 / 71**), and futures refs (**+38.5 / +82.0** pts) are literals. `simulated_oi_feed` is unused. The 18 Nov table still shows W0 DTE **2d** and M2/M3 both **2027-01-25**.

**Impact:** The term-structure section looks institutional and is not connected to NSE OI.

### C7. Local HTTP server exposes the working directory, including `.env`

**Where:** `mobile_desktop_runner.py` (`start_local_dashboard`), port **8080**

`TCPServer("", 8080)` + `SimpleHTTPRequestHandler` serves the cwd. `.env` holds mail app password and API keys. There is no `.gitignore`.

**Impact:** Anyone who can hit localhost:8080 (or a bound LAN interface) can download secrets and `portfolio.db`.

### C8. Dashboard is a static mock, not the engine

**Where:** `webapp_dashboard.html`

Hardcoded `intervalsData` / `optionsData` / `swingsData` (Trent, 02:30 PM sample). The LIVE DATA CONNECTED badge is decorative. The scrubber interpolates missing intervals by falling back to interval 22.

**Impact:** The cockpit contradicts SQLite and the markdown reports.

---

## High

### H1. Interval numbering collides and the 15-minute clock can skip

**Where:** `mobile_desktop_runner.py` — `MASTER_TIMETABLE`, `run_scheduler_loop`

09:02 is interval **0**; **15:15, 15:30, 04:30, and 08:45** all claim `#25/25` (29 events). Trigger requires exact `HH:MM`. LLM waterfall (12s timeout × many models) plus 30s sleep can jump past a minute.

**Impact:** Missed slices and duplicate “final” audits.

### H2. Two holiday calendars disagree; Muhurat is treated as a full cash day

**Where:** `trading_automation_engine.py` `known_holidays_2026` vs `NSE_HOLIDAYS_2026` in the runner

Engine: Good Friday **2026-04-03**, Id-Ul-Fitr **2026-03-20**, no Mahashivratri/Ganesh. Runner: Good Friday **2026-03-27**, Mahashivratri **2026-02-17**, Ganesh **2026-09-14**, no Id. **08 Nov Muhurat** is a full 09:02–15:30 timetable.

**Impact:** Holiday guard can run or halt the wrong session depending on which module is asked.

### H3. Lot size and strike books are wrong for 2026 NSE specs

**Where:** portfolio seed; `execute_0845pm_analysis.py`; `kite_mcp_server.py` (`lot_size=25`)

Nifty lot **25** and Bank Nifty **15** in the live DB; the 08:45 script uses **65** and **30**. Current NSE index lots are **75 / 30**. Seeded 25,500/25,100 weekly was **17 Nov** expiry; 18 Nov reports still book it.

**Impact:** Gross harvest is off by a multiple, and expired contracts keep accruing “decay”.

### H4. Pre-removal, 50% stop lock, and “CLEAR” watchlist are display-only

**Where:** `portfolio_manager.get_swing_assets`; `CanonicalReportAssembler.assemble_report`

Floor breach mutates a dict in memory and is not written back. Section 6A is a literal: `Status CLEAR — Zero active structural safe floor breaches`. Macro Brent/DXY/US10Y are hardcoded.

**Impact:** The two-stage protocol in the rules doc is not executed.

### H5. Overnight gap model is Pearson of five invented rows

**Where:** `execute_0845pm_analysis.py`; `FullSpectrumTradingEngine.execute_0845pm_global_pipeline`

`macro_historical_data` is five hand-written `{macro_shift, gap_pts}` pairs. Gift Nifty **25,218** and closes **25,144.30** are constants from **13 Nov**. No DXY/Brent/yields API.

**Impact:** Opening-band directives are not a regression on live macros.

### H6. Settled options are rewritten ACTIVE during cash hours without new prices

**Where:** `portfolio_manager.get_options_legs`, `_get_market_phase`

If action is `CLOSED_SETTLED` and status `SETTLED`, market hours flip them to `ACTIVE_TRACKING` / `ACTIVE`. Premiums stay at last seed. `date.today()` is used instead of IST.

**Impact:** Intraday reports can present a closed weekly book as a live strangle.

### H7. Read-only Kite lock is optional; Firebase PUT has no auth

**Where:** `kite_mcp_server.py` (`ReadOnlyKiteConnectProxy`); `portfolio_manager._maybe_sync_firebase`

`KITE_READ_ONLY=false` wraps the raw `KiteConnect`. Firebase sync is an unauthenticated HTTP PUT of the full book if `FIREBASE_SYNC_ENABLED=true`. Gemini key is placed in the URL query string.

**Impact:** A mis-set env var can place live orders. A public Firebase URL becomes a writable dump of positions.

### H8. Report assembler keys and demo data do not match production schema

**Where:** `trading_automation_engine.py` `__main__` close test; `CanonicalReportAssembler.build_options_matrix_table`

Close-test legs use `margin` / `capital`; assembler reads `margin_required_inr` / `capital_inr` (default ₹1,00,000). HDFC in `execute_0845pm_analysis.py` is **808/804** while SQLite uses **1,712/1,794** (split-inconsistent).

**Impact:** Standalone scripts and the live runner can print different capital and prices for the same ticker.

### H9. `assert` on push size can abort the whole interval

**Where:** `CanonicalReportAssembler.assemble_report`; `execute_0845pm_analysis.py`

`assert byte_len <= 200` raises `AssertionError`. A long rupee total or note kills report write, HTML, and email for that slice.

**Impact:** The 200-byte rule is a crash, not a trim (`dispatch_native_alert` already truncates).

---

## Medium

### M1. Import side effect and dead “ALL VERIFICATIONS PASSED”

**Where:** `trading_automation_engine.py` module tail

`print("ALL VERIFICATIONS PASSED SUCCESSFULLY.")` sits outside `if __name__ == "__main__"`. There is no `tests/` directory. The verification block writes sample files and uses `/workspace/scratch/bundle_v5/`.

**Impact:** Importing the engine always prints success. There are no automated tests.

### M2. HTML KPI parser falls back to a different session’s numbers

**Where:** `report_html_renderer.py` (`convert_report_markdown_to_html`)

Defaults: Nifty **₹25,299.35**, options net **+₹2,295.86**, session date **Thursday 12-November-2026**, generation timestamp **“Real-Time Finality”**. Regex often misses current radar lines.

**Impact:** Email HTML header can disagree with the markdown body.

### M3. macOS notification builds a shell string from market text

**Where:** `dispatch_native_alert`

`os.system(...)` only escapes double quotes in the osascript payload.

**Impact:** Hostile ticker/status text could break out of the osascript string.

### M4. NSE HTTP scrape has no cookie jar; failures are silent

**Where:** `refresh_mcp_bridge`; `log_telemetry` `except Exception: pass`

Requests go to `nseindia.com/api` without a session cookie handshake. Log file writes and HTML conversions swallow exceptions.

**Impact:** Feed outages look like a quiet cascade to the 16 Nov baseline.

### M5. Heavyweight “cushion delta” is an unexplained 0.1 factor

**Where:** `build_heavyweights_table`; `webapp_dashboard.html`

`(spot - floor) * (weight/100) * 0.1` is labeled pts. HDFC 18 Nov shows **+0.98 pts** on an **84.50** rupee cushion.

**Impact:** Index-point contribution is not a real Nifty points estimate.

### M6. Docs, templates, and runtime versions disagree

**Where:** `README.md` (v19); `.env` header (v15); `mobile_setup.sh` (v9); no `requirements.txt`

README describes dual Antigravity NSE MCPs. Runtime “MCP #1” is a JSON file; “MCP #2” is NSE HTTP. `pandas` / `numpy` are imported; setup only installs `requests` and `python-dotenv`.

**Impact:** Fresh install and operator mental model do not match the code.

---

## Recommended fix order

1. **Stop claiming live data.** Fail the interval when quotes are stale. Never substitute **25,291.10** (or any prior close) under a LIVE / MCP SUCCESS log.
2. **Mark the book to market.** Drive stocks and option LTPs from a real quote API into `portfolio.db` each slice. Drop expired weekly legs. Use current NSE lot sizes (Nifty **75**, Bank Nifty **30**).
3. **Separate accounting from telemetry.** Report last price vs prior close. Compute tax only on realized lots. Remove the hardcoded CLEAR / macro / OI grids until they have feeds.
4. **Lock the runtime down.** Do not serve `.env` on port 8080. Keep Kite read-only unconditional. Add a `.gitignore` and a real `requirements.txt`.

---

## Related files

| Path | Role |
|---|---|
| `mobile_desktop_runner.py` | Scheduler, email, dashboard HTTP, NSE refresh |
| `kite_mcp_server.py` | Quote cascade and hardcoded settlement fallback |
| `trading_automation_engine.py` | Report assembly, tax math, stub data providers |
| `portfolio_manager.py` | SQLite book (not updated by the runner) |
| `rollover_transition_analyzer.py` | Simulated term structure |
| `llm_market_analyst.py` | Commentary waterfall |
| `report_html_renderer.py` | Markdown → email HTML |
| `webapp_dashboard.html` | Static cockpit |
| `execute_0845pm_analysis.py` | Overnight script with frozen 13 Nov inputs |
| `env_config_template.txt` | Config template (do not commit real `.env`) |
