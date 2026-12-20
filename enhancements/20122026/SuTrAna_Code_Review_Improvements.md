# SuTrAna (Trade_Analyzer) — Code Review & Improvement Recommendations

**Repository:** [SN-1981/Trade_Analyzer](https://github.com/SN-1981/Trade_Analyzer)  
**Review date:** 20 Dec 2026  
**Baseline reviewed:** Latest `main` (post Round-2 fixes of 16–17 Dec 2026)  
**Scope:** Bug fixes, architecture, UI/UX, performance, reliability, testing, security, and maintainability  

---

## 1. Executive Summary

SuTrAna is a sophisticated, institutional-style **read-only** trading desk automation system focused on NSE Nifty 50 / Bank Nifty derivatives and a 20-asset equity basket. It has matured rapidly: many of the original Critical/High flaws documented in `FLAWS.md` (Nov 2026) have been addressed through Phases A–P and Round-2 work (SA-26 through SA-30, daemon stability, etc.). Test suite reports **308/309** passing.

The system is now largely honest about data provenance, uses SQLite WAL, has a ViewModel layer, safer local HTTP serving, and improved email sizing. Remaining work is less about “is the data fake?” and more about **operational resilience, architectural modularity, dual code paths, watchdog honesty, and UI accessibility**.

| Area | Assessment | Priority focus |
|------|------------|----------------|
| Data integrity & staleness | Strongly improved | Maintain + harden watchdog |
| Security (read-only, local server) | Largely fixed | Keep env isolation tight |
| Scheduler & failure handling | Improved | Bounded retry + idempotency |
| Architecture / modularity | Growing pain | Split god-files (ADR-002) |
| Reporting / dual paths | Functional | Retire prototype one-minute path |
| Dashboard UX / a11y | Basic live | ARIA, empty states, theme |
| Performance | Acceptable (network-bound) | Bridge budget, email CSS |
| Testing | Good volume, some gaps | Synthetic fixtures, coverage |

---

## 2. What Is Already in Good Shape

- **Unconditional read-only Kite path** and explicit `[STALE]` / source provenance labeling.
- **First-class options schema** in SQLite (`underlying`, `expiry`, `strike`, `option_type`, `lots`, `lot_size`).
- **WAL mode**, indexes, and data-loss invariants in portfolio persistence.
- **Round-2 dashboard fix (SA-26):** live data only; empty states instead of sticky sample rows.
- **Email body fitting (SA-27):** budget ~98 KB to avoid Gmail clipping; full report remains attached.
- **Failure alerting (SA-28):** critical intervals alert on first failure.
- **IST clock discipline** in tests and runtime (no naive `datetime.now()` left in source).
- **Phase modularization** under `mdr_phases/` for the interval pipeline.
- Extensive documentation: HLD, strategy/LLD, enhancement plans, fix-status roadmap.

---

## 3. Open Issues from Official Round-2 Review (Carry Forward)

These remain explicitly open in `docs/REVIEW_ROUND2_2026-12-17.md`:

| ID | Severity | Finding | Recommended action |
|----|----------|---------|--------------------|
| **SA-31** | Medium | Watchdog readiness = “DB reachable + bridge file exists” (no age). Runs inside the process it watches; only logs. | Add feed age + last-interval-completed age; external dead-man’s switch (e.g. separate process or Prometheus alert). |
| **SA-32** | Medium | ~12 tests skip silently without fixtures; coverage gaps (`config_drift`, `prometheus_metrics` ~0%; `kite_mcp_server` ~42%). | Synthetic fixtures in-repo; fail CI on unexpected skips; raise coverage targets for critical paths. |
| **SA-33** | Medium | Two one-minute view implementations: prototype HTML scraper vs ViewModel + priority layer. | Retire `docs/report-samples/render_report.py` path; point `one_minute_report.py` exclusively at ViewModel. |
| **SA-34** | Low | Complexity: 58 functions >100 lines; `mobile_desktop_runner.py` ~3k–5k lines; heavy function-level imports. | Execute ADR-002: extract modules (scheduler, bridge, email, dashboard server, report assembly). |
| **SA-35** | Low | Headline “Aggregate Post-Tax Net Take-Home” still session-scoped while cumulative/MTD lines exist. | Decide and document headline definition (session vs cumulative); align UI/email/Markdown. |
| **SA-37** | Low | Dashboard lacks ARIA roles, `prefers-color-scheme` / reduced-motion, table captions. | Accessibility pass on `webapp_dashboard.html` / cockpit. |

---

## 4. Recommended Improvements by Category

### 4.1 Bug Fixes & Correctness

1. **Watchdog honesty (SA-31)**  
   - Readiness should require: bridge `as_of` within N seconds (market hours vs after-hours policy), last successful interval age, and optionally process heartbeat.  
   - Prefer an external probe that can fire an alert if the main process is hung.

2. **Bounded retry for failed intervals (extension of SA-28)**  
   - On failure of CRITICAL tags / key milestones, allow one retry after a short backoff **only if** an idempotency key (date + interval tag + report hash) shows no prior successful write.  
   - Avoid duplicate emails and double ledger mutations.

3. **Headline / tax presentation consistency (SA-35)**  
   - Make “Aggregate Post-Tax Net Take-Home” definition explicit in code and docs (session vs day-to-date vs MTD).  
   - Ensure Markdown, HTML, email subject, and dashboard cards use the same definition.

4. **Asserts that can crash intervals**  
   - Historical issue: hard `assert` on push size. Prefer soft trim + structured log (pattern already used in `dispatch_native_alert` / email fit). Audit remaining production asserts that can abort a full interval.

5. **Remaining dual calendars / lot-size edge cases**  
   - Confirm single source of truth for 2026 holiday calendar and current NSE lot sizes (Nifty / Bank Nifty) lives in `exchange_specs.py` (or equivalent) and is consumed everywhere. Re-verify after any NSE circular change.

### 4.2 Architectural Changes

1. **Execute ADR-002 modularization (SA-34)**  
   Priority extractions from `mobile_desktop_runner.py` and large engines:
   - `scheduler.py` — timetable, catch-up, executed-milestones persistence  
   - `mcp_bridge.py` — refresh budget, multi-provider cascade, staleness  
   - `email_dispatch.py` — subject builder, MIME, retries, body fitting  
   - `dashboard_server.py` — 127.0.0.1 bind, allowlist, static + JSON API  
   - Keep phase runners under `mdr_phases/` and thin orchestration in the runner  

2. **Unify reporting paths (SA-33)**  
   - Single ViewModel → Markdown / HTML / JSON / one-minute / email.  
   - Delete or quarantine the prototype scraper path to prevent drift.

3. **Reduce function-level imports**  
   - Move heavy imports to module top or lazy-load once at process start; avoids repeated import cost on cold paths and clarifies dependency graph.

4. **Clearer boundary for “paper vs directive”**  
   - Continue to treat all actions as **directives / simulated books**. Document that any future write-capable path must be a separate binary/env and never share the read-only proxy.

### 4.3 UI / UX Improvements

1. **Dashboard accessibility (SA-37)**  
   - Add landmark roles, table captions / `scope`, focus management for scrubber, and respect `prefers-reduced-motion` / `prefers-color-scheme`.  
   - Ensure empty states (“No open positions”, “Waiting for live data”) are announced for screen readers.

2. **Live provenance in the cockpit**  
   - Surface `source` + `as_of` (IST) next to Nifty / Bank Nifty and options LTPs so operators never confuse STALE with LIVE.

3. **Email HTML hygiene**  
   - Round-2 noted ~56% of priority-layer bytes are repeated inline styles. Extract shared classes / a small shared stylesheet block to reclaim ~14 KB and reduce Gmail clip risk further.

4. **Consistent visual system**  
   - Align dark cockpit, email HTML, and Markdown tables on a small token set (spacing, type scale, profit/loss colors). Prefer CSS variables already partially present.

5. **Operator ergonomics**  
   - One-minute view and full interval report should share the same ViewModel fields so the “quick glance” never contradicts the audit report.

### 4.4 Performance

1. **Bridge refresh is the bottleneck**  
   - Already budgeted (~50 s). Keep timeouts tight; prefer parallel secondary fetches only where safe; cache instrument master / lot sizes for the day.

2. **First-call import cost**  
   - Warm-up path at process start (import heavy modules once) so the first interval of the day does not pay 1 s+ of import latency.

3. **Email payload**  
   - CSS class extraction (above) + optional omission of non-critical collapsible sections for non-milestone emails.

4. **SQLite**  
   - Already solid (WAL, busy timeout, indexes). Avoid new connect sites; prefer shared connection or short-lived context managers with consistent PRAGMAs.

### 4.5 Reliability & Observability

1. **External dead-man’s switch** for the scheduler process (SA-31).  
2. **Prometheus metrics** currently low coverage — instrument: interval success/failure, bridge age, LLM latency/quota, email send outcome, phase timings.  
3. **Structured logs** already exist; ensure every interval emits a single JSON summary line (tag, duration, data source, actions taken, errors) for easy grepping.

### 4.6 Testing

1. **Eliminate silent skips (SA-32)** — ship synthetic fixtures under `tests/fixtures/` for reports/bridge snapshots; mark truly optional tests with explicit pytest markers and fail CI if unexpected skips appear.  
2. **Raise coverage** on `kite_mcp_server`, bridge failover, tax/realized paths, and email body fitting.  
3. **Property / invariant tests** for: stale data never labeled LIVE; expired contracts never ACTIVE without new quotes; tax only on realized; lot_size × lots consistency.  
4. **Deterministic IST** — continue using `ist_clock` in all tests (already fixed for SA-29 class of bugs).

### 4.7 Security (Ongoing)

- Keep local server bound to `127.0.0.1`, allowlist paths, block `.env` / `*.py` / secrets.  
- Never put API keys in URL query strings.  
- Firebase / any external sync must remain opt-in and authenticated.  
- Confirm `.gitignore` covers `.env`, `portfolio.db`, local reports with real P&L if any remain.  
- History rewrite already done once; if sample reports with real numbers remain in git history, schedule another filter-repo pass (SA-30 open note).

---

## 5. Suggested Prioritized Backlog

### P0 — Operational safety (next 1–2 sessions)
- [ ] SA-31: Honest readiness + external heartbeat / dead-man  
- [ ] Bounded retry with idempotency for critical interval failures  
- [ ] Confirm single holiday calendar + current lot sizes everywhere  

### P1 — Architecture & consistency (1–2 weeks)
- [ ] SA-33: Retire prototype one-minute path; ViewModel only  
- [ ] ADR-002: Split `mobile_desktop_runner.py` into focused modules  
- [ ] SA-35: Lock headline definition and align all surfaces  

### P2 — UX & observability
- [ ] SA-37: Dashboard accessibility + provenance badges  
- [ ] Email CSS deduplication  
- [ ] Prometheus metrics for critical paths  

### P3 — Quality bar
- [ ] Synthetic fixtures; no silent test skips  
- [ ] Coverage targets for bridge, tax, render, scheduler  
- [ ] Reduce megafunctions (>150–200 lines) in render/assemble phases  

---

## 6. File-Level Hotspots

| File | Approx. size | Notes |
|------|--------------|-------|
| `mobile_desktop_runner.py` | ~3k–5k lines | Primary modularization target |
| `portfolio_manager.py` | ~4k lines | Ledger, lifecycle, tax touchpoints |
| `trading_automation_engine.py` | ~2.3k lines | Report assembly, radar, providers |
| `kite_mcp_server.py` | ~2.3k lines | Multi-MCP cascade; keep failover tests strong |
| `report_html_renderer.py` / `_v2.py` | ~1.1–1.2k each | Prefer single renderer + ViewModel |
| `forecast_engine.py` | ~1.4k lines | Deterministic models; good isolation |
| `mdr_phases/*` | Split | Good direction — extend this pattern |

---

## 7. Non-Goals / Explicit Caution

- This review does **not** evaluate trading edge, strategy profitability, or whether any directive should be acted on.  
- SuTrAna is correctly positioned as **decision support + audit**, not autonomous execution. Any move toward live orders must be a separate, heavily gated system.  
- Do not add more forecast / LLM narrative features until remaining open reliability items (watchdog, dual paths, test fixtures) are closed.

---

## 8. Conclusion

SuTrAna has moved from “convincing fiction around seed data” (Nov 2026 audit) to a much more disciplined, test-backed, provenance-aware desk system. The highest-value work now is:

1. Making the **watchdog and failure path** as honest as the quote labels.  
2. **Collapsing dual implementations** (one-minute report, eventual single HTML renderer).  
3. **Modularizing the runner** so the next features do not further inflate god-files.  
4. Raising the **test/fixture and accessibility** baseline.

Implementing the P0/P1 items above will make the system easier to operate, harder to misread under degraded feeds, and cheaper to extend.

---

*Generated from latest public `main` of SN-1981/Trade_Analyzer and project docs (`FLAWS.md`, `ENHANCEMENTS.md`, `sutrana_fix_status_and_todo.md`, `docs/REVIEW_ROUND2_2026-12-17.md`, `docs/ARCHITECTURE_HLD.md`, and source structure).*
