# ENH-14: Multi-Horizon Options Book (`W0 / W1 / M1 / M2 / M3`), Paper Tracking, Monitoring & Embedded Feedback Loop

**Status:** `COMPLETE` (Phases 1–3 Implemented & Audited `2026-12-04`)  
**Owner:** SuTrAna Core Pipeline  
**Files in Scope:** `portfolio_manager.py`, `rollover_transition_analyzer.py`, `interval_feedback_loop.py`, `forecast_engine.py`, `kite_mcp_server.py`, `mobile_desktop_runner.py`, `trading_automation_engine.py`, `report_html_renderer.py`, `tests/test_sutrana.py`

---

## 1. Objective & Design Principle
Eliminate ambiguity across **active trading**, **paper/shadow tracking**, and **market-structure monitoring** across all five expiry horizons (`W0`, `W1`, `M1`, `M2`, `M3`), while embedding the closed-loop feedback engine into every horizon so each horizon's realized/paper decay and containment accuracy continuously calibrate future strike selection and roll decisions.

### Horizon Execution Matrix (Explicit Mode Separation — NIFTY & BANKNIFTY)
> **NSE Contract Availability:** **NIFTY** has both weekly (`W0`, `W1`) and monthly (`M1`, `M2`, `M3`) expiries. **BANKNIFTY** has **monthly-only expiries** per NSE rules (`exchange_specs.py`), so Bank Nifty participates in **`M1` (`ACTIVE`), `M2` (`PAPER`), and `M3` (`MONITOR_ONLY`)** (`W0`/`W1` are N/A for Bank Nifty).

| Horizon | Target DTE | NIFTY Role | BANKNIFTY Role | Entry / Exit Rules | Feedback Loop Embedding |
| :--- | :---: | :--- | :--- | :--- | :--- |
| **W0 (Current Weekly)** | `0–7d` | `🟢 ACTIVE` | *N/A (Monthly only)* | Existing anti-churn strangle rules (`|Δ| ≥ 0.35`, `50%` symmetric profit harvest, Tier-1/Tier-2 stops) + optional **`W0 → W1` calendar roll** when `DTE ≤ 1` or `|Δ| ≥ 0.40`. | Realized/MTM theta velocity, roll count, and containment feed `self_healing["width_scale"]` and `W0→W1` calendar preference. |
| **W1 (Next Weekly)** | `8–14d` | `🧪 PAPER` (promotable) | *N/A (Monthly only)* | Opens & marks virtual/live strangle from `WK1_NEXT` forecast strikes (`build_forward_horizon_analysis`); auto-exits at `50%` credit decay, `2.0x` stop, or expiry rollover. | Tracks `W1` theta capture efficiency, containment rate, and adjusts `WK1_NEXT` `safety_multiplier`. |
| **M1 (Near-Month)** | `15–40d` | `🧪 PAPER` (promotable) | `🟢 ACTIVE` | BANKNIFTY monthly strangle (`M1`) is `ACTIVE` (with `M1 → M2` calendar roll option); NIFTY `M1_MONTHLY` is tracked as `PAPER` and promotable to `ACTIVE`. | Tracks multi-week theta carry vs realized volatility (`VIX_REGIME`) for both underlyings and updates `M1` `safety_multiplier`. |
| **M2 (~1.5m Far)** | `41–75d` | `🧪 PAPER` | `🧪 PAPER` | Opens & marks virtual strangle from live `M2` quotes for **both NIFTY and BANKNIFTY** (`50%` decay / `2.0x` stop / `M2 → M1` graduation); **never** mixes into real F&O P&L unless promoted. | Tracks `M2` term-structure carry, containment rate, and macro OI wall shifts; feeds `M2 → M1` graduation readiness. |
| **M3 (~2.5m Far)** | `76–120d` | `👁️ MONITOR_ONLY` | `👁️ MONITOR_ONLY` | **Monitoring only** for **both NIFTY and BANKNIFTY** — never enters live or paper trades (illiquid far-month spreads). Tracks macro OI walls, tail-risk skew, and 2–3M rollover pace. | Feeds macro tail-risk & rollover pace into `Composite Directional Score` and can trigger **`M2` / `M1` promotion to `ACTIVE`** on high-conviction macro signals. |

---

## 2. Non-Breaking Guardrails (Zero Regression Guarantee)
1. **Backwards-Compatible DB Schema (`portfolio.db`):**
   - Add `horizon_tag TEXT DEFAULT 'W0'` and `execution_mode TEXT DEFAULT 'ACTIVE'` to `options_legs` and `options_realized_trades` via idempotent `ALTER TABLE` (existing rows automatically remain `'W0'` / `'ACTIVE'`).
   - Add a dedicated `paper_horizon_legs` table (separate from `options_legs`) so **paper/shadow P&L never mixes into real F&O margin, real tax calculations (`31.20%`), or real `options_realized_trades`**.
2. **Clear Visual & JSON Separation:**
   - Every table row in Table 2.1 (`Active`), Table 2.3 (`Paper / Shadow Multi-Horizon`), and Table 4 (`Term Structure & Rollover`) carries an explicit badge: `🟢 ACTIVE`, `🧪 PAPER`, or `👁️ MONITOR_ONLY`.
   - `current_interval.json` keeps `options_net` / `portfolio_total_net` strictly for `ACTIVE` real legs, and exposes `paper_horizon_book` + `horizon_feedback_metrics` separately.
3. **Feature-Flagged Rollout:**
   - `ENABLE_PAPER_HORIZON_TRACKING` (default `true` in Phase 2)
   - `ENABLE_CALENDAR_ROLL_W0_TO_W1` (default `false` until explicitly enabled or `DTE <= 1` tested rule is verified)
   - `ENABLE_AUTO_PROMOTION` (default `false` — emits `🚀 PROMOTE_TO_ACTIVE` alert/email first; set `true` for autonomous `PAPER → ACTIVE` entry)
   - `ACTIVE_HORIZON_ALLOCATION` (default `{"W0": 1.0, "W1": 0.0, "M1": 0.0}` for NIFTY so existing `W0` sizing is 100% unchanged until user opts in).

### 2B. Horizon Promotion & Graduation Engine (`PAPER → ACTIVE`)
To ensure profitable opportunities on `W1`, `M1`, and `M2` are never missed as dates pass or market signals align, two deterministic promotion paths are defined:

1. **Time-Based Rollover Graduation (Calendar Progression):**
   - As calendar days advance (`M2 → M1` at `DTE ≤ 35`, `M1 → W1` at `DTE ≤ 14`, `W1 → W0` at `DTE ≤ 7`), any `PAPER` leg whose expiry enters the active horizon window is evaluated for graduation.
   - If the `PAPER` setup is profitable/contained (`decay_pct ≥ 0` and spot inside `Put Wall .. Call Wall`), it graduates to `ACTIVE` (opening a live `ACTIVE` leg at current Kite quote when `ENABLE_AUTO_PROMOTION=true`, or emitting a `🚀 TIME_GRADUATION_READY` directive).
2. **Signal-Based Opportunistic Promotion (High-Conviction Edge):**
   - Even while a contract sits in `PAPER` (`W1`, `M1`, or `M2`), it qualifies for immediate `SIGNAL_PROMOTION` when **all** four gates pass:
     1. **Feedback-Proven Edge:** `horizon_feedback_stats` shows `sample_count ≥ 5`, `containment_win_rate ≥ 70%`, and `avg_decay_pct > 0`.
     2. **Macro / Volatility Opportunity:** Either `VIX ≥ 16.5` (`HIGH_VOL_EXPANSION` fat OTM credit) **or** range-bound equilibrium (`|Composite Directional Score| ≤ 30`) **or** `M3` macro OI wall / rollover-pace shift confirms an asymmetric structural edge.
     3. **Liquidity & Quote Guard:** Live Kite quote is present (`ltp > 0`) and bid-ask spread ≤ `2.5%` (preventing illiquid far-month fills).
     4. **Margin Headroom:** Active F&O margin utilization `< 80%` of total F&O capital cap.
   - **`M3` Signal Role:** `M3` itself remains `MONITOR_ONLY`, but when `M3` OI walls + rollover pace trigger Gate 2, the engine promotes the liquid **`M2` or `M1`** contract instead so we capture the move without `M3` slippage.

---

## 3. Phased Implementation Plan

### Phase 1 — Live Term-Structure OI + Mode Badges + Schema Migration (Safe Foundation — `COMPLETE`)
- **`kite_mcp_server.py` & `rollover_transition_analyzer.py`:**
  - Generalize `fetch_forward_horizon_chains(underlying="NIFTY"|"BANKNIFTY", spot_price, ...)` so forward chains (`M1`, `M2`, `M3` for both underlyings + `W0`/`W1` for NIFTY) are fetched via Kite Remote MCP.
  - Wire live `fetch_forward_horizon_chains()` OI/volume into Table 4 (`W0 / W1 / M1 / M2 / M3`) instead of static baseline numbers (`142,500`, `86,400`, etc.), tagging each row `LIVE_CHAIN` vs `BASELINE_ESTIMATE` when offline.
  - Add `Mode` column (`ACTIVE` / `PAPER` / `MONITOR_ONLY`) to Table 4 so every horizon's role is unmistakable.
- **`portfolio_manager.py`:**
  - Idempotent migration adding `horizon_tag` & `execution_mode` to `options_legs` / `options_realized_trades`, plus `paper_horizon_legs` & `horizon_feedback_stats` tables.
- **Test (`test_80`):** Verify schema migration preserves existing `W0` legs, Table 4 renders explicit mode badges and live forward-chain OI when present, and falls back cleanly without breaking `test_01..test_79`.

### Phase 2 — Paper/Shadow Horizon Engine (`W1`, `M1`, `M2`) & Embedded Feedback Loop (`COMPLETE`)
- **`portfolio_manager.py` & `mobile_desktop_runner.py`:**
  - Auto-open `PAPER` strangles on `W1` (`WK1_NEXT`) and `M1` (`M1_MONTHLY`) (and optional `M2` benchmark) using live Kite option-chain quotes from `build_forward_horizon_analysis()` (strictly skipping if live quote is absent — never synthetic).
  - Mark `paper_horizon_legs` to live Kite quotes every 15m; auto-exit at `50%` credit harvest, `2.0x` hard stop, or expiry settlement.
  - Render **Table 2.3 — Paper / Shadow Multi-Horizon Tracker** cleanly separated from Table 2.1/2.2.
- **`interval_feedback_loop.py`:**
  - Extend `evaluate_self_healing_feedback()` and `forward_horizon_learning` to aggregate per-horizon metrics (`W0`, `W1`, `M1`, `M2`): containment win-rate, average theta decay %, roll frequency, and VIX-regime performance.
  - Dynamically tune per-horizon `safety_multiplier` and emit `HORIZON_LEARNING` directives (e.g., recommending `W0 → W1` calendar roll when `W0` gamma losses exceed `W1` paper theta stability).
- **Test (`test_81`):** Verify `PAPER` legs open/mark/exit without affecting `ACTIVE` F&O margin/tax, and verify feedback loop updates per-horizon `safety_multiplier`.

### Phase 3 — Optional Active `W1`/`M1` Allocation & `W0 → W1` Calendar Rolls (`COMPLETE`)
- **`portfolio_manager.py` & `mobile_desktop_runner.py`:**
  - Add `target_expiry` parameter to `rebalance_or_roll_strangle()` so a tested `W0` wing (`DTE <= 1` or `|Δ| >= 0.40` under `HIGH_VOL_EXPANSION`) can roll **out in time to `W1`** (calendar roll) when `ENABLE_CALENDAR_ROLL_W0_TO_W1=true`.
  - Support configurable active margin split across `W0 / W1 / M1` when `ACTIVE_HORIZON_ALLOCATION` is enabled.
- **Test (`test_82`):** Verify `W0 → W1` calendar roll closes the `W0` leg as `ROLLED_CALENDAR_W1` and opens the replacement leg on `W1` expiry with valid live quote and lot size.

---

## 4. Acceptance Criteria
1. **Zero Regression:** All `79/79` existing tests pass unchanged before and after each phase.
2. **Zero Ledger Mixing:** `PAPER` and `MONITOR_ONLY` horizons never alter real `ACTIVE` F&O P&L, tax (`31.20%`), or margin totals.
3. **Closed-Loop Learning:** Every 15m interval updates per-horizon containment & decay stats in SQLite and feeds them back into strike width and roll guidance.
