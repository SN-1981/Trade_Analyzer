# ENH-18: Reliability, Resilience and Speed

**Status:** `PLANNED` (07-Dec-2026, reviewed against `main` at `366ae13`)
**Owner:** SuTrAna Core Pipeline
**Files in scope:** `mobile_desktop_runner.py` (scheduler, startup, logging), `kite_mcp_server.py` (data access), `portfolio_manager.py` (database), `trading_automation_engine.py`, `tests/`

**How this was reviewed:** fresh clone; 149 of 150 tests pass (the one failure is in section 5). The full 08:45 PM interval was run offline against a copy of an older live-schema database and profiled; the scheduler loop, database locking, corrupted-database and Windows code-page behaviour were each tested with a small script. Items marked *measured* come from those runs; items marked *estimate* are my reasoning and need timing on your machine.

---

## Status Update (08-Dec-2026, current `main`)

| ID | Status | Summary |
|---|---|---|
| **V-61** | **Done** | Each interval is wrapped in try/except (already existed in `run_scheduler_loop`); on ≥2 consecutive failures `dispatch_native_alert("TRADING RUN FAILED (2x): ...")` fires. |
| **V-62** | **Partially Done** | Core: milestone state is persisted via `save_executed_milestones()` with retry/backoff (3 attempts, `fsync`, returns bool); catch-up runs once on start-up. Remaining: (a) weekend gate — catch-up should only run on trading days; (b) 04:30 PM gate — after 16:31 IST, skip the 04:30 PM run. |
| **V-63** | Open (already handled in code) | |
| **V-64** | Open | |
| **V-65** | Open | |
| **V-66** | Open | |
| **V-67** | Partial (milestone file only) | `save_executed_milestones` uses atomic `os.replace`; other state files still direct dumps |
| **V-68** | **Done** | test_40 mock updated to BSM-aligned quote (660.0 instead of 150.0) |

## 1. Showstoppers (fix first)

| ID | Pri | Where | Problem | Evidence | Required fix | Done when |
|---|---|---|---|---|---|---|
| **V-61** | **P0** | `run_scheduler_loop` (`mobile_desktop_runner.py`); `main()` catches only `KeyboardInterrupt` | `run_interval(...)` is called with no exception handling. **One unexpected error in any interval ends the whole runner for the day**; every later interval, including 04:30 PM and 08:45 PM, never runs. | *Measured:* with `run_interval` raising once at 04:30 PM, the scheduler thread ended with that error and no later interval was attempted. | Wrap each interval in try/except: log the traceback, send a "RUN FAILED: <interval>" alert (email and push), mark the interval attempted, and carry on to the next. Count consecutive failures and alert louder after 2. | Test: an error in interval N does not stop interval N+1 |
| **V-62** | **P0** | `run_scheduler_loop`, start-up seeding | After a restart, every milestone more than 2 minutes in the past is marked "already executed" in memory only. If the process dies at 20:40 and you relaunch at 20:50, **the 08:45 PM run is skipped for the day** and nothing tells you. | *Measured* by replicating the rule: relaunch at 20:50 marks both `04:30 PM` and `08:45 PM` as done. | Persist executed milestones per date in an atomically written state file. On start-up, run missed **critical** milestones (04:30 PM, 08:45 PM, and any expiry-day run) once, in order, if they were not completed that day; keep skipping stale morning intervals. Log what was caught up. | Test: kill at 20:40, relaunch at 20:50, 08:45 PM runs once |
| **V-63** | **P0 when output is redirected** | `log_telemetry` and about 34 print/log lines containing `₹`, emoji or arrows; no `reconfigure` anywhere | On Windows, if output is redirected (Task Scheduler, `> run.log`, some IDE run modes), Python uses the ANSI code page and **the logger itself raises `UnicodeEncodeError`** on `₹`. | *Measured:* with a cp1252 stdout, `log_telemetry("TEST", "Premium ₹150.00 ✅ OK")` raised `UnicodeEncodeError`. Your interactive terminal is unaffected, which is why it has not bitten yet. | At process start: `sys.stdout.reconfigure(encoding="utf-8", errors="replace")` and the same for `stderr`; document `PYTHONUTF8=1`; make `log_telemetry` swallow `UnicodeEncodeError` so logging can never stop a run. | Test: logger survives a cp1252 stream |
| **V-64** | P1 | `PortfolioManager._get_connection` (`sqlite3.connect(self.db_path)`, default timeout, no `busy_timeout`) | Any second connection holding a write lock (a database viewer, the dashboard thread, a second runner, a migration script) makes writes fail after 5 seconds with "database is locked", which stops the interval. | *Measured:* a write while another connection held the lock failed after 5.0 s. | `sqlite3.connect(..., timeout=30)` plus `PRAGMA busy_timeout=30000`; keep write transactions short; a small retry-with-backoff wrapper for writes. | Test: a write waits out a 3-second lock and succeeds |
| **V-65** | P1 | Process start-up | There is no single-instance guard. Two runners (a double launch, overlapping scheduled tasks) can run at once: duplicate emails, duplicate alerts, lock contention and a risk of double booking. | No lock file, mutex or PID check found in the code. | An exclusive lock file at start-up (`runner.lock` with the PID; stale-lock detection); refuse to start a second instance with a clear message. | Test: a second launch exits immediately |
| **V-66** | P1 | `PortfolioManager` init | A corrupted database ends start-up with the raw error `file is not a database`, with no recovery. The only automatic backups are taken **before a schema migration**, so there is no regular backup of the live database, which holds every position and realized P&L. | *Measured:* corrupted file gives `DatabaseError` at start-up; backup code only at the migration step. | At start-up run `PRAGMA quick_check`; on failure restore the newest good backup and say so loudly. Add a daily online backup (`sqlite3` backup API) into a gitignored `backups/` folder, keep the last 14, and keep a copy outside OneDrive. | Test: a corrupted file is restored from the newest backup |
| **V-67** | P2 | 7 `json.dump(...)` calls straight onto the final path | A crash or power loss mid-write leaves a truncated state file (`mcp_live_feed.json`, `portfolio_state.json`, `alert_state.json`, `current_interval.json`, and similar). The bridge reader tolerates it; not every loader was verified to. | Static count: 7 direct dumps, no `os.replace` or temp-file pattern anywhere. | One helper `atomic_write_json(path, obj)` (write to a temp file in the same folder, flush, `os.replace`); use it everywhere, and make every loader fall back to a default on bad JSON. | Test: a truncated file never raises |

## 2. Speed: where the time goes

*Measured:* one full 08:45 PM interval took **about 17 to 18 seconds offline**. Of that, **about 17.4 seconds was waiting on subprocess pipes** and under 1 second was CPU work. The run started **12 separate `npx -y mcp-remote` processes** (8 for the Kite server, 2 for the NSE market-data server, 2 for the NSE bhavcopy server), plus 20 separate per-symbol stock-price requests that each failed in turn. The analysis, Greeks and forecast code are not the bottleneck, so optimising them would gain almost nothing.

*Estimate (not measured on your machine):* every `npx -y mcp-remote` start is a cold Node launch plus a protocol handshake. On Windows (`cmd.exe /c npx.cmd -y`) that is plausibly several seconds each, so a live interval could cost tens of seconds to a couple of minutes. Please time one on your machine before and after the changes below.

| ID | Gain | Change | Detail |
|---|---|---|---|
| **PERF-1** | **Largest** | Stop spawning a process per call | The NSE MCP servers are public and need no sign-in, so call them directly over HTTPS from Python (`requests`, JSON-RPC over streamable HTTP): no Node, no process start. For the Kite server (which needs your login), keep **one long-lived** `mcp-remote` process and reuse it across calls and across intervals; if that is not possible, install `mcp-remote` once and call it directly instead of through `npx -y`, which avoids the registry lookup on every call. |
| **PERF-2** | Large | Batch and parallelise | Replace the 8 Kite calls and the 20 per-symbol stock requests with a few batched quote calls (one list of instruments per call). Run independent sources in a small thread pool under an **overall deadline** (for example 25 seconds), with per-call timeouts of 6 seconds or less. |
| **PERF-3** | Medium | Reuse the pre-warmed data | The scheduler already refreshes the bridge 60 to 120 seconds before each interval, but `run_interval` then fetches again (the ingest phase alone took about 9.5 s). Use the fresh bridge if it is under about 90 seconds old. |
| **PERF-4** | Start-up | Don't block start-up | `main()` converts every report, sleeps a fixed second, refreshes MCP connections and refreshes the bridge before the scheduler starts. Start the scheduler first and do the refresh and conversion in a background thread; drop the fixed sleep. Python imports themselves are cheap (about 0.4 s measured for the runner). |
| **PERF-5** | Visibility | Time every phase | Log the duration of each phase and each external call; alert if an interval takes more than about 60 seconds; keep a rolling 7-day record so you can see regressions. |

**Targets:** interval under 30 seconds with live feeds; start-up to first scheduled interval under 20 seconds; no single external call over 6 seconds.

## 3. Resilience (beyond the showstoppers)

| ID | Change | Why |
|---|---|---|
| **RES-1** | A supervisor: Windows Task Scheduler "restart on failure", or a small wrapper script that relaunches the runner on exit | V-61 and V-62 stop a bad interval from killing the day, but a supervisor covers the failures nothing in the code can catch (crash, reboot, closed terminal) |
| **RES-2** | A heartbeat file or ping updated every minute, and an alert if it goes quiet | Tells you the runner stopped before a missed interval costs you |
| **RES-3** | A "run failed" and a "quote guard blocked a required roll" alert | The new quote-sanity guard (`QUOTE_FAILURE_SKIP`) is a good safety net, but a breached leg that cannot be rolled because the guard skipped it needs a loud alert, not a log line |
| **RES-4** | Move the repository and the live database out of OneDrive | OneDrive syncing `.git` and a live SQLite file caused the lock errors you hit and can corrupt both; keep a copy of the daily backup in OneDrive instead |
| **RES-5** | Fail loudly on missing configuration at start-up | Mail credentials, recipient, push channel: report what is missing once, clearly, instead of at the first send |

## 4. Suggested order

1. **V-61, V-62, V-63, V-65** (small changes, biggest protection).
2. **V-64, V-66, V-67** (database and state-file safety), then **RES-1, RES-2, RES-4**.
3. **PERF-5** (measure first), then **PERF-1, PERF-2, PERF-3, PERF-4**, re-measuring after each.
4. **RES-3, RES-5**.

## 5. Test hygiene found during the review

| ID | Where | Problem | Fix |
|---|---|---|---|
| **V-68** | `tests/test_sutrana.py::test_40_options_anti_churn_charges_and_two_tables` | Fails on a fresh run today: the test feeds a flat ₹150 quote for every instrument, and the new sanity guard rejects it against a Black-Scholes value of about ₹690, so no roll happens. The test depends on the date and the pricing model, so it can flip on any day. | Fix the date and VIX in the test, or give it quotes close to the model value. | **Done** — test mock updated to BSM-aligned quote (660.0 instead of 150.0). | Test: test_40 passes with BSM-sanity guard. |

## 6. Prompt for your coding agent

> Read `docs/ENH-18-RELIABILITY-PERFORMANCE-PLAN.md`. Work through section 4 in order, one item per commit with a test that fails before the fix and passes after it. After each group run the full suite and report. Rules: do not change trading logic; do not touch my live `portfolio.db` (use temp databases in tests); never commit databases, state files, tokens or real email addresses; commit locally and do not push. Before PERF-1 to PERF-4, add PERF-5 timing and report the before-and-after numbers from a real run on my machine. Ask me before choosing how to keep a long-lived Kite session.
