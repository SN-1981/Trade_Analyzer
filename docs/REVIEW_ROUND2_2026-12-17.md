# Review round 2 (17 Dec 2026): bugs, reliability, UX, performance, architecture

Baseline: `main` at 2b6897a (16 Dec 2026). Method: clean checkout, full test run with coverage, ruff, bandit, radon, an import-graph scan, a profile of report assembly and rendering on a realistic 20-holding report, and a read of the scheduler, watchdog, email path and dashboard.
Numbering continues from `sutrana_fix_status_and_todo.md` (last used: SA-25).

## Verified since round 1
SA-01, SA-02, SA-03 (cumulative and MTD lines), SA-06 (payload minimised), SA-07, SA-08 (allowlist), SA-09, SA-10 (no naive `datetime.now()` left in source), SA-11, SA-12, SA-14 (Host check, threaded server), SA-15 (ViewModel), SA-16, SA-19, SA-25, and the history rewrite (the old DB backup is no longer reachable from `main`).

## Register

| ID | Sev | Area | Finding | Status |
|---|---|---|---|---|
| SA-26 | High | Dashboard data integrity | The position tabs were built from sample arrays embedded in `webapp_dashboard.html` (TRENT, DIXON, HAL, five heavyweights, a fixed interval history, fixed macro readings, a fixed push preview). Only the top strip was live. An empty list from the engine did not clear the tables (`length > 0` guard), so after expiry the dashboard kept showing legs that no longer exist. Tax rates 31.2% and 20.8% were hard-coded, lot size fell back to 75 and margin to 60,000, and the probation card always said CLEAR. | **Fixed**: live-only data, empty-state rows, escaped output, tax rates derived from the engine's own totals, probation computed from rows. Tests: `tests/test_round2.py`. |
| SA-27 | High | Email delivery | With ENH-19 on, the HTML body of a realistic report is 128 KB (86 KB without the layer; the layer adds 41.5 KB). Gmail clips the HTML part at about 102 KB, hiding the tail and the footer. | **Fixed**: `fit_email_body` keeps everything except trailing `<details>` audit sections, budget 98 KB (`SUTRANA_EMAIL_BODY_MAX_BYTES`), and logs `EMAIL_BODY_TRIMMED`. Full report stays attached. Open: 56% of the layer's bytes are repeated inline styles; moving them to classes saves about 14 KB. |
| SA-28 | Medium | Scheduler | A failed interval is marked executed (no retry) and the native alert only fires from the second consecutive failure, so a single failed 09:20 or 15:30 run was silent. | **Fixed**: first failure alerts for `CRITICAL_TAGS` plus 09:20 AM and 03:30 PM. Open: a bounded retry (needs an idempotency check to avoid duplicate emails). |
| SA-29 | Medium | Tests | `test_38` and `test_96` failed deterministically whenever the host date differed from the IST date (18:30 to 24:00 UTC) because tests used `date.today()` / `datetime.now()` while the engine uses the IST clock (12 sites). | **Fixed**: tests use `ist_clock.now_ist()`. |
| SA-30 | Medium | Privacy | `docs/report-samples/*.html` still published real capital, P&L and holdings, and a test pinned their byte sizes. | **Fixed in tree**: samples removed, test replaced by a guard. **Open**: the files remain in history; run another `git filter-repo` pass. |
| SA-31 | Medium | Watchdog | Readiness is "DB reachable and the bridge file exists" (existence, not age). It runs inside the process it watches and only logs, so a hung scheduler or a days-old feed still reports ready. | Open. Add feed age and last-interval-completed age, alert externally (dead-man's switch). |
| SA-32 | Medium | QA | 12 tests skip silently on a clean checkout (they need gitignored `reports/...` fixtures). Coverage is 75%; `config_drift` and `prometheus_metrics` 0%, `kite_mcp_server` 42%, `mobile_desktop_runner` 59%. | Open. Use synthetic fixtures; fail CI on unexpected skips. |
| SA-33 | Medium | Architecture | Two implementations of the one-minute view: `one_minute_report.py` loads the prototype `docs/report-samples/render_report.py` (scrapes its own HTML) while `report_priority_layer.py` plus the ViewModel renders the same content natively. | Open. Retire the prototype and point `one_minute_report.py` at the ViewModel. |
| SA-34 | Low | Architecture | Complexity grew: 58 functions over 100 lines (was 55); `_run_phase_render_and_dispatch` 377 lines, `assemble_report` 317, `convert_report_markdown_to_html` 299; 154 function-level imports; `mobile_desktop_runner.py` 5,028 lines (was 4,774). | Open (ADR-002). |
| SA-35 | Low | Reporting | SA-03 prints cumulative and MTD realized F&O beside the session line, but the headline "Aggregate Post-Tax Net Take-Home" is still session-scoped. A stray `**` closed the bold twice, and a failure to build the ledger line was logged at debug level. | **Partly fixed** (stray `**` removed, warning-level log). Open: decide the headline definition. |
| SA-36 | Info | Performance | Assembly takes about 6 ms warm (1.0 s on the first call, imports), rendering 21 ms; SQLite uses WAL, a 30 s busy timeout, three connect sites and 11 indexes. Time is spent on network (bridge refresh budget 50 s) and message size, not CPU or SQL. | No action. |
| SA-37 | Low | Accessibility | The dashboard has no ARIA roles, no `prefers-color-scheme` or reduced-motion handling and no table captions. | Open. |

## Behaviour changes
* The dashboard shows "Waiting for live data" until the first poll and "No open positions" when the engine reports none.
* Email bodies over 98 KB lose their last audit sections; the attachment is unchanged.
* A single failed 09:20 AM or 03:30 PM run now sends a native alert.
