# ENH-13: Bank Nifty Live Option Chain OI, Net GEX, Max Pain & Futures Basis

**Status:** `COMPLETE` (Implemented & Audited `2026-12-04`)  
**Owner:** SuTrAna Core Pipeline  
**Files in Scope:** `kite_mcp_server.py`, `mobile_desktop_runner.py`, `derivatives_engine.py`, `trading_automation_engine.py`, `tests/test_sutrana.py`

---

## 1. Problem Statement & Observed Gaps (`2026-12-04`)
In `current_interval.md` (Section 5 — *Quantitative Derivatives & Rollover Surface Intelligence*), **NIFTY 50** has live option-chain metrics (`PCR 1.09`, `Net GEX +18.50`, `Max Pain 25,750`), whereas **BANK NIFTY** displays:
- `PCR (OI): —`
- `Net GEX: —`
- `Max Pain: 45,000` (stale/lowest-strike artifact when `oi=0` or NSE HTTP fails)
- `Futures Basis`: falls back to `round(banknifty_spot + 110.0, 2)` when `banknifty_fut` is absent from `mcp_live_feed.json`.

### Root Cause
1. `refresh_mcp_bridge()` in `mobile_desktop_runner.py` only calls `fetch_nifty_option_chain_with_oi()` for NIFTY and never fetches a Bank Nifty option chain with live Kite `quote` OI.
2. `run_interval()` (`mobile_desktop_runner.py:1742-1765`) calls `fetch_option_chain_mcp("BANKNIFTY", limit=8, timeout=5)` synchronously during report assembly without batching Kite `mode="quote"` OI, so when NSE HTTP is throttled or instruments carry `oi=0`, `bn_pcr_oi` stays `None` and `bn_max_pain` collapses to `45,000`.
3. `Strike OI Matrix` and `PROACTIVE_CALL_DEFENSE` for Bank Nifty legs currently reuse Nifty's `strike_oi_analysis` rather than Bank Nifty's own Call/Put walls and unwinding signals.

---

## 2. Target Architecture & Implementation Steps

### Step 1 — Generalize Option-Chain + Futures Fetcher (`kite_mcp_server.py`)
- Refactor `fetch_nifty_option_chain_with_oi()` into a shared helper `fetch_index_option_chain_with_oi(underlying="NIFTY"|"BANKNIFTY", spot_price, expiry=None, num_strikes=8, timeout=8)` (keeping `fetch_nifty_option_chain_with_oi` as a backwards-compatible wrapper):
  - Strike step: `50` for `NIFTY`, `100` for `BANKNIFTY`.
  - Filter strikes strictly within `ATM ± (num_strikes * step)` so far-OTM / `45,000` artifacts never enter Max Pain.
  - Batch-query Kite Remote MCP `mode="quote"` for live `last_price`, `oi`, `volume`, and `depth`.
- Fetch live `NIFTY` and `BANKNIFTY` near-month futures quotes (`NFO:NIFTY<YYMMM>FUT`, `NFO:BANKNIFTY<YYMMM>FUT`) in `refresh_mcp_bridge()` so `nifty_fut`, `banknifty_fut`, `nifty_fut_oi`, and `banknifty_fut_oi` are real market values instead of `+35` / `+110` defaults.

### Step 2 — Bridge Persistence (`mobile_desktop_runner.py`)
- In `_bridge_fetch_derivatives_and_chain()`:
  - Fetch `banknifty_option_chain` alongside `option_chain` (with same-day section freshness under `section_timestamps["banknifty_option_chain"]`).
  - Persist `banknifty_fut` and `banknifty_fut_oi` into `mcp_live_feed.json`.
- In `run_interval()`:
  - Replace the ad-hoc `fetch_option_chain_mcp("BANKNIFTY")` block (`L1741-1765`) with `mcp_data.get("banknifty_option_chain", [])`.
  - Compute `bn_pcr_oi`, `bn_max_pain` (only when total CE+PE OI > 0; otherwise `None` → `—`), `bn_net_gex`, and `bn_strike_oi_analysis = derivatives_engine.analyze_strike_oi_matrix(bn_chain, banknifty_spot, step=100.0, num_strikes=5)`.
  - Pass `bn_strike_oi_analysis` into `PROACTIVE_CALL_DEFENSE` / roll surveillance for `BANKNIFTY` legs while keeping `NIFTY` legs on Nifty's OI matrix.

### Step 3 — Reporting & Surface Audit (`trading_automation_engine.py`, `derivatives_engine.py`)
- Display `bn_pcr_oi`, `bn_net_gex`, and `bn_max_pain` cleanly in Section 5 (`—` when `NO_DATA`, never `45,000`).
- Include Bank Nifty Call/Put walls in the `Quantitative Derivatives & Rollover Surface` and `current_interval.json`.

---

## 3. Verification & Acceptance Criteria
1. **No `45,000` Max Pain artifact:** When Bank Nifty OI is unavailable or zero, `bn_max_pain` is `None` (`—` in report).
2. **Live Bank Nifty OI metrics:** When `banknifty_option_chain` has live OI around spot `64,300`, `bn_pcr_oi`, `bn_net_gex`, `bn_max_pain`, and `bn_strike_oi_analysis` populate accurately within `±800` pts of spot.
3. **Unit Tests (`tests/test_sutrana.py`):** Add `test_79_banknifty_option_chain_oi_max_pain_and_futures_basis` covering live chain parsing, `oi=0` guard (no `45,000` fallback), and Bank Nifty-scoped OI wall analysis; all `79/79` tests must pass.
