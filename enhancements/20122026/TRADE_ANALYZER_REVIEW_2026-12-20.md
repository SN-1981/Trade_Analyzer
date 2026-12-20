# Trade Analyzer (SuTrAna) — code review, 20 Dec 2026

**Repo:** `SN-1981/Trade_Analyzer`, `main` at `1f06fb7` ("SA-34: merge all phase module extractions")
**Method:** fresh clone, `py_compile` on every file, `ruff` (undefined names, shadowing, bugs), `bandit`, `radon` complexity, full `pytest` run, and a manual read of the runner, the phase modules, the scheduler, the email path and the dashboards. I did not run against live Kite/NSE feeds or open the dashboards in a browser, so UI/UX items are code-level suggestions, not observed behaviour.
**Numbering:** continues from `docs/REVIEW_ROUND2_2026-12-17.md` (last used: SA-37).

---

## 1. Verdict in one paragraph

**`main` cannot start right now.** The last commit (the SA-34 "extract phases" merge) left `mobile_desktop_runner.py` with a syntax error and left the new `mdr_phases/` package unusable: stray bare names that raise `NameError` on import, an empty module, about 130 undefined names, and four modules that mix up `datetime` the module with `datetime` the class. The extraction itself is a sound direction, and everything else in the codebase is in better shape than that commit suggests: after a mechanical repair (patch attached), **311 of 313 tests pass**. So this is a quick recovery, not a rewrite. Beyond the breakage, I found one real scheduler bug (a function used where a boolean was meant) and a handful of structural, test-suite, CI and performance improvements.

| Measure | As committed | After attached repair |
|---|---|---|
| `python mobile_desktop_runner.py` | SyntaxError at line 3035 | imports and compiles |
| Test modules that fail to even load | 3 (`test_sutrana.py`, `test_sa01_sa02.py`, `enhancements/test_round2.py`) | 0 |
| `pytest -q` | stops at collection, zero tests run (CI red) | 311 pass, 2 fail (`--ignore=enhancements`) |
| Tests, if you force past collection errors | 118 pass, 37 fail, 3 modules unloadable | 311 of 313 pass |
| `ruff F821` (undefined names) | ~133 | 0 |

The two remaining failures are test drift, not product bugs (SA-43, SA-44).

---

## 2. Findings register

| ID | Severity | Area | Finding | Status |
|---|---|---|---|---|
| SA-38 | Critical | Startup | Syntax error at the end of `mobile_desktop_runner.py` | Fix in patch |
| SA-39 | Critical | Architecture (SA-34) | `mdr_phases/` modules are not importable or runnable | Fix in patch |
| SA-40 | High | Correctness | `datetime` module vs class mix-up in four phase modules | Fix in patch |
| SA-41 | High | Scheduler | `is_trading_day` function used as a boolean (always true) | Fix in patch |
| SA-42 | High | Data layer | `_get_connector` is undefined in `kite_mcp_server.py` | Fix in patch |
| SA-43 | Medium | Tests | Tests that grep source text break when code moves | Open |
| SA-44 | Medium | Tests | Health-watchdog test is stale against the new readiness checks | Open |
| SA-45 | Medium | CI / process | The suite was red and uncollectable when `main` was merged | Open |
| SA-46 | Medium | Architecture | Extraction moved code but did not reduce coupling or complexity | Open |
| SA-47 | Medium | Performance | Every MCP call cold-spawns a subprocess; calls run sequentially | Open |
| SA-48 | Low | Repo hygiene | Dead renderer, triplicate dashboard, stray files in the root | Open |
| SA-49 | Low | Dependencies | "Pinned" requirements are all `>=` floors | Open |
| SA-50 | Low | Code quality | Duplicate class and shadowed names in `config_validator.py` | Open |
| SA-51 | Low | Security hygiene | Unvalidated URL schemes, f-string SQL (not exploitable today) | Open |
| SA-52 | Low | Performance | Per-line log file open, double bridge refresh on `--test` | Open |
| SA-53 | Low | UI/UX | Items for the DB viewer, email and dashboard | Open |

---

## 3. Critical and high findings

### SA-38 · Critical · `mobile_desktop_runner.py` does not compile

After `if __name__ == "__main__": main()` (line 3033), the file ends with three leftover blocks:

```python
from mdr_phases.phase_derivatives_and_feedback import (
)
from mdr_phases.phase_execute_and_render import (
)
from mdr_phases.phase_execute_and_render import (
```

The first two are empty import lists (a syntax error) and the third is truncated. The real imports already exist at lines 1979–2112.
**Impact:** the daemon does not start; `test_sutrana.py` (5,605 lines, the main suite) and two other modules cannot even be collected.
**Fix:** delete everything after `main()` at the bottom of the file. Verified: the file compiles.

### SA-39 · Critical · The extracted phase modules cannot run

Four distinct problems, all from the extraction script:

1. **Stray bare names.** `phase_ingest.py`, `phase_distribute.py` and `phase_mark_stocks.py` each contain a line like `_run_phase_ingest` at module level (line 5), before the function is defined. It raises `NameError` the moment the module is imported, which the runner does at line 1979.
2. **About 130 undefined names.** Extracted functions use runner globals (`log_telemetry`, `refresh_mcp_bridge`, `IST_OFFSET`, `CanonicalReportAssembler`, `send_milestone_report`, `_mdr`, `_logger` and others) that were never imported or bound. Counts by file: `phase_render_and_dispatch` 41, `phase_ingest` 30, `phase_distribute` 28, `phase_mark_options` 13, `phase_mark_stocks` 12, `phase_execute_and_render` 5, `phase_forecasts_and_paper_horizons` 2, `phase_stocks_and_morning_reconcile` 1.
3. **An empty module.** `phase_derivatives_and_feedback.py` is 4 lines of nothing; the function actually lives in `phase_render_and_dispatch.py`, and the runner imports it from there.
4. **Circular facade with no contract.** Phases reach back into the runner through `_mdr`, but only some files import it.

**Fix (in the patch):** remove the bare lines; add `import mobile_desktop_runner as _mdr` at the top of each phase; rewrite each undefined global as `_mdr.<name>`. This is a stopgap that matches how `phase_execute_and_render.py` already works. The durable fix is SA-46.

### SA-40 · High · `datetime` module used as if it were the class

`phase_ingest.py`, `phase_mark_options.py`, `phase_oi_and_snapshot.py` and `phase_stocks_and_morning_reconcile.py` do `import datetime` and then call `datetime.fromisoformat(...)` or `datetime.strptime(...)`. Those methods exist on the class, not the module, so each raises `AttributeError`.

| File | Line | Call |
|---|---|---|
| `phase_ingest.py` | 28 | `datetime.fromisoformat` |
| `phase_mark_options.py` | 79 | `datetime.strptime` |
| `phase_oi_and_snapshot.py` | 260 | `datetime.strptime` |
| `phase_stocks_and_morning_reconcile.py` | 123–124 | `datetime.strptime` (twice) |

**Impact:** most of these sit inside broad `try/except`, so the failure is silent: days-to-expiry silently falls back to a default or skips the calculation, and the morning-reconcile date comparison is skipped. This is the dangerous kind of bug, because the report still renders. `test_109_wp_a_iv_snapshot_wiring` caught it after the repair.
**Fix:** `from datetime import datetime` in those four files (in the patch). `phase_options_defense_and_rolls.py` already does this correctly.

### SA-41 · High · `is_trading_day` function used as a boolean in the scheduler

`mobile_desktop_runner.py` defines a function `is_trading_day(dt=None)` (line 225). Inside `run_scheduler_loop` the loop computes a boolean called `trading_day`, but three places test the *function object* instead (lines 2631, 2659, 2680):

```python
if not is_trading_day:                       # 2631: always False
if is_trading_day and ... <= 16 * 60 + 30:   # 2659: always True
if is_trading_day and bridge_refreshed_for != next_dt:   # 2680: always True
```

A function object is always truthy, so:
- the heartbeat never reports `CLOSED_STANDBY` on weekends and holidays;
- the "bridge is older than 90 minutes, refresh it" branch runs on non-trading days too, every ~30 s pass until 16:30, spawning MCP subprocesses for nothing (a closed-day refresh is unlikely to freshen the cache, so it probably retries every pass);
- the pre-warm gate ignores the trading-day check.

I read this statically; a weekend log should show repeated `mcp_live_feed.json stale (>90 min)` lines to confirm.
**Fix:** use `trading_day` at those three lines (in the patch) and rename the function to `is_trading_day_ist` so the clash cannot recur. A type checker catches this class of bug (`mypy --enable-error-code truthy-function`); `ruff` does not.

### SA-42 · High · `_get_connector` is never defined

`kite_mcp_server.py:898` (the historical-candles helper) calls `_get_connector()`, which exists nowhere. Today it is dormant (no non-test caller), but the first caller gets a `NameError`, and the existing `test_108_no_undefined_names` already reports it. The module-level singleton `connector = MultiMCPConnector()` (line 1823) is the intended target. **Fix:** in the patch.

---

## 4. Medium findings

### SA-43 · Tests that grep source text

`test_29_forecast_ledger_pollution_guard` does `inspect.getsource(mdr)` and asserts the string `is_overnight_prod` is present. That string now lives in `mdr_phases/phase_forecasts_and_paper_horizons.py`, so the test fails after any correct extraction. Tests that scrape source text pin the file layout, not the behaviour, and they will keep breaking through SA-34. Replace them with behavioural tests: run the 08:45 PM phase with `--test` in `sys.argv` and assert the forecast ledger is untouched.

### SA-44 · Stale health-watchdog test

`test_evaluate_health_ready_with_real_tmp` expects `ready is True` for a DB and an empty bridge file. `evaluate_health` now also checks `feed_fresh` and `interval_fresh` (so SA-31 from round 2 is evidently implemented), and an empty `{}` bridge file correctly fails both. The code is right and the test is out of date. Update the fixture to include a fresh timestamp and add a second test for the stale case.

### SA-45 · The merge went in red

`.github/workflows/tests.yml` runs on push to `main`, so a broken commit is detected after it lands. There is also no `pytest.ini` / `pyproject.toml`, so a bare `pytest` collects `enhancements/` and `docs/` as well. Suggested gates:

```yaml
- run: python -m compileall -q .
- run: ruff check --select E9,F63,F7,F82 .      # syntax errors and undefined names
- run: python -m pytest -q --ignore=enhancements
```

and a branch-protection rule requiring the check before merge. `ruff` is already in `requirements-dev.txt` but never invoked. The two gates above would have blocked this commit in seconds.

### SA-46 · The extraction moved code but kept the coupling

Phase functions are still large (cyclomatic complexity: `_run_phase_forecasts_and_paper_horizons` 104, `_run_phase_oi_and_snapshot` 103, `_run_phase_stocks_and_morning_reconcile` 64, `_run_phase_options_defense_and_rolls` 71), take 10+ positional arguments, exchange state through untyped dicts (`_ing`, `_df`), and reach into the runner's globals through `_mdr`. That is why the extraction was so easy to get wrong, and why the tests resort to source scraping.

Suggested shape (one phase at a time, behind the existing tests):

1. A `RunContext` dataclass holding what phases actually need: clock, portfolio handle, logger, config/env snapshot, argv flags.
2. Typed state objects (`@dataclass` or `TypedDict`) for ingest output and derivatives output instead of `_ing` / `_df` dicts.
3. Phases as `def run(ctx, state) -> state`, with no import of the runner. This removes the circular import, lets tests inject a fake clock, and makes `--test` a context flag instead of `"--test" in sys.argv` scattered through phase bodies.
4. Split the remaining runner (3,042 lines) along its natural seams: `calendar.py` (holidays, timetable), `scheduler.py`, `bridge.py` (`refresh_mcp_bridge` and the two `_bridge_fetch_*` helpers), `mailer.py` (`send_milestone_report`, the CSS inliner, about 400 lines), `dashboard_server.py`.
5. One clock. The runner defines `get_ist_now()` while `ist_clock.now_ist()` also exists (SA-10 standardised on the latter in the engine). Pick one and inject it.

### SA-47 · Performance: subprocess-per-call MCP

The code comments say it plainly: each MCP call cold-spawns `npx mcp-remote` (about 7 s) and a full bridge refresh makes 15–25 sequential spawns (117–128 s observed). The 50 s budget (`BRIDGE_REFRESH_BUDGET_SEC`) and the "skip sections past budget" logic are good damage control, but the cost is still the spawn, not the CPU (round 2 measured assembly at about 6 ms). Two changes would remove most of it:

- **Keep one long-lived MCP session** per server (a stdio subprocess you talk to repeatedly) instead of spawning per call. This removes the ~7 s tax per call and is the single biggest win available.
- **Run independent sections concurrently** under the existing deadline: NIFTY chain, BANKNIFTY chain, index futures and stock derivatives do not depend on each other. A `ThreadPoolExecutor(max_workers=3)` with the existing `deadline_t0` check is enough.

Expected effect: the bridge refresh drops from a budget-limited ~50 s with cached fallbacks to a few seconds, which also makes more sections fresh rather than "same-day cached".

---

## 5. Low-severity findings

**SA-48 · Dead and duplicated files**
- `report_html_renderer.py` (v1, 1,139 lines) is imported by nothing; all 12 of its functions exist in `report_html_renderer_v2.py`. Delete it (or move to `archive/`).
- `webapp_dashboard.html` exists as three byte-identical copies: the repo root, `docs/` and `enhancements/`. Keep one; have docs link to it.
- `enhancements/` holds a stale patch, a second copy of the round-2 review, and `test_round2.py`. The docs cite `tests/test_round2.py`, which does not exist; move the test into `tests/` and delete the rest.
- Root-level clutter: `.commit_msg.txt`, `Nov-18-Summary-GApp.txt`, `NEXT_FIXES_PROMPT.md`, `FLAWS.md` (an 18 Nov audit, now largely resolved) and a 185 KB `sutrana_fix_status_and_todo.md`. Move history to `docs/history/` and keep a one-page `STATUS.md`.

**SA-49 · Dependencies.** `requirements.txt` says "pinned for production reproducibility" but every line is a `>=` floor, some from pre-release versions (`fastmcp>=0.1.0`, `google-genai>=0.1.0`). A trading daemon should not pick up a new major version on the next install. Generate a lock file (`pip-compile` / `uv pip compile`), install from it in CI, and add Dependabot. Declare the supported Python version in one place (CI uses 3.12; the docs say 3.10+).

**SA-50 · `config_validator.py`.** `ConfigValidationError` is defined twice (lines 15 and 218); the second silently replaces the first. `logger` is imported at module level and again inside `validate_config()`. Remove the duplicates.

**SA-51 · Security hygiene (no exploitable issue found).** `bandit` reports medium findings that I checked by hand:
- `urlopen` without a scheme check at 8 call sites (`kite_mcp_server.py`, `llm_market_analyst.py`, `trading_automation_engine.py`, `portfolio_manager.py`, `health_watchdog.py`). All URLs are constants today; a tiny `safe_urlopen()` that asserts `https` (or loopback) turns that into a guarantee.
- f-string SQL at `portfolio_manager.py` lines 727, 883, 1714, 2778, 3531. Each interpolates a constant table list, a placeholder string, or a two-value column prefix, so none is injectable as written. Add an allow-list assertion at the one place the column prefix is derived from `und`, so a future caller cannot pass arbitrary input.
- Positive: the dashboard server binds `127.0.0.1`, validates the `Host` header, and uses an allow-list of files. `.env`, databases and state files are git-ignored and none are tracked.

**SA-52 · Small performance items**
- `log_telemetry` opens the dated log file and calls `os.makedirs` on every line. Use `logging.handlers.TimedRotatingFileHandler` and drop the manual path logic.
- `main()` always calls `refresh_mcp_bridge()` at startup (about line 2970) and then again in the `--test` branch, so a test run pays for two refreshes (up to ~50 s each). Skip the second one if the first succeeded within the last minute.
- `get_next_scheduled_event` and `evaluate_market_calendar` re-stat the holiday file on each call; cache on `(year, month, mtime)` is already there, so only the `getmtime` syscall repeats. Negligible, but worth a TTL if you tune the loop.

---

## 6. UI/UX suggestions (code-level, not browser-tested)

**SA-53**
- **`portfolio_db_viewer.html`** has no `aria-*` or `role` attributes at all (the dashboard has 11 and the SA-37 items: captions, reduced-motion, light scheme). Give it the same treatment: table captions, `scope` on headers, a visible focus ring, and `prefers-color-scheme`.
- **Email size.** SA-27 left 56% of the priority layer's bytes as repeated inline styles. The runner already contains a CSS-to-inline transformer (`_inline_email_css`). Author the layer with classes and inline once at send time; round 2 estimated about 14 KB saved, which keeps more of the report under Gmail's ~102 KB clip.
- **Subject line.** `build_email_subject` can append up to nine pipe-separated segments (action, name, spot, VIX, forecast/recon, hit-rate with CI, signals, net, flags). Phones show roughly the first 60 characters, so only the action and spot reliably survive. Cap the subject near 78 characters (action, spot, one headline number) and move the rest into the first line of the body (the preheader).
- **Dashboard freshness.** Show the age of the data next to the "live" badge ("updated 42 s ago") and turn it amber past one interval, so a stalled feed is visible at a glance rather than inferred from a badge colour.

---

## 7. Recommended order of work

1. **Today, about 30 minutes — get `main` green.** Apply the attached patch (`git apply sa34-repair-proof.patch`), run the suite, commit as `fix(SA-38..42): repair SA-34 merge`. Then fix SA-43 and SA-44 (two test updates).
2. **Same day — stop it recurring (SA-45).** Add the compile and `ruff` gates and require them before merge.
3. **This week — hygiene (SA-48..50).** Delete the dead renderer and duplicate dashboards, move `test_round2.py` into `tests/`, remove duplicate definitions, add a lock file.
4. **Next — SA-47.** A persistent MCP session plus concurrent sections is the largest runtime improvement and is independent of the refactor.
5. **Then — SA-46.** Introduce `RunContext` and typed phase state one phase at a time, starting with `ingest` (the smallest, 121 lines), converting its tests to behavioural ones as you go.

---

## 8. What is in good shape

- **Honest degradation.** Stale or missing data is labelled, forecasts are withheld on degraded feeds, and booking from uncertain prices is refused rather than guessed. That discipline is the hardest part to retrofit and it is already here.
- **Operational hardening.** Atomic state writes, WAL SQLite, single-instance lock with stale-lock recovery, bounded catch-up for critical milestones, a stale-slice skip after OS suspend, a refresh budget, an outbox for unsent mail.
- **Test depth.** 311 tests passing after a mechanical repair, with failure-path tests for feed-down and settlement cases.
- **Tracking.** A numbered issue register, ADRs, and dated plans make a review like this one fast to continue.

---

## Appendix A · Attached patch

`sa34-repair-proof.patch` (11 files, +87 / −93, applies cleanly to `1f06fb7` with `git apply --check`). It contains the SA-38..42 fixes only: the trailing-import deletion, bare-name removal and `_mdr.<name>` rewrites in the phases, the four `datetime` imports, the connector fix and the three `trading_day` replacements. It is a proof that recovery is mechanical, not a substitute for your own review: the `_mdr.` rewrites are a stopgap pending SA-46, and I did not run the daemon against live feeds.

## Appendix B · How the numbers were produced

- Compile check: `python -m py_compile` on every tracked `.py`; only `mobile_desktop_runner.py` failed.
- Undefined names: `ruff check --select F821` (133 hits as committed, 0 after the patch).
- Tests as committed: plain `pytest -q` aborts with 3 collection errors; with `--continue-on-collection-errors`, 118 pass, 37 fail and 3 modules cannot load.
- Tests after the patch: `pytest --ignore=enhancements`, 311 passed, 2 failed (SA-43, SA-44), 30 s.
- Complexity: `radon cc -s -n F` (grade F means cyclomatic complexity above 40).
- Security: `bandit -ll` with tests and docs excluded.
