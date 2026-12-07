# Potential enhancements — SuTrAna

**Depends on:** [`FLAWS.md`](FLAWS.md)  
**Scope:** Work that is worth doing **after** quotes, books, tax, calendar, and security are honest. Do not layer these on the current seed-data pipeline.

This is an engineering backlog, not a promise that any strategy will make money.

## Prerequisite (from FLAWS.md)

Until these are true, enhancements will just produce more convincing fiction:

1. Interval fails closed when the quote feed is stale; no prior-close disguised as LIVE.
2. `portfolio.db` is marked to market every slice (cash spots and option LTPs).
3. Expired contracts are dropped; lot sizes match the live NSE contract.
4. Tax is computed only on **realized** lots, with losses allowed to offset.
5. `.env` is not served on port 8080; Kite stays read-only unless a separate, explicit write path exists.

---

## 1. Data plane

### 1.1 Single quote adapter with source provenance

Replace the Kite → JSON file → NSE scrape → hardcoded close cascade with one adapter that returns:

- last, bid, ask, previous close, exchange timestamp
- `source` (`KITE` | `NSE_HTTP` | `BHAVCOPY`)
- `as_of` (IST) and `max_age_sec`

Every report radar line should print `as_of` and source. If `max_age_sec` is exceeded, the interval writes a **STALE** report and skips P&L.

### 1.2 Session cookie / official dump for NSE

NSE JSON endpoints need a cookie handshake or a documented official dump (bhavcopy, option chain CSV). Keep scrape as optional, not as “MCP #2 SUCCESS”.

Post-close, ingest the day’s bhavcopy so 03:30 / 04:30 numbers match exchange settlement, not the last websocket tick.

### 1.3 Gift Nifty and pre-open indicative

The 09:02 pipeline in the protocol is real once data exists:

- Gift Nifty last vs NSE previous close → gap pts / %
- NSE pre-open IEP (indicative equilibrium) at ~09:02–09:07
- Store both; do not overwrite cash LTP with Gift

Use this only to **annotate** the opening band, not to invent strangle fills.

### 1.4 Options chain, not four seed wings

Each session:

- Resolve current weekly / monthly expiries from the instrument master (Kite `instruments()` or NSE expiry calendar).
- Persist `expiry`, `strike`, `ce|pe`, `tradingsymbol`, `lot_size`, `instrument_token`.
- Pull OI, volume, IV, and LTP for the actual booked strikes plus ATM ± n.

Then the rollover table can use **real** OI share, PCR, and DTE instead of literals.

### 1.5 Macro feed with 3σ bands

For 08:45 PM only, pull DXY, Brent, US 10Y (and Gift) from a named API. Store a rolling window. Flag a shock when the move exceeds the protocol thresholds (e.g. Brent > $2.50, 10Y > ±12 bps, DXY > ±0.85%). Pearson-on-five-rows goes away.

---

## 2. Portfolio and lifecycle (the protocol, implemented)

### 2.1 First-class legs and lots

Schema additions (SQLite):

- `options_legs`: `underlying`, `expiry`, `strike`, `option_type`, `lots`, `lot_size`, `entry_time`, `entry_prem`, `status`
- `stocks`: keep callout/floor/target; add `qty`, `realized_qty`, `realized_pnl`
- `fills`: append-only executions (even if filled by hand and typed in)

P&L = `(entry - mark) * lot_size * lots` for short premium, using **booked** lots, not a default 25.

### 2.2 Two-stage pre-removal that actually persists

On each mark:

1. Spot `<` safe floor → write `PRE_REMOVAL_WARNING` + `warning_interval_id`.
2. Still below floor at the next 04:30 (or 02:15 tactical window) → `CLOSED` with reason `FLOOR_BREACH`.
3. Recovery above floor before that → clear warning.

Section 6A of the report should be **queried** from this state, never a hardcoded `CLEAR`.

### 2.3 50% strangle harvest as a state machine

Track `total_decay_pct` from **entry premium**, not from a frozen `prev_prem`.

- `< 50%`: `HOLD`
- `≥ 50%`: `BREAKEVEN_LOCK` (stop conceptually at entry; still read-only unless you add a broker write module)
- Interval decay vs 4–5% band is **observational**, not a fill.

Roll `prev_prem := curr_prem` after each slice so interval decay is real.

### 2.4 Independent callout clocks

`days_active` from callout date in **IST**, including only session days if you want “trading days active”. Heavyweights should be the real top-N index weights (refreshed, not two tickers).

### 2.5 Manual fill CLI that the runner respects

`portfolio_manager.py add/remove` should be the only way paper lots enter the book until Kite write is deliberately built. Export `portfolio_state.json` **after every interval** so `portfolio_db_viewer.html` stays in sync.

---

## 3. Accounting and tax (honest ledgers)

### 3.1 Split mark-to-market vs realized

Every table needs two columns:

- **Unrealized P&L** (no tax)
- **Realized P&L** (eligible for tax note)

Stop prefixing losses with `+₹`. Floor target progress at 0% or show “below target”, not `-17.7% Met`.

### 3.2 Tax as a year-to-date provision, not a 15-minute withholding

- Equity delivery: STCG 20.8% **on realized gains** for holdings &lt; 12 months; LTCG rules if you later hold ≥ 12 months.
- F&O: treat as business income **at session/year close**, using the operator’s slab (do not hardcode 31.2% as if it were TDS).
- Allow F&O losses to offset F&O gains inside the year.

Label it **provision**, not “cash in hand”.

### 3.3 Capital and margin that match the broker

Pull Kite `margins()` / `positions()` in read-only mode and reconcile vs SQLite. Report **actual SPAN + exposure**, not ₹60,000/₹65,000 placeholders.

---

## 4. Scheduling and reports

### 4.1 Unique interval IDs and catch-up

- One ID per timetable row (09:02 = 0 … 08:45 = 28), not four rows labeled `#25/25`.
- Trigger on `now >= scheduled_ts` and `id not in executed_today`, not exact `HH:MM` equality.
- Run LLM **after** files are written, or in a worker, so a slow model cannot skip the next slice.
- Trim push payloads; never `assert`.

### 4.2 One holiday calendar, NSE-sourced

Load `holidays_YYYY.json` (or NSE circular) at process start. Muhurat is a **special window** (e.g. 18:15–19:15), not a full 09:15–15:30 cash session. Weekend + holiday → settlement-only report, no fake ticks.

### 4.3 Report variants by clock

Keep the 6-section shell, but fill sections from the clock:

| Time | Extra content |
|---|---|
| 09:02 | Gift vs prior close, IEP, planned wings (unfilled until 09:15) |
| 09:15–15:15 | Live strangle MTM + interval decay |
| 15:30 | Settlement vs last tick; realized vs unrealized |
| 16:30 | Bhavcopy, volume vs 21-EMA, optional top-10 scan |
| 08:45 | Macro window + **forecast labeled as forecast** |

### 4.4 HTML KPIs from structured JSON, not regex

Emit `interval_HHMM.json` alongside `.md` / `.html`. The renderer and dashboard should read JSON. Delete the fallback Nifty **25,299.35** defaults.

### 4.5 Dashboard reads the same JSON

`webapp_dashboard.html` should fetch `current_interval.json` + `portfolio_state.json` on a timer. Badge text = quote source + age (`LIVE 12s ago` / `STALE 2h`). Scrubber lists files that **exist** under `reports/YYYY/MM/DDMMYYYY/`.

---

## 5. LLM layer

- Send a **structured summary** (spots, decay, floors, source, as_of), not the full markdown novel.
- Instruct: do not invent prices or recompute tax.
- Persist which model answered; if all fail, use a template that only restates JSON fields (no “healthy theta velocity” fiction).
- Daily Gemini cap should be **on disk**, not in process memory.

---

## 6. Security and operations

- `.gitignore`: `.env`, `portfolio.db`, `logs/`, `mcp_live_feed.json` if it can contain tokens.
- Dashboard binds `127.0.0.1` and serves only `reports/`, `webapp_dashboard.html`, `portfolio_db_viewer.html`, `current_interval.*`.
- Firebase: only with auth; or drop it.
- `requirements.txt` with pins (`python-dotenv`, `kiteconnect`, `pandas`, `numpy`, `fastmcp` optional).
- Tests: holiday calendar, lot P&L, stale-quote fail-closed, interval catch-up, tax on realized-only, expiry categorization DTE.
- Windows notifications via a proper library, not `os.system` on macOS.

Keep **read-only Kite as the default product**. A future `place_order` module should be a separate script, extra confirmation flag, and never imported by the reporter.

---

## Suggested sequence

| Phase | Outcome |
|---|---|
| A | Fail-closed quotes + MTM SQLite + no `.env` on :8080 |
| B | Real expiries/lots, persisted lifecycle, realized vs unrealized tax |
| C | JSON-backed reports/dashboard, unique interval IDs, NSE holiday file |
| D | Gift/IEP, bhavcopy close, live OI term structure, macro 3σ |
| E | Tests, pinned deps, optional read-only Kite positions/margins |

Phase A–B close [`FLAWS.md`](FLAWS.md). Phases C–E are the enhancements above.

---

## 7. Risk Bucket Classification (implemented — ENH-17)

A three-way `Risk Bucket` is now computed for every stock decision via [`trade_classifier.py`](trade_classifier.py):

| Action directive(s) | Bucket |
|---|---|
| `ENTRY`, `PARTIALLY_ACCUMULATE` | **AGGRESSIVE** |
| `PARTIALLY_EXIT`, `FULL_SETTLE` | **CONSERVATIVE** |
| `HOLD`, `DEFENSIVE_TRIM`, anything else | **SAFE** |

### 7.1 Where it surfaces

1. **Markdown / HTML report table** — `render_markdown_decisions_table()` now emits a **“Risk Bucket”** column (the last cell of each row). `parse_markdown_table_to_html()` renders each bucket as a CSS pill:
   - `.pill.aggressive` — red
   - `.pill.conservative` — green
   - `.pill.safe` — blue

2. **KPI banner** — `render_intelligence_banner()` adds a summary line under Stock Directives:
   `{aggressive_cnt} Agg • {conservative_cnt} Cons • {safe_cnt} Safe`

3. **Downstream dashboards** — each decision dict carried in `kpis["stock_decisions"]` now includes `"risk_bucket"` (set in `mobile_desktop_runner.py`), so JSON consumers can filter/sort without re-parsing markdown.

### 7.2 Current portfolio distribution

- **SAFE**: 8 positions (tight cushions on swings)
- **CONSERVATIVE**: 1 position (`M&M`, `DEFENSIVE_TRIM`, thin cushion)
- **AGGRESSIVE**: 1 position (`MARUTI`, `PARTIALLY_ACCUMULATE`)

### 7.3 Partial profit‑take for option legs (ENH follow‑through)

The canonical `action_engine.py` now has an intermediate profit‑take tier:

| Decay captured | Action | Reason |
|---|---|---|
| `≥ 50%` | `HARVEST` | `Decay >= 50%` |
| `≥ 30%` (but `< 50%`) | `HARVEST` | `Decay >= 30%` *(new: allows earlier exit instead of staying `HOLD` until 50%)* |
| `< 30%` | `HOLD` | `Inside safe corridor` |

This prevents profitable short‑option legs from being stuck at `HOLD` while waiting for the full 50% decay threshold. The intermediate tier is **urgent** (generates push alerts just like the 50% tier) and the reason text distinguishes the two thresholds for downstream consumers.

### 7.3 Partial profit‑take for option legs (ENH follow‑through)

The canonical `action_engine.py` now has an intermediate profit‑take tier:

| Decay captured | Action | Reason |
|---|---|---|
| `≥ 50%` | `HARVEST` | `Decay >= 50%` |
| `≥ 30%` (but `< 50%`) | `HARVEST` | `Decay >= 30%` *(new: allows earlier exit instead of staying `HOLD` until 50%)* |
| `< 30%` | `HOLD` | `Inside safe corridor` |

This prevents profitable short‑option legs from being stuck at `HOLD` while waiting for the full 50% decay threshold. The intermediate tier is **urgent** (generates push alerts just like the 50% tier) and the reason text distinguishes the two thresholds for downstream consumers.

