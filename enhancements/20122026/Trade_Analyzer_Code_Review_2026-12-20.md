# SuTrAna (Trade Analyzer) — Codebase Improvement Review

**Review date:** 20 December 2026  
**Repository:** `SN-1981/Trade_Analyzer`  
**Branch:** `main`  
**Reviewed commit:** `1f06fb74414f75c3a5b87889fa31e63ce799c4d7`  
**Latest commit message:** `SA-34: merge all phase module extractions`  
**Repository language:** Python  
**Review type:** Read-only static review of current GitHub source and project documentation

> **Important scope note:** This review reads the current remote source files and repository history. It does not claim that the test suite, application, live market feeds, database migrations, email delivery, or dashboard were executed in this environment. Findings are classified as confirmed from source/documentation, carried-forward items requiring revalidation, or recommendations.

---

## 1. Executive summary

The project has made meaningful progress: a read-only market-data architecture, explicit stale-data concepts, a typed reporting ViewModel, atomic JSON writes, CI, and a phased extraction of the large runner into `mdr_phases`. The latest commit completes the extraction of 11 phase modules.

The next improvement cycle should focus less on adding indicators and more on **operational correctness, data lineage, test reproducibility, and finishing the modularization safely**.

### Highest-priority actions

1. **Make stale/mixed market data impossible to misrepresent as live.** The ingest phase can fall back to a bridge snapshot as old as 30 days; the returned `data_is_stale` flag is primarily derived from `mcp_data` status/source and positive spot values. Validate the age and provenance of each resolved index independently, and make the aggregate status the worst status among all inputs.
2. **Fix operational readiness monitoring.** The prior review records that the watchdog checks database reachability and bridge-file existence, not feed age or last successful interval age, and that it runs inside the process it monitors. This remains a high-value item to revalidate against the current tree.
3. **Eliminate silent test skips and add clean-checkout fixtures.** The prior review records 12 tests that skip when gitignored report artifacts are absent, plus uneven coverage. CI currently runs `pytest -q` without an explicit “unexpected skips” gate or coverage threshold.
4. **Complete the reporting-path consolidation.** The prior review identifies two implementations of the one-minute view: a prototype that scrapes its own HTML and a native ViewModel/priority-layer path. Retire the prototype path after parity tests.
5. **Complete phase extraction with explicit dependency boundaries.** The newly extracted phase modules still depend on names injected into their module globals (for example `_mdr`, `_logger`, `refresh_mcp_bridge`, and numerous collaborators). This is a transitional seam, not yet a clean dependency-injected architecture.
6. **Harden financial calculations with invariant/property tests.** Tax, lot sizes, expiry calendars, option Greeks, P&L, and forecast scoring are high-impact domains. Add independent reference tests and boundary/property tests rather than relying only on example-based regression tests.

### Overall assessment

| Area | Assessment | Main concern |
|---|---|---|
| Trading/data integrity | Needs focused hardening | Mixed-source and stale-data semantics |
| Reliability/operations | Needs improvement | Watchdog freshness and scheduler recovery |
| Architecture | Improving, transitional | Extracted modules still rely on ambient globals |
| Testing/CI | Needs improvement | Skips and no visible coverage gate |
| Reporting/UI | Good foundations, unfinished | Duplicate renderer path and accessibility |
| Performance | Not the current bottleneck | Network wait and payload size dominate |
| Security/privacy | Existing controls are positive | Verify secret handling, data retention, and historical artifacts |

---

## 2. Findings

### F-01 — Staleness should be computed per input, not inferred from the aggregate provider status

**Severity:** Critical  
**Area:** Market-data integrity  
**Evidence:** `mdr_phases/phase_ingest.py`

The ingest phase resolves Nifty and Bank Nifty from the immediate MCP response, then may fill missing values from `read_mcp_bridge_data(max_age_sec=86400 * 30)`. The later `data_is_stale` calculation checks the aggregate `mcp_data` status/source and whether both final spot values are positive.

This creates a mixed-provenance risk: one index may come from a fresh response and the other from an older bridge snapshot. A positive value is not evidence of freshness. The 30-day fallback may be useful for historical context or degraded-mode reporting, but it must never be eligible for a `LIVE` classification.

**Recommended change**
- Return a typed `MarketDatum` for each index: `value`, `source`, `observed_at`, `received_at`, `market_session`, `age_seconds`, `quality`.
- Resolve each index independently and retain provenance through every fallback.
- Derive `overall_data_quality = worst(nifty_quality, banknifty_quality, options_quality, ...)`.
- Separate `LIVE`, `DELAYED`, `SETTLEMENT`, `STALE`, and `MISSING`; do not overload one boolean.
- Permit old bridge values for display only, with a prominent stale label; prevent them from driving trading decisions or alerts.
- Add tests for one-live/one-stale, one-missing/one-stale, future timestamps, timezone-naive timestamps, and market-closed settlement data.

**Acceptance criteria**
- No report or alert can claim fully live data if any required input is stale, missing, or from an unverified fallback.
- Each displayed price can be traced to a provider and observation timestamp.

### F-02 — Watchdog readiness needs freshness and liveness signals

**Severity:** High  
**Area:** Reliability / monitoring  
**Evidence:** `docs/REVIEW_ROUND2_2026-12-17.md` records SA-31 as open.

The previous review found readiness was based on database reachability and bridge-file existence. A bridge file can exist while being old, and an in-process watchdog cannot reliably report that the process itself is hung.

**Recommended change**
- Track `last_successful_interval_at`, `last_market_data_at`, `last_report_written_at`, `last_scheduler_heartbeat_at`, and `last_external_provider_success_at`.
- Expose separate `liveness` and `readiness` states.
- Make readiness depend on age thresholds appropriate to market hours and after-hours.
- Add an external dead-man's switch (a second process, scheduled external check, or independent monitoring service).
- Include degraded-but-operational states rather than collapsing all conditions into healthy/unhealthy.

**Acceptance criteria**
- A frozen scheduler and a stale bridge are detected even when the process and database remain alive.
- Market-hours thresholds differ from weekends/holidays and after-hours settlement mode.
- Alerts include the last successful interval and last fresh feed timestamps.

### F-03 — CI should fail on unexpected test skips and enforce a coverage floor

**Severity:** High  
**Area:** Quality assurance  
**Evidence:** `.github/workflows/tests.yml`; `docs/REVIEW_ROUND2_2026-12-17.md` records SA-32 as open.

The workflow installs `requirements-dev.txt` and runs `python -m pytest -q`. The prior review reports 12 tests skipped on clean checkout because they depend on gitignored `reports/...` fixtures, and uneven coverage across modules.

**Recommended change**
- Replace generated/local report dependencies with checked-in synthetic fixtures or factories.
- Add a CI job that treats unexpected skips as failures; allow only explicitly documented, reasoned skips.
- Publish coverage and enforce a ratcheting minimum (start at the current verified baseline, then raise it).
- Add targeted coverage for `kite_mcp_server.py`, `mobile_desktop_runner.py`, `config_drift.py`, and `prometheus_metrics.py`.
- Run lint, type checking, dependency/security scans, and tests as separate CI steps so failures are diagnosable.
- Pin or constrain development dependencies and record the supported Python version matrix.

**Acceptance criteria**
- A clean clone produces deterministic test results without local runtime files.
- Every skip has an explicit marker and documented reason.
- CI fails if coverage drops below the agreed floor.

### F-04 — Finish the one-minute reporting consolidation

**Severity:** Medium  
**Area:** Architecture / reporting  
**Evidence:** `docs/REVIEW_ROUND2_2026-12-17.md` records SA-33 as open.

The previous review describes two implementations: `one_minute_report.py` uses a prototype under `docs/report-samples/render_report.py` and scrapes generated HTML, while `report_priority_layer.py` and `report_view_model.py` implement a native rendering path.

Maintaining both paths increases the chance of output drift and makes UI fixes expensive.

**Recommended change**
- Make the ViewModel the sole contract for one-minute report data.
- Retire HTML scraping and the prototype renderer from runtime imports.
- Keep a single canonical rendering pipeline; render Markdown/HTML from the same normalized data.
- Add golden tests for the same input rendered through each supported output format during migration.
- Keep sample reports synthetic and ensure no real holdings, capital, account details, or API payloads are committed.

**Acceptance criteria**
- There is one source of truth for report data and one canonical ViewModel.
- No production runtime path parses its own generated HTML to recover structured values.
- Markdown and HTML agree on key values and empty states.

### F-05 — Phase extraction is a useful milestone, but dependencies are still ambient

**Severity:** Medium  
**Area:** Architecture / maintainability  
**Evidence:** latest commit `1f06fb7`; `mdr_phases/phase_ingest.py`, `phase_distribute.py`, and related modules.

The latest commit completes extraction of 11 phases. The extracted functions still reference collaborators and state through module globals (for example `_mdr`, `_logger`, `refresh_mcp_bridge`, `read_mcp_bridge_data`, and dispatch/report functions). This makes the modules difficult to instantiate in isolation and can make tests dependent on import-time setup or monkeypatching.

**Recommended change**
- Introduce small dependency containers, e.g. `IngestDeps`, `RenderDeps`, and `DistributionDeps`, or a single typed `RuntimeServices` object.
- Pass dependencies explicitly to phase functions.
- Define typed phase input/output dataclasses instead of loosely structured dictionaries.
- Keep the orchestration layer responsible for wiring dependencies, not business logic.
- Add import-boundary tests to prevent phase modules from importing the runner facade.
- Move cross-cutting concerns (clock, telemetry, persistence, provider clients) behind interfaces.

**Acceptance criteria**
- Each phase can be unit-tested with fake dependencies and no runner bootstrap.
- Importing a phase has no network, filesystem, scheduler, or database side effects.
- The runner is reduced to orchestration and composition.

### F-06 — State writes are atomic, but callers must not ignore failed persistence

**Severity:** Medium  
**Area:** Reliability / state management  
**Evidence:** `state_io.py`

`atomic_write_json()` correctly writes a unique temporary file, flushes/fsyncs it, and uses `os.replace()`. It returns `False` after retries rather than raising. This is useful for fail-soft scheduler behavior, but it makes caller discipline essential: if a critical state write fails and the caller ignores the boolean, in-memory state can advance while durable state remains old.

The helper also does not visibly fsync the containing directory after replacement, which can matter for crash durability on some filesystems.

**Recommended change**
- Audit every caller and classify writes as critical, recoverable, or best-effort.
- For critical writes, require checked return values and emit a high-severity operational event or raise a typed persistence exception.
- Consider directory fsync where supported; document platform-specific guarantees.
- Add tests for disk-full, permission errors, repeated file locks, serialization errors, and process interruption.
- Include a recovery/reconciliation procedure for a state file that is behind the scheduler's last completed interval.

**Acceptance criteria**
- No critical state transition is reported successful until its durable write succeeds.
- Persistence failures are observable and recoverable without silent divergence.

### F-07 — Circuit-breaker half-open concurrency needs an explicit probe policy

**Severity:** Medium  
**Area:** Resilience / concurrency  
**Evidence:** `circuit_breaker.py`

The implementation uses a lock to protect state transitions, but the visible `call()` flow changes `OPEN` to `HALF_OPEN` and releases the lock before invoking the wrapped function. Multiple concurrent callers may therefore enter the function while the breaker is half-open. That can create a burst against a recovering provider rather than the intended single probe.

**Recommended change**
- Add a half-open in-flight probe permit (usually one) acquired under the lock.
- Reject or queue other calls while the probe is in flight.
- Release the permit on both success and failure.
- Use `time.monotonic()` for elapsed timeout calculations rather than wall-clock time.
- Add deterministic concurrent tests for OPEN → HALF_OPEN → CLOSED and OPEN → HALF_OPEN → OPEN.

**Acceptance criteria**
- At most the configured number of half-open probes run concurrently.
- Clock adjustments do not extend or shorten breaker cooldowns unexpectedly.

### F-08 — ViewModel arithmetic should be reconciled against canonical portfolio calculations

**Severity:** Medium  
**Area:** Financial/reporting correctness  
**Evidence:** `report_view_model.py`

The ViewModel reconstructs some values for display (for example gross P&L from entry/current premium and quantity; equity P&L from capital, return, or derived quantity). That is acceptable only if the formulas and source fields exactly match the portfolio ledger's treatment of quantity, fees, taxes, partial exits, and realized amounts.

The file also contains display-specific fixed roll-buffer logic and a broad `except Exception: return None`, which can hide a programming defect by silently triggering a fallback rendering path.

**Recommended change**
- Prefer canonical precomputed ledger values from the engine over recomputing financial values in the ViewModel.
- Keep the ViewModel a pure projection/formatting layer.
- Add reconciliation tests comparing every displayed total with the portfolio ledger for partial quantities, missing prices, fees, tax, closed legs, and negative P&L.
- Replace broad exception swallowing with structured validation errors and telemetry; preserve graceful fallback but make it visible.
- Ensure NIFTY and BANKNIFTY roll thresholds come from shared instrument configuration rather than a hard-coded 125-point buffer.

**Acceptance criteria**
- Report totals reconcile exactly (within defined rounding rules) to the source ledger.
- A ViewModel failure is observable and never silently changes the authoritative report path.

### F-09 — Forecast validation must guard against look-ahead, leakage, and weak statistical claims

**Severity:** High  
**Area:** Forecasting / model governance  
**Evidence:** `forecast_engine.py` contains multi-model quantile forecasts and an expanding-window walk-forward evaluation; `docs/ACCURACY_MEASUREMENT_FRAMEWORK.md` and backtest documentation describe evaluation gates.

The forecast engine includes useful safeguards such as an out-of-sample sample-size gate and an explicit “no model beats baseline” outcome. However, the current walk-forward routine should be reviewed for alignment of prices, VIX observations, missing trading days, and forecast timestamps. A simple confidence interval on per-step loss differences may understate dependence from overlapping or clustered market observations.

**Recommended change**
- Use exchange trading sessions as the time index; do not treat missing calendar days as ordinary adjacent observations.
- Prove that each forecast uses only information available at its issue timestamp.
- Use paired, dependence-aware inference (e.g. block bootstrap or suitable HAC method) for loss differences.
- Evaluate calibration and coverage by volatility regime, instrument, and horizon.
- Keep the champion/challenger model in shadow mode until minimum sample size, calibration, and statistical gates all pass.
- Store immutable forecast snapshots with model version, feature timestamp, data source, and evaluation horizon.
- Compare against simple baselines (zero-return, historical volatility, VIX-implied) and report economic utility after costs, not just forecast error.

**Acceptance criteria**
- Every evaluated prediction can be reconstructed from timestamped inputs and a model/config version.
- No model is promoted solely on in-sample fit or a single aggregate metric.

### F-10 — Dashboard accessibility and responsive behavior remain a measurable gap

**Severity:** Low  
**Area:** UI/UX / accessibility  
**Evidence:** `docs/REVIEW_ROUND2_2026-12-17.md` records SA-37 as open.

The prior review reports no ARIA roles, no `prefers-color-scheme` or reduced-motion handling, and no table captions. The dashboard should be rechecked after the live-data and empty-state work recorded as SA-26.

**Recommended change**
- Add semantic landmarks, accessible names, live-region announcements for status changes, and table captions.
- Ensure keyboard navigation and visible focus states for tabs, controls, and dialogs.
- Respect `prefers-color-scheme` and `prefers-reduced-motion`.
- Make dense position tables usable on narrow screens with a deliberate responsive strategy.
- Use consistent status labels and never communicate risk or freshness by color alone.
- Add browser-based smoke tests for initial loading, no data, stale data, populated data, and API failure.

**Acceptance criteria**
- Core dashboard flows are keyboard-operable.
- Automated accessibility checks have no serious/critical violations.
- Empty, loading, stale, and error states are distinct and understandable.

### F-11 — Distribution paths need idempotency and delivery observability

**Severity:** Medium  
**Area:** Alerts / email / scheduler

The distribution phase dispatches a native alert and can send milestone email; it also has fail-soft handling for event alerts and the weekly digest. The prior review records that a failed interval was marked executed without retry, with a bounded retry left open pending idempotency work (SA-28).

**Recommended change**
- Assign each interval a stable idempotency key, e.g. `(trading_date, interval_id, report_version)`.
- Persist an outbox record before dispatch.
- Track `PENDING`, `SENT`, `RETRYABLE_FAILURE`, and `PERMANENT_FAILURE`.
- Retry with bounded exponential backoff and jitter; do not duplicate email or push alerts.
- Record provider message IDs, attempt count, response class, and final delivery state.
- Keep report generation separate from notification delivery so a transient SMTP outage does not invalidate a completed analysis.

**Acceptance criteria**
- A failed delivery can be retried safely without duplicate notifications.
- A report is not marked delivered until the provider confirms acceptance.

### F-12 — Large HTML reports should reduce repeated inline styles

**Severity:** Low  
**Area:** Performance / email UX  
**Evidence:** `docs/REVIEW_ROUND2_2026-12-17.md` records SA-27 as fixed with a 98 KB budget; it also notes repeated inline styles account for about 56% of the layer's bytes.

The body-size clipping issue was addressed by trimming trailing audit `<details>` sections while retaining the full attachment. The next optimization is structural: replace repeated inline style strings with reusable CSS classes where supported by target email clients, and measure rendered body size after each change.

**Recommended change**
- Use a small email-safe CSS class set and avoid repeating style attributes.
- Keep critical styles inline only where client compatibility requires it.
- Add a deterministic body-size regression test using a representative large report.
- Preserve the full report attachment and explicitly disclose when the email body is abbreviated.

---

## 3. Additional architectural recommendations

### 3.1 Establish explicit domain boundaries

A sustainable target structure:

```text
src/sutrana/
  domain/
    instruments.py
    market_data.py
    portfolio.py
    options.py
    forecasting.py
    taxation.py
  application/
    run_interval.py
    phases/
    services/
  infrastructure/
    providers/
      kite.py
      nse.py
    persistence/
      sqlite.py
      json_state.py
    notifications/
      email.py
      push.py
  presentation/
    view_models/
    markdown/
    html/
  entrypoints/
    scheduler.py
    dashboard.py
```

Do not undertake a large directory move just for aesthetics. First establish import boundaries and typed contracts, then move modules incrementally with compatibility facades and tests.

### 3.2 Make data contracts explicit

Use dataclasses or Pydantic models at boundaries for:
- Market observations and freshness/provenance.
- Option quotes and Greeks.
- Portfolio positions and realized trades.
- Forecast requests, predictions, and evaluations.
- Interval run state and notification outbox records.

Validate external payloads once at ingestion. Internal domain logic should not repeatedly parse loosely typed provider dictionaries.

### 3.3 Use event/audit records for decisions

For each recommendation or automated portfolio-state transition, persist:
- Input snapshot identifiers and timestamps.
- Rule/model version and configuration hash.
- Decision, rationale, and thresholds.
- Data-quality state.
- Previous and resulting position state.
- Whether the action was simulated, advisory, or executed.

This is particularly important because the README describes the application as read-only. Keep a hard boundary between analytical recommendations and any future order-capable integration.

---

## 4. Performance review

The prior review's measured profile (SA-36) reported approximately 6 ms warm report assembly, 21 ms rendering, and about 1 second on the first call due to imports. It identified network waits and message size—not CPU or SQLite—as the dominant costs.

Therefore:

1. Do not prematurely optimize report assembly or add asynchronous complexity to the rendering path.
2. Instrument each provider call with latency, timeout, retry count, source, and result freshness.
3. Set explicit per-provider deadlines and a total interval time budget.
4. Use bounded concurrency only for independent read-only provider requests; preserve rate limits and avoid concurrent mutation of shared portfolio state.
5. Cache only data with an explicit TTL and provenance; never let cache hits masquerade as live values.
6. Track report bytes and email-body trimming as metrics.
7. Benchmark cold start separately from warm interval execution.

---

## 5. Financial and quantitative validation checklist

These are essential controls for a trading analysis system:

- [ ] Tax calculations tested against independently calculated examples across financial-year boundaries, loss set-off, and rounding.
- [ ] Exchange lot sizes and expiry calendars tested with effective dates and holiday rollbacks.
- [ ] Option Greeks tested against trusted reference values, including deep ITM/OTM, near expiry, zero/invalid volatility, and arbitrage bounds.
- [ ] Quote sanity checks distinguish missing, stale, crossed, zero-bid, and illiquid markets.
- [ ] Forecasts use only data available at the forecast timestamp.
- [ ] Backtests include realistic brokerage, STT, exchange charges, slippage, liquidity constraints, and survivorship considerations.
- [ ] Walk-forward splits are chronological and avoid leakage across overlapping labels/horizons.
- [ ] Every reported accuracy metric includes sample size, horizon, instrument, regime, and confidence interval.
- [ ] No forecast or rule is described as profitable without out-of-sample, after-cost evidence.
- [ ] A data-quality failure suppresses actionable output rather than silently substituting a plausible number.

---

## 6. Recommended implementation sequence

| Priority | Workstream | Deliverables | Exit gate |
|---|---|---|---|
| P0 | Market-data quality | Per-symbol provenance, freshness model, degraded states, tests | No stale/mixed source can be labelled live |
| P0 | Watchdog and interval health | Freshness-aware readiness, last-success timestamps, external dead-man's switch | Hung/stale process detected independently |
| P0 | CI reproducibility | Synthetic fixtures, skip gate, coverage report/floor | Clean clone has deterministic green CI |
| P1 | Phase dependency injection | Typed dependency containers and phase contracts | Phases unit-test without runner bootstrap |
| P1 | Reporting consolidation | Single ViewModel path and parity tests | No HTML self-scraping runtime path |
| P1 | Financial reconciliation | Ledger-vs-report invariant suite | All totals reconcile across edge cases |
| P1 | Delivery outbox | Idempotency keys, retry state machine, delivery metrics | Retry does not duplicate notifications |
| P2 | Dashboard accessibility | Semantic HTML, keyboard, responsive states, reduced motion | Automated accessibility and smoke tests pass |
| P2 | Forecast governance | Dependence-aware evaluation, calibration slices, immutable snapshots | Promotion gate is statistically defensible |
| P2 | HTML payload optimization | CSS class reuse and size budget tests | Full attachment retained; email body stays within budget |

---

## 7. Suggested next engineering tickets

1. **SA-38 — Per-field market-data provenance and freshness contract** (P0)
2. **SA-39 — External watchdog and freshness-aware readiness** (P0)
3. **SA-40 — Deterministic clean-checkout test fixtures and skip enforcement** (P0)
4. **SA-41 — Explicit dependency injection for extracted phase modules** (P1)
5. **SA-42 — Consolidate one-minute report on canonical ViewModel** (P1)
6. **SA-43 — Portfolio-ledger/report reconciliation properties** (P1)
7. **SA-44 — Idempotent notification outbox and bounded retry** (P1)
8. **SA-45 — Dashboard accessibility and responsive audit** (P2)
9. **SA-46 — Forecast walk-forward statistical robustness review** (P2)

---

## 8. Review limitations and verification plan

The repository review was based on the latest visible `main` tree and selected source/documentation files. The prior round-two review is dated 17 December and was based on an earlier baseline (`2b6897a`); its open items are carried forward here as **revalidation targets**, not asserted as independently re-tested against every latest file.

Before implementing changes:
1. Run the full test suite from a clean checkout and record pass/fail/skip counts.
2. Run lint, type checks, dependency audit, and security scan.
3. Profile a representative 20-position report and a full market-hours interval.
4. Replay synthetic stale/live/mixed-provider scenarios.
5. Verify report totals against the canonical SQLite ledger.
6. Test email/push failure and retry behavior with a fake provider.
7. Recheck the dashboard using current browser tooling and keyboard/accessibility checks.

**No source files were changed and no commits were made as part of this review.**
