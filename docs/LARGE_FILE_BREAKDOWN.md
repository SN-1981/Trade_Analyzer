# Large-File Radar & Breakdown (2026-12-21)

Measured through 2026-12-21 22:23 IST (daemon killed). Sizes drift — `current_interval.json` is rewritten every
interval, `portfolio.db` grows with every decision row, logs grow with every run (bytes below are exact; MiB figures may differ from earlier decimal-MB readings, e.g. 26.8 MB ≈ 25.9 MiB).
Method: per-key JSON serialized sizes, SQLite row counts + column-byte estimates, log-line parsing.

## State-Write-Retry Lock Pressure (§1)
Log line 540: `[STATE_WRITE_RETRY] atomic_write_json retry 1/3 after 0.1s: [WinError 5] Access is denied … portfolio_state.json`
OneDrive lock contention: `current_interval.json` (~27 MiB) is rewritten every interval, driving the `STATE_WRITE_RETRY` retries and the `atomic_write_json` access-denied errors.

## Radar

| # | File | Size (bytes) | Status | Target |
|---|------|-------------:|--------|--------|
| 1 | current_interval.json | 27,188,257 | BROKEN DOWN | ENH-20 |
| 2 | portfolio.db | 2,850,816 | BROKEN DOWN | ENH-22 |
| 3 | logs/2026/12/20261215/telemetry_20261215.log | 4,569,453 | BROKEN DOWN | ENH-21 |
| 4 | logs/2026/12/20261216/telemetry_20261216.log | 603,381 | BROKEN DOWN | ENH-21 |
| 5 | scratch/sa34/baseline_ruff.json | 1,626,204 | DELETE candidate | housekeeping |
| 6 | scratch/sa34/current_ruff.json | 1,595,106 | DELETE candidate | housekeeping |
| 7 | scratch/sa34/baseline/ruff.log | 1,340,810 | DELETE candidate | housekeeping |
| 8 | logs/2026/12/20261221/telemetry_20261221.log | 98,446 | BROKEN DOWN | ENH-21 |
| 9 | logs/2026/12/21122026/telemetry_21122026.log | 92,159 | BROKEN DOWN | ENH-21 |
| 10 | logs/2026/12/21122026/feedback_journal_21122026.json | 137,766 | BROKEN DOWN | ENH-15 |

## 1. current_interval.json — 25.9 MiB (largest file in the repo)

**Breakdown:** 65 top-level keys. `prev_kpis` alone is 4,510,551 compact-serialized bytes
(**99.2%**); the other 64 keys total ~40 KB (spot scalars, P&L, feedback snapshots, ladders).

**Root causes (two, multiplicative):**
1. **Unbounded recursive snapshot chain** — `mdr_phases/phase_render_and_dispatch.py:309-316`
   loads the ENTIRE previous `current_interval.json` and embeds it with
   `interval_kpis.setdefault("prev_kpis", prev_kpis)` **without stripping the previous
   snapshot's own `prev_kpis`**. Measured: **117 generations nested** (deepest node
   timestamp `02:00 PM`, ~8 trading days carried forward); each interval adds one
   generation (~38 KB compact).
2. **Pretty-print amplification** — `state_io.py` `atomic_write_json` writes with
   `indent=2` (line 49): 4.55 MB compact becomes 27.2 MB on disk (~6x).

**Consumers read depth-1 only:** `report_html_renderer.py:864`, `report_html_renderer_v2.py:465`,
`report_priority_layer.py:431,679`, `one_minute_report.py:161` each do
`kpis["prev_kpis"][scalar]`. Nothing ever reads the 116 deeper generations.

**Operational cost:** ~27 MB re-serialized and atomic-renamed through OneDrive every
interval; source of `STATE_WRITE_RETRY` (WinError 5) lock pressure; read by the health
watchdog every 300 s.

**STATE_WRITE_RETRY evidence (2026-12-21):** log line 540 —
`[STATE_WRITE_RETRY] atomic_write_json retry 1/3 after 0.1s: [WinError 5] Access is denied … portfolio_state.json`.
Direct confirmation that `current_interval.json` size drives OneDrive lock contention
on every interval write. See `docs/INCIDENT_2026-12-21_daemon_kill.md` for the 22:23 IST
daemon kill and the 22:27:34 APPCRASH (c0000005) that followed the same evening's
watchdog cascade.

**Fix (ENH-20):** strip the nested `prev_kpis` before embedding (persist depth ≤ 1) →
steady-state ≤ 0.5 MiB with indent=2 (~80 KB if compact); size no longer grows with age.

## 2. portfolio.db — 2.72 MiB

**Breakdown (column bytes ≈ 1.84 MB total; remainder is page overhead, indexes, freelist):**

| Table | Bytes | Rows | B/row |
|---|---:|---:|---:|
| stock_decision_matrix | 1,513,966 | 8,861 | 171 |
| derivatives_snapshot | 63,656 | 556 | 114 |
| decision_log | 63,095 | 206 | 306 |
| daily_market_snapshot | 31,433 | 252 | 125 |
| options_legs | 28,237 | 150 | 188 |
| chain_summary | 17,284 | 268 | 64 |
| options_realized_trades | 13,813 | 111 | 124 |
| forward_strike_forecasts | 7,458 | 56 | 133 |
| iv_snapshot | 6,835 | 132 | 52 |
| forecast_ledger | 6,179 | 47 | 131 |
| 9 further tables | < 3,800 each | — | — |

**Root cause:** `stock_decision_matrix` (per-stock × per-interval decision audit) is **54%**
of column payload, grows unbounded, never pruned.

**Fix (ENH-22):** retention policy (keep newest N sessions), `DELETE` + `VACUUM` on the
08:45 PM official close; steady-state < 1.5 MiB; report history within kept sessions intact.

## 3–4. Telemetry logs — 4.36 MiB (15 Dec), 0.58 MiB (16 Dec)

**20261215.log:** 37,948 lines (1,520 JSON + 36,428 plain).
| Slice | Bytes | Share |
|---|---:|---:|
| plain [PORTFOLIO DB] | 1,361,673 | 29.8% |
| plain [FEEDBACK_LOOP] | 383,695 | 8.4% |
| plain [FILE_WRITTEN] | 198,650 | 4.3% |
| plain [MARK_TO_MARKET] | 149,768 | 3.3% |
| plain [EMAIL_STATUS] | 144,248 | 3.2% |
| plain [QUOTE_FAILURE_SKIP] | 137,712 | 3.0% |
| plain [PUSH_ALERT] | 111,579 | 2.4% |
| plain [HEARTBEAT] | 91,839 | 2.0% |
| plain [MCP_BRIDGE_REFRESH] | 86,744 | 1.9% |
| plain other | 421,728 | 9.2% |
| JSON HEALTH_WATCHDOG | 315,953 | 6.9% |
| JSON RESOURCE_MONITOR + CONFIG_DRIFT + PROMETHEUS_METRICS | 13,963 | 0.3% |

**20261216.log:** same shape but HEALTH_WATCHDOG JSON is **45%** (271,679 B of 603,381 B) —
watchdog noise dominates quiet days.

**Root causes:**
1. **Test-run pollution** — the pytest suite writes into the daemon's telemetry log:
   `[PORTFOLIO DB] Pre-migration automated snapshot created at ...\Temp\pytest-of-sunil\pytest-72\...`
   (1.36 MiB in one day; lines visibly duplicated).
2. **HEALTH_WATCHDOG noise** — post-close freshness thresholds ignore session state, so
   every close produces a warning cascade up to `sustained unready` ERROR once per episode.
3. **No rotation/compression.**

**Fix (ENH-21):** (a) suppress telemetry under pytest; (b) log the pre-migration snapshot
notice once per path / DEBUG; (c) size-based rotation (> 5 MiB rolls over, keep 1 compressed
generation); (d) session-aware `health_watchdog.evaluate_health()` (skip feed/interval
freshness outside market hours).

**2026-12-21 daemon-kill day artifacts (duplicate date folder naming — `20261221` vs `21122026`):**
- `logs/2026/12/20261221/telemetry_20261221.log` (98,446 B)
- `logs/2026/12/21122026/telemetry_21122026.log` (92,159 B)
- `logs/2026/12/21122026/feedback_journal_21122026.json` (137,766 B)

The two folders use inconsistent date formats for the same calendar day (2026-12-21), indicating a
logging path inconsistency (YYYYMMDD vs DDMMYYYY naming).

## 5–7. scratch/sa34 artifacts — 4.35 MiB total (DELETE candidates)

| File | Bytes | Content |
|---|---:|---|
| scratch/sa34/baseline_ruff.json | 1,626,204 | 1,946 ruff findings (SA-34 baseline) |
| scratch/sa34/current_ruff.json | 1,595,106 | 1,958 ruff findings (post-extraction state) |
| scratch/sa34/baseline/ruff.log | 1,340,810 | 33,783-line ruff console output |

SA-34 merged 2026-12-20 (ADR-002) — parity gates are closed. `scratch/` is untracked by
git, so deletion is permanent but trivially reproducible (re-run `ruff check`).
**Action: delete all three.**

## Appendix — source monoliths (context; not on this radar)

`portfolio_manager.py` 3,950 lines; `mobile_desktop_runner.py` 3,166 (facade);
`trading_automation_engine.py` 2,344; `kite_mcp_server.py` 2,287; `forecast_engine.py` 1,446;
`report_html_renderer_v2.py` 1,188; `report_html_renderer.py` 1,139; `interval_feedback_loop.py`
911; `options_greeks.py` 799. The 11 `mdr_phases/` seams total ~2,290 lines — see
`adr/ADR-002-modularize-source-files.md` and `scratch/sa34/MODULE_MAP.md`.

**Reports growth (unbounded, no retention policy):** Hundreds of per-interval markdown/HTML
artifacts (20–48 KB each) written by the daemon on every run, stored under `reports/` with
no rotation or retention policy. Each interval produces dozens of HTML/JSON/MD files
(e.g. `interval_1445.html` 125,855 B, `interval_1445_live_one_minute.html` 83,837 B);
cumulative disk growth continues until a cleanup policy is added.

*Action:* create a size-based rotation (> 5 MiB rolls over, keep 1 compressed generation)
and a daily purge of `reports/` older than N days.

**ADR-002 drift note:** its table lists `phase_derivatives_and_feedback.py` at 244 lines,
but the file is an empty 4-line docstring stub — the implementation lives in
`mdr_phases/phase_render_and_dispatch.py` (also the site of the NameError fixed in commit
`ac65bf6`). Correct the ADR-002 table when next touched.

