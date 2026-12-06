# ENH-17: Closing Auction Session (CAS) and VWAP Expiry Settlement (effective Mon 7 Dec 2026)

**Status:** `IN PROGRESS` (04-Dec-2026): CAS-1 and CAS-2 implemented; CAS-3 to CAS-5 open
**Owner:** SuTrAna Core Pipeline
**Files in scope:** `exchange_specs.py`, `portfolio_manager.py` (`settle_expiring_options`, session phases), `mobile_desktop_runner.py` (timetable, expiry block, subject), `trading_automation_engine.py`, `report_html_renderer.py`, `kite_mcp_server.py`, `tests/`
**First impacted expiry:** Tuesday **8 Dec 2026** (Nifty weekly). The legs expiring that day settle under the new rule.

---

## 1. The rule change (what is verified and what is not)

Sources: NSE circulars of 6 Nov 2026 and SEBI's 15 Oct 2026 framework, as reported by Zerodha, Kotak Neo, Business Standard and Angel One; plus the summary supplied by you.

| Topic | From 7 Dec 2026 | Status |
|---|---|---|
| Cash market, all stocks (including CAS stocks) | Continuous trading until **15:30** (CAS stocks used to stop at 15:15) | Verified |
| Closing Auction Session (CAS) | After 15:30, for about 10 minutes (sources say 15:30 to 15:40; your note says start 15:31 with a random end between 15:38 and 15:40). The auction price sets the **official closing price** of eligible stocks. | Window bounds verified; exact start and random-end rule: confirm against the NSE circular |
| Expiring F&O settlement price | **No longer the CAS close.** Stock F&O: VWAP of the underlying across exchanges over **15:00 to 15:30**. Index F&O: the index value **recomputed from the constituents' VWAPs over the same window**. | Verified |
| Consequence | The final settlement value of an expiring index contract **can differ from the index's official closing value** (which still comes from the CAS). | Verified |
| Index F&O hours | Trade until **15:45** (was 15:40). On expiry day the **expiring** index contracts stop at **15:30**; later expiries run to 15:45. | Verified (Zerodha) |
| Stock F&O hours | Until **15:45**, including expiry days (no early stop) | Verified (NSE summary); your note agrees |
| Post-close cash session | 15:50 to 16:00 at the official close (reported by one source) | Single source |
| Broker MIS square-off (Zerodha) | Equity 15:25, F&O 15:26 | From your note; not independently verified |
| Unexecuted limit/iceberg order transfer into CAS | From 8 Feb 2027 | Not relevant to this system |

**Worked VWAP example (from your note, applied to the window).** For each trade in 15:00 to 15:30, multiply price by quantity, add them up, and divide by total quantity. Example: 100 shares at ₹200, 300 at ₹202, 600 at ₹204 gives (20,000 + 60,600 + 122,400) / 1,000 = **₹203.00**, while the last trade (₹204) would have been the "close". For an index, SEBI applies the same idea at constituent level: take each stock's window VWAP, then compute the index value with the normal index formula using those VWAPs instead of last prices.

## 2. Why this matters for SuTrAna (impact map)

| # | Where | Today | Problem from 7 Dec | Fix (work package) |
|---|---|---|---|---|
| 1 | `portfolio_manager.py` `settle_expiring_options` (~1858) | Settles expired legs at **intrinsic value from whatever spot the run passes** (index close), no check that the spot is fresh or belongs to the expiry date | Wrong basis (close vs VWAP settlement). Also unsafe today: see todo V-54 | CAS-2 |
| 2 | `mobile_desktop_runner.py` expiry block (~1458-1471) | Books settlement at 15:30 or later using live spot; a 15:15 "terminal square-off" branch | At 15:30 neither the settlement price nor the official close exists | CAS-2, CAS-4 |
| 3 | `MASTER_TIMETABLE` and labels (~2980, 3013) | "03:15 PM Terminal Square-Off", "03:30 PM Cash Market Close" | Cash trades to 15:30; official close appears after the auction (about 15:40) | CAS-4 |
| 4 | `portfolio_manager.py` session phases (~2242-2244) | Phase boundaries at 15:30 and 15:40 | F&O now runs to 15:45; expiring index contracts stop 15:30 | CAS-1 |
| 5 | `exchange_specs.py` | Lot sizes and expiry dates only | No effective-dated session or settlement rules | CAS-1 |
| 6 | Reports | No expiry-day mechanics section | Reader cannot see that settlement is not the close | CAS-5 |
| 7 | Data | `daily_market_snapshot` stores closes only | No place to record the exchange's final settlement price per expiry | CAS-2 |

## 3. Work packages

### CAS-1: Rules as data (S)
Add effective-dated rules to `exchange_specs.py`: `session_times(trading_date, expiring)` (cash close, CAS window, F&O close for expiring and non-expiring index contracts), `settlement_basis(expiry_date)` returning `INDEX_CLOSE` before 2026-12-07 and `CONSTITUENT_VWAP_30M` on or after, and `is_cas_regime(date)`.
**Acceptance:** tests for 4 Dec (old rule), 7 Dec and 8 Dec (new rule); expiring contracts end 15:30, others 15:45.

### CAS-2: Safe settlement pipeline (M), the urgent one
- `settle_expiring_options` accepts an explicit `settlement_prices` mapping per underlying (the exchange-published final settlement price for that expiry date) and a `data_status`.
- It **refuses to book** when the data is stale or missing, when the spot is not tied to the expiry date, or when the basis is `CONSTITUENT_VWAP_30M` and no published settlement price is supplied. Such legs stay ACTIVE and are marked `PENDING_SETTLEMENT` with an alert.
- New table `expiry_settlement` (expiry_date, underlying, price, source, status `PROVISIONAL` or `FINAL`, recorded_at). Booking uses only `FINAL`.
- A CLI flag and environment entry to supply the published price (`--settlement-price NIFTY=<value>`), because NSE publishes it after the close and the exact feed format must be confirmed.
**Acceptance:** a feed-down run books nothing; a run with a supplied price books at that price; a leg that expired on an earlier date is settled with that date's price or stays pending.

### CAS-3: Window VWAP estimator for display only (M, optional)
During 15:00 to 15:30 on expiry days, estimate the settlement value from 1-minute bars: window VWAP per constituent = sum(typical price × volume) / sum(volume), then the index formula with those VWAPs. This is **labelled an estimate** and is never used for booking. It lets the report show "estimated settlement vs your strikes" during the window.
**Acceptance:** matches a hand calculation on a fixture; marked `ESTIMATE` everywhere.

### CAS-4: Timetable and labels (S)
Relabel 03:15 and 03:30 milestones (no "terminal square-off" for expiring legs unless you decide to keep it as your own exit rule); mark the 03:30 close as **provisional** from 7 Dec and treat the 04:30 PM and 08:45 PM runs as the official-close runs; move F&O session boundaries to 15:45 (expiring index contracts 15:30).
**Decision for you:** keep a self-imposed exit time on expiry day (for example 15:20 to stay clear of the VWAP window), or hold to settlement.

### CAS-5: Report changes (S)
On expiry days add a **Settlement mechanics** block: basis (close vs window VWAP), status (PENDING, PROVISIONAL, FINAL), published price when available, and the estimate from CAS-3 when it exists.

### CAS-6: Runbook for the first two days (S)
- **Mon 7 Dec:** new hours start; check the 03:30 milestone labels and that nothing books settlement.
- **Tue 8 Dec (first expiry under the new rule):** legs expiring that day stay pending after the close until the published settlement price is entered or fetched; confirm P&L only after that.

## 4. Open questions to close before 8 Dec
1. Exact CAS start (15:30 or 15:31) and the random end time. Does not change settlement, only labels.
2. Where and when NSE publishes the final settlement price for **weekly** index options, and in what format, so it can be fetched automatically.
3. Expiry exit policy: **Closed (05-Dec-2026)** — hold expiring legs to official VWAP settlement (no self-imposed early square-off).
4. Broker square-off times for your broker (the 15:25/15:26 figures are Zerodha's).

## 5. Progress (05-Dec-2026)

| Package | Status | Notes |
|---|---|---|
| CAS-1 Rules as data | ✅ | `exchange_specs.py`: `settlement_basis`, `session_times`, `official_close_time`, `is_cas_regime`; tests for 4 Dec, 7 Dec, 8 Dec |
| CAS-2 Safe settlement | ✅ | `settle_expiring_options` books only against a trustworthy price; `PENDING_SETTLEMENT` otherwise; `expiry_settlement` table; `settlement_prices.json` and `--settlement-price` entry; date-specific prices. **Provisional fallback** (added after 7 Dec, still open): when no published VWAP price exists for a same-day expiry with a healthy post-close feed, the exchange closing price is used with source `CLOSING_PRICE_PROVISIONAL` (flagged WARN `EXPIRY_SETTLEMENT_WARN`). |
| CAS-3 VWAP estimator | ✅ | `exchange_specs.compute_constituent_window_vwap` & `estimate_index_vwap_settlement` (display-only `ESTIMATE`, never used for booking; verified by `test_105`) |
| CAS-4 Timetable and labels | ✅ | `V-57`: `PortfolioManager._get_market_phase`, `mobile_desktop_runner.get_schedule_description`, and `trading_automation_engine` use `exchange_specs.session_times`; 03:30 PM marked `PROVISIONAL`, 04:30 PM / 08:45 PM `OFFICIAL_CLOSE`, F&O 15:45 (`15:30` expiring) |
| CAS-5 Report block | ✅ | `V-56` forecast withholding & `NO_DATA` tech radar done; `CanonicalReportAssembler.build_settlement_mechanics_section` renders expiry-day basis, status (`PENDING`/`FINAL`), published price, and display-only `ESTIMATE` (`test_105`) |
| CAS-6 Runbook | ✅ | in the todo, section 10.16a |

**Entering the published price:** create `settlement_prices.json` beside the runner, for example `{"2026-12-08": {"NIFTY": 25040.0}}`. The next interval run records it and books the pending legs.

