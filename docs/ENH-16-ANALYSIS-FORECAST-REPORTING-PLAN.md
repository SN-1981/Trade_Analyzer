# ENH-16: Decision-Grade Analysis, Forecasting and Reporting

**Status:** `IMPLEMENTED` + **P3/P4 COMPLETE** (`WP-A`–`WP-H` all implemented and verified 04-Dec-2026; `101/101` tests passing + **P3/P4 enhancements Dec 2026**)
**Owner:** SuTrAna Core Pipeline
**Files in scope:** `forecast_engine.py`, `derivatives_engine.py`, `options_greeks.py`, `interval_feedback_loop.py`, `portfolio_manager.py`, `trading_automation_engine.py`, `report_html_renderer.py`, `mobile_desktop_runner.py`, `kite_mcp_server.py`, `cycle_regime_analyzer.py`, `tests/`
**Prerequisite fixes:** V-47, V-48, V-49, V-50, V-51 in `sutrana_fix_status_and_todo.md` section 10.14. Do not build on the learning loop until these are done.

---

## 1. Objective

Make every report answer three questions in the first screen: **what should I do now, why, and how much can it cost me?** Then make the numbers behind the answer measurable, calibrated and honest about uncertainty.

## 2. What the evidence says (why this plan looks the way it does)

| Evidence | Implication |
|---|---|
| Live directional forecast: 20 of 36 correct (55.6%, 95% interval 39.6 to 70.5). | Gap direction is not yet a proven edge. Do not make it the headline. |
| Simulated walk-forward (not real data) shows skill score -0.003 versus naive. | Even in a clean setting the current model adds nothing over "predict zero". A real backtest is needed before any claim. |
| "Hit" counts flat days (|real| ≤ 30 and |pred| ≤ 35). | Accuracy is overstated; always show it against the base rate. |
| The desk sells strangles (short premium). | Outcomes depend on **volatility, strike distance, tail losses, rolls and costs**, not on next-day gap direction. |
| Reports are many tables, 12 times a day. | Hard to act on; the decision is buried. |
| `containment` and decay are sampled every 15 minutes. | Learning counts snapshots, not trades. |

**Design principle:** forecast what the strategy actually depends on (volatility and range), measure it against simple baselines with confidence intervals, and show only what changes a decision.

## 3. Work packages

Effort: **S** = about 1 day, **M** = 2 to 4 days, **L** = about a week or more. Order matters: WP-A feeds everything else.

### WP-A: Data foundation (L) — build first
Persist what the analytics need, so nothing depends on a single live fetch.
- New tables (SQLite, gitignored DB): `daily_market_snapshot` (date, Nifty/Bank Nifty OHLC, India VIX, source), `iv_snapshot` (timestamp, underlying, expiry, ATM IV, 25-delta put and call IV, forward), `chain_summary` (PCR, max pain, walls, GEX, per expiry), `realized_vol_daily`.
- Backfill 3 to 5 years of index OHLC and VIX from the bhavcopy / CM-market MCP paths already used in ENH-07.
- Data-health SLOs: freshness per source, % missing per day, shown in the Data Health block.
- **Acceptance:** `SELECT COUNT(*)` shows at least 750 daily rows; a feed-down test leaves a flagged gap, never a fabricated row.

### WP-B: Volatility analytics for a premium seller (M)
The main driver of strangle outcomes. All numbers come from WP-A data.
- **IV rank and percentile** (252-day) for India VIX and ATM IV per horizon; replace the fixed `VIX ≥ 16.5` threshold with percentile-based regimes.
- **Volatility risk premium** = implied vol minus realized vol (10-day and 20-day, Garman-Klass or Parkinson). Positive and rising = selling is paid; negative = stand aside or size down.
- **Term structure and skew:** ATM IV by W0/W1/M1/M2 (slope, inversion) and 25-delta put-call skew.
- **Expected move versus strikes:** straddle-implied move to expiry, and for every short strike: distance in sigmas, probability of finishing beyond it (from N(d2)), probability of touching it (about twice that), break-even distance, premium collected per ₹ of margin.
- **Acceptance:** unit tests against hand-computed values; each short leg shows `σ-distance`, `P(ITM at expiry)` and `P(touch)`.

### WP-C: Forecast redesign (L)
Forecast **distributions**, not a direction.
- Targets: next-day close-to-close move and expiry-range quantiles (5, 25, 50, 75, 95).
- Candidate models, all run in **shadow**: (1) VIX-implied move (baseline), (2) EWMA volatility, (3) HAR-RV on realized vol, (4) GARCH(1,1) (already in the repo), (5) blend of implied and realized. The current gap model stays as a challenger.
- **Champion-challenger rule:** a model becomes the headline only if, over at least 250 out-of-sample days, its pinball loss beats the best baseline with a confidence interval that excludes zero, **and** interval coverage is within about 3 points of nominal.
- Reliability table in the report: "stated 90% band covered 88% of the last 120 days".
- Real data only (WP-A). Synthetic runs must be labelled `SYNTHETIC SMOKE TEST` and are never cited as evidence.
- **Acceptance:** a committed walk-forward report with data range, model list, pinball loss and coverage per model, and a plain "no model beats baseline" outcome if that is the truth.

### WP-D: Risk and scenario engine (M)
- Stress table repricing the whole ACTIVE book (Black-76) for spot ±1%, ±2%, ±3%, vol ±3 points, and +1 day: P&L in ₹ and as % of capital.
- Loss at each stop (Tier-1 and Tier-2) in ₹, total and per underlying; margin utilisation from the broker margin endpoint (no hardcoded per-lot margin).
- Expiry-day and gamma flags (legs within 1 day of expiry with |delta| above a threshold); bid-ask spread and liquidity flag per leg.
- **Acceptance:** stress P&L for a one-leg book matches a hand calculation; margin figures come from the API or show `n/a`.

### WP-E: Action-first report and alert tiers (M)
Replace "a wall of tables" with three tiers. The full tables remain, below the fold.

**Tier 1, push (one line):** `ACTION: ROLL Nifty 26,000 CE (|Δ| 0.41, 1.1σ away) | NO ACTION otherwise`.

**Tier 2, action email (fits one screen), in this order:**
1. **Actions now**, one row per active leg and per entry candidate: `HOLD / HARVEST / ROLL / EXIT / ENTER`, the rule that triggered it, the trigger levels, and the ₹ at stake. "No action" is a valid, explicit answer.
2. **What changed since the last report** (spot, VIX percentile, deltas, new alerts).
3. **Risk now:** ₹ at stop, stress ±2%, margin used, nearest strike in sigmas.
4. **Volatility context** (WP-B): IV percentile, VRP, term-structure slope, expected move.
5. **Data health** (already built) and one-line forecast scorecard with sample size and interval.

**Tier 3, full report (HTML, collapsible sections):** all existing tables plus charts: payoff diagram of the current strangles against spot, expected-move cone, term-structure curve, P&L attribution bars. Keep stable section IDs so you can bookmark them.
- Subject line is action-first: `ACTION: ...` or `NO ACTION | Nifty 25,000 | VIX 14.2 (P38)`.
- Cut the routine timed emails to the ones that carry decisions; keep event alerts as they are.
- **Acceptance:** golden-file tests for the three tiers; the action section is present and first in every report; a degraded-feed test shows "NO DATA: no actions".

### WP-F: Trade ledger, attribution and review (M)
- One row per closed trade (live and paper): entry and exit, premium multiple captured, ₹ P&L after costs and tax, days held, horizon, regime tag, which rule closed it.
- Daily P&L attribution from stored Greeks: theta, delta, gamma, vega, costs.
- Metrics with uncertainty: win rate (Wilson interval), payoff ratio, expectancy in ₹ per lot, worst-5 average, maximum drawdown.
- **Weekly digest email:** results, rule adherence ("did the roll rule fire when it should have?"), mistakes tagged. An LLM may help **tag** post-mortems into a fixed JSON schema; it never changes thresholds or sizing.
- **Acceptance:** a seeded set of trades produces known expectancy and drawdown figures.

### WP-G: Horizon book evaluation done right (M)
Fixes V-47, V-48, V-49 first, then:
- Promotion criteria on **closed paper trades** (n ≥ 30 per horizon and underlying), a Wilson lower bound above the baseline containment for that strike width, positive expectancy, and a tail check; human approval stays the default.
- Compare each horizon with a fixed-delta baseline strangle so "paper is profitable" is not just "the market was calm".
- Position sizing by risk budget: maximum loss at stop at most a set percentage of capital (config), not a fixed lot.
- **Acceptance:** snapshots alone never change `sample_count`; promotion refuses without a live quote and spread check.

### WP-H: Governance and scorecard (S)
- A Scorecard section: for each forecast or rule, show sample size, result versus baseline with interval, and a **"learning enabled?" flag computed from the evidence** (off until the thresholds in WP-C and WP-G are met).
- Decision log: every report stores the inputs, model versions and actions suggested, so any day can be replayed.
- Monthly review checklist in `docs/`.
- **Acceptance:** the flag flips only when the committed thresholds are met in a test.

## 4. Sequence

| Phase | Work | Why this order |
|---|---|---|
| 0 | Fix V-47 to V-53 (todo 10.14) | Remove false evidence before building on it |
| 1 | WP-A data foundation | Everything else needs history |
| 2 | WP-B volatility analytics, WP-D risk engine | Highest decision value for a premium seller |
| 3 | WP-E action-first report | Uses WP-B and WP-D; immediate usability gain |
| 4 | WP-C forecast redesign, WP-H scorecard | Needs data and baselines |
| 5 | WP-F ledger and weekly digest, WP-G horizon evaluation | Needs enough closed trades to mean anything |

## 5. Success measures (review monthly)

- Every report opens with an explicit action or "no action", with a ₹ risk figure.
- Forecast coverage within about 3 points of nominal over the last 120 days.
- No model promoted without beating the best baseline with an interval that excludes zero.
- Zero reports that show a number from a missing feed as if it were live.
- Trade ledger complete: every closed trade has costs, tax and the closing rule.

## 6. Guardrails

- No new indicators until WP-A to WP-C show the existing ones add value over baselines.
- The LLM stays a narrator and tagger; it never sets thresholds, offsets or sizes.
- Paper results never change live margin, tax or P&L; auto-promotion stays off until WP-G criteria are met and you approve.
- Reports are model output, not investment advice; costs and tax are indicative.
- Every work package ships with tests that run in CI and leave the tree clean.

---

## 7. Report Samples (`docs/report-samples/`) — New Rendering Engine

**SA-30 (18-Dec-2026): sample HTML files removed for privacy.** The three sample reports (`report_0920_opening.html`, `report_0930_live.html`, `report_1545_close.html`) published real capital, P&L and holdings and were removed from the repo tree; `tests/test_render_report.py::test_no_live_data_samples_are_committed` guards against reintroduction. They remain in git history until the `git filter-repo` purge.

A standalone renderer **`docs/report-samples/render_report.py`** (297 lines, added in commit `bb24e2e`) implements the **modern Manrope/CSS-variables, responsive-grid layout** used by the three sample reports (archived):
- `report_0920_opening.html` (82 737 bytes) — Opening report, 09:20 AM (REMOVED)
- `report_0930_live.html` (80 276 bytes) — Live report, 09:30 AM (REMOVED)
- `report_1545_close.html` (80 070 bytes) — Close report, 03:45 PM (REMOVED)

### What it does
- Parses prior-interval HTML reports (produced by `report_html_renderer_v2.convert_report_markdown_to_html()`) using BeautifulSoup.
- Extracts all KPIs, tables, Greeks, stress scenarios, directives, floor cushions, roll triggers, and data-health flags.
- Rebuilds the report into a clean, dark/light-safe single-page layout with:
  - **Hero bar** – Net P&L, ROI%, sleeve delta strips (Pillars / Swings / Options), data-flag count
  - **"What to do" actions** – chip-coded actions (Trim / Watch / Hold / Harvest / Optional add) with rationale
  - **Shares & Options together** – sleeve money table, Nifty/Bank Nifty roll-trigger ladders, combined stress matrix
  - **Market & engine state** – 18-key grid (signals, breadth, directives, derivatives, theta velocity, macro, data health, self-heal, Pring K, forecast scorecard)
  - **Engine checks** – auto-detected inconsistencies (e.g., "M&M add vs floor 3.1%", "VIX percentile 0.0%", "theta mismatch")
  - **All 20 holdings table** – days, return%, net, progress, cushion, score, pill badge, risk bucket
  - **Options book** – open legs with Entry → Live, 15m decay, trade decay, net P&L, status + roll trigger + Greeks
  - **Closed today** – realized rolls with entry/exit timestamps and net P&L
  - **Full engine report** – collapsible `<details>` sections preserving all original tables

### Email / XSS safety
- All user content escaped via `html.escape()`
- CSP meta tag in `<head>` (`default-src 'none'; style-src 'unsafe-inline' https://fonts.googleapis.com; font-src https://fonts.gstatic.com; img-src 'self' data:;`) — Phase-5 hardening landed with the §7.1 implementation
- `color-scheme: light dark` for native dark-mode support
- Inline Manrope font from Google Fonts (`display=swap`)

### Validation
Regenerated from the Dec 8 interval sequence (`reports/2026/12/08122026`, 31 intervals, `--context 1`): every interval rendered with `100.0% of source numbers` and full tables parity (e.g. `14/14 tables`). `report_0920_opening.html` (82 737 B) regenerated byte-identical to the committed sample; `report_0930_live.html` and `report_1545_close.html` regenerated at 80 331 / 80 338 B vs committed 80 276 / 80 070 B (small drift from the `ladder()` zero-span guard and upstream HTML changes — content coverage still 100%). The committed sample HTMLs themselves were never overwritten.

### Tests (added)
- `tests/test_render_report.py` — smoke test covering `parse()`, `track()`, `build()`, and end-to-end generation of the three sample titles.

### Production pipeline note
The live pipeline (`mobile_desktop_runner.py:2727`, `trading_automation_engine.py:2063`) still uses `report_html_renderer_v2.convert_report_markdown_to_html()` (email-safe tables). The samples provide the modern UI reference. A future phase can wire `render_report.py` into the runner when the CSS-variable layout is approved for email clients — see §7.1 for the agreed zero-risk plan (shadow generation first; production path unchanged until validation passes).

---

## 7.1 Zero-Risk Augmentation Plan — One-Minute View Beside the Working Report

**Status: IMPLEMENTED 2026-12-09 (Phases 0–5 code landed, all flag-gated OFF by default). Decision honored: the working report was NOT replaced; the new rendering runs beside it, is shadow-validated, and is only promoted (attach/primary) by explicit flag flips. Rollback at any phase = set the flag off.**

The current path — `CanonicalReportAssembler.assemble_report()` → `report_html_renderer_v2.convert_report_markdown_to_html()` → `interval_HHMM.html` / `current_interval.html` → email — is proven, email-safe, and covered by tests (incl. XSS escaping, CSP, stable `sec-*` IDs from WP-E). The report-samples engine is an HTML→HTML re-renderer (BeautifulSoup), so it must never sit on the critical dispatch path: if it crashes, drifts against new markdown, or the host lacks BeautifulSoup, production delivery must be unaffected. This plan is report-only: no settlement/P&L logic is touched.

### Phase 0 — Freeze production (no change) ✅ DONE
- `convert_report_markdown_to_html()`, email body/subject, `current_interval.html`, and existing attachments stay byte-for-byte identical. Verified in shadow validation: production input digests unchanged after a full shadow run.

### Phase 1 — Shadow generation ✅ DONE (`one_minute_report.py`)
- **SA-33 (18-Dec-2026): prototype retired.** `one_minute_report.py` no longer loads `docs/report-samples/render_report.py` via importlib. It now renders natively via `report_priority_layer.render_priority_layer()` (ViewModel first, markdown parse fallback) from the interval markdowns (`interval_*.md`), wraps the fragment in a complete email-safe HTML document (CSP, email-card structure from `report_html_renderer_v2`), and supplies prev-interval JSON as `prev_kpis` deltas. No BeautifulSoup dependency. The prototype remains as labelled `ARCHIVED PROTOTYPE` archive under `docs/report-samples/` (SA-15 hygiene test guards the label).
- Called in `_run_phase_render_and_dispatch` in `mobile_desktop_runner.py` **after** `current_interval.html` is written and **before** `_run_phase_distribute` — production artifacts already exist before the new renderer runs.
- Entire call wrapped in `try/except` → logs `ONE_MINUTE_SKIPPED` and continues. Dispatch never depends on it. The wrapper itself never raises (returns a result dict with `ok/reason`).
- **Stateless rebuild per interval** (mirrors the CLI exactly): parse today's `interval_*.html` files in time order, `track()` each, render only the latest with its predecessor. Restart-safe; avoids stale global `LEG` state (ledger cleared per rebuild). ~4 s per interval on this host — acceptable off the critical path.
- First interval of the day renders with `P=None` — verified safe: `render()` guards all `P` uses (`pdelta`, `since`, net delta). Covered by tests.
- Output: `interval_HHMM_<kind>_one_minute.html` in the same daily folder (engine `@` → `<HHMM>_<kind>`).
- Gate: env flag `ENABLE_ONE_MINUTE_VIEW` (default off). Off = zero behaviour change (runner hook is a no-op returning a disabled result).
- Sidecar `interval_HHMM_one_minute.json` (via `atomic_write_json`) capturing `render()`'s return tuple: kind, action count, data-flag count, coverage %, tables parity, missing numbers, inputs parsed, parse errors, `ok/error`.
- Two sample-engine fixes landed with this phase: CSP meta tag (Phase-5 hardening pulled forward — meta-only, no behaviour change) and the hero subtitle now uses the computed options margin `om` instead of the hard-coded `1970783`.

### Phase 2 — Shadow validation ✅ DONE (2026-12-09, Dec-8 archive)
- Incremental shadow run over all 31 Dec-8 intervals via the wrapper: **31/31 OK, 0 failures, worst coverage 100.0%, tables parity every interval** (final: Close, 4 actions, 2 flags, `16/16 tables`, no missing numbers). Production input SHA-256 digests identical before/after. ~132 s total (~4 s/interval).
- Any future regex-drift miss shows up in the sidecar `missing` list immediately — the early-warning system before users ever see the new layout.
- Remaining before promoting flags: one **live** session with `ENABLE_ONE_MINUTE_VIEW=true` and a manual sidecar review (action/flag counts vs the Tier-2 summary). This is an operator step, not a code step.

### Phase 3 — Attach & link ✅ DONE (flag-gated)
- `_run_phase_distribute` receives the shadow result (`one_minute=` param, default `None`); with `ENABLE_ONE_MINUTE_ATTACH=true` (or PRIMARY, below) the file is passed to `send_milestone_report(one_minute_attachment=...)`, which attaches it (same 20 MB cap as other attachments; oversize/read failures log `ONE_MINUTE_ATTACH_SKIP` and send proceeds) and appends `One-minute view: <filename>` to the plain-text body plus an HTML note. Email body HTML otherwise unchanged.
- Note: the pre-existing event-alerts body append in `send_milestone_report` happens after `alt.attach(...)` and therefore does not reach the MIME parts (pre-existing bug, left untouched); the one-minute note is deliberately folded in *before* the parts are built.

### Phase 4 — Dashboard access ✅ DONE
- `SafeDashboardHandler` gained `/one_minute/latest.html` → 302 to the newest `*_one_minute.html` under `reports/` (404 with guidance when none exists). Files are also directly reachable under the existing `/reports/` prefix.
- Dashboard gained a `⚡ One-Minute View` badge button (`#btnOneMinute`) and `webapp_dashboard.html?view=one-minute` auto-redirects to the latest view. Default dashboard unchanged.

### Phase 5 — Cutover ✅ DONE (flag-gated; default OFF)
- `ENABLE_ONE_MINUTE_PRIMARY=true` implies attach; **the one-minute HTML document becomes the email HTML body** (with a compact footer: event alerts + pointers to the attached full report). The production HTML is no longer embedded as the body in this mode — it remains attached (`interval_HHMM.md` + `.html`) and on disk exactly as before (disk/dashboard generation unchanged). The plain-text part always carries the full markdown report. If the one-minute file is missing/unreadable/oversized/not a full document, dispatch falls back to the production body + Phase-5 banner (`ONE_MINUTE_PRIMARY_FALLBACK`) — mail is never lost. Superseded 2026-12-10: the original Phase-5 behaviour (banner only, production body embedded).
- CSP meta tag added to the sample engine (landed with Phase 1). Font/CDN behaviour in mail clients remains an operator check during the live shadow session.
- **Option B — email-safe inlining ✅ DONE 2026-12-11 (`test_116`)**: mail clients strip `<style>` blocks/external fonts, so the raw PRIMARY body rendered un-themed in mail (the production renderer survives via inline `style=`; the sample engine relies on a `<style>` block + CSS vars). `_resolve_one_minute_body` now transforms a *copy* of the document via `_inline_email_css` (runner): light `:root` vars resolved to literal values, engine class rules expanded to inline `style=` (specificity → source-order cascade, existing inline styles win, `var(--x)` in pre-existing inlines also resolved), `<style>` + font `<link>` removed. `@media`/dark-scheme rules are skipped — email renders the file's canonical light theme. The on-disk file and the attached copy are untouched (browser rendering stays canonical); any transform failure returns the raw document. Kill-switch `ENABLE_ONE_MINUTE_EMAIL_INLINE=false` (default on; PRIMARY itself remains opt-in).
- **Rollback at every phase = set the flag(s) off.** The production path was never altered, so rollback is instant and lossless.

### Flags (`.env`)
| Flag | Default | Effect |
|---|---|---|
| `ENABLE_ONE_MINUTE_VIEW` | off | Shadow generation + sidecar per interval |
| `ENABLE_ONE_MINUTE_ATTACH` | off | Also attach one-minute HTML to milestone emails (+ body note) |
| `ENABLE_ONE_MINUTE_PRIMARY` | off | Implies attach; one-minute HTML replaces the email HTML body (production MD/HTML stay attached + on disk; plain text keeps full markdown) |
| `ENABLE_ONE_MINUTE_EMAIL_INLINE` | **on** (when PRIMARY on) | Option B: PRIMARY body copy is CSS-inlined for mail clients (vars resolved, `<style>`/font link stripped); set `false` for the raw document. Attachment/disk always canonical |

### Tests & docs ✅ DONE
- `tests/test_one_minute_report.py`: flag-off no-op, shadow generation (attach stays off), attach gating, first-interval `P=None`, corrupt predecessor tolerated, missing dir never raises, latest-file lookup, email note/attachment present-vs-absent (SMTP captured), dashboard button/route/`?view=` presence.
- `tests/test_render_report.py`: end-to-end Opening+Live generation now actually runs (previously skipped on a non-existent `interval_0915.html` fixture), CSP asserted in output, first-interval `P=None` test added.
- Full suite: 167 passed + the new 17; the one full-suite failure observed (`test_36_forward_strike…`) is pre-existing MCP-subprocess flakiness — it passes standalone and in-class (115/115).

---

## 7.2 Cleanup Audit — Dead-Code Sweep & WP-A/F/G Wiring (2026-12-10)

Triggered by the 2026-12-10 email outage (`9638413` undefined-name regression). A repo-wide trace (entry points → `_run_phase_*` seams → call graph) found ~40 never-called functions. Disposition:

- **Group A — deleted** (24 helpers + `OptionsDecayScrubber` class + their tests): `derivatives_engine` PCR/max-pain/GEX/rollover/IV-skew/orderbook/health helpers (production computes these inline), `stock_action_engine` Renko/Ichimoku/ATR-Chandelier, `forecast_engine` key-levels/quantile-bands/robust-OLS/3× walkforward backtests, `exchange_specs.estimate_index_vwap_settlement` (CAS-5 display now fed by literal estimates in tests; booking path unaffected), `trading_automation_engine` web-search plumbing + `audit_strangle`, runner's `get_latest_completed_interval`/`get_latest_log_pointer`/`_load_holiday_calendar`. Tests `test_17/26/27/43/44/62/71/98` trimmed to live paths; `test_89`, `test_E02`, `test_E04` deleted with their subjects.
- **Group B1 — wired**: `record_iv_snapshot` now persists per-interval IV snapshots from live book Greeks in `_run_phase_oi_and_snapshot` (WP-B term structure/skew finally has a data source); startup backfill in `main()` fetches 3y bars via `fetch_multi_year_market_bars` when `daily_market_snapshot` is below the 750-row SLO (fail-soft, skipped under `--test`).
- **Group B2 — wired**: WP-G `compare_horizon_vs_baseline` runs every interval in the forecasts phase (baseline = cross-horizon mean expectancy, stored as `baseline_comparison`, telemetry on beats); WP-F weekly digest sends Fridays 20:45 from `_run_phase_distribute` (ledger + review metrics + decision-log count), fail-soft. Deleted instead: `get_chain_summaries`, `update_rolling_forecast_metrics`, `_daily_backup` (backup machinery is `_backup_dir`/`_restore_db`/pre-migration snapshots — untouched).
- **Kept deliberately**: `BaseMarketDataProvider` trio + `UnifiedMarketPipeline` (V-15 stubs, unused by the runner — flagged for a future decision), `record_realized_option_trade` (public seeding API over `_insert_realized_option_row`), tax-rate helpers in `cost_and_tax_model` (used via `default_tax_profile` attributes).
- **Static gate**: `test_108_no_undefined_names` (stdlib `symtable`) fails CI on any undefined-name reference — proven to flag the original `9638413` bug. It also surfaced 4 latent instances, now fixed (`forecast_engine` datetime/IST_OFFSET, `trading_automation_engine` `_logger`, `interval_feedback_loop` `logging`, typing imports in `kite_mcp_server`/`llm_market_analyst`).
- **Tests**: `test_109` (IV wiring), `test_110` (backfill guard), `test_111` (WP-G compare), `test_112` (WP-F digest wiring).

> Lesson recorded: "implemented + unit-tested" ≠ "wired". Every work package needs at least one end-to-end seam test through `_run_phase_*` (see `test_distribute_reaches_send_milestone_report`, `test_109`).

---

## 7.3 Data Analysis Catalog (`docs/DATA_ANALYSIS_CATALOG.md`)

Full map of the four WP-A tables × analyses × cadence × surfaces, plus ranked enhancements (E1–E8):

- **Running today:** A1 realized-vol suite, A2 volatility context (VRP/term/skew/expected-move), A3 percentile-based macro VIX regime → width multiplier, A4 Data Health SLOs — all every interval.
- **Top gaps found:** A5/A6 readers still read `derivatives_snapshot` instead of `daily_market_snapshot` (E1 ✅ `ef2be08`); `volatility_context` absent from `interval_kpis` JSON (E2 ✅ `ef2be08`); WP-C `forecast_move_quantiles` unwired with the ≥250-row real-data gate ~4 trading days away (E4); `chain_summary` written but never read (E6).
- **Backfill ceiling:** Bhavcopy MCP caps at ~12mo/246 bars; 750-row SLO now accumulates via daily capture (attempt-once marker `f748e05`).

---

## 7.4 Protocol Hardening & Decay-Verdict Split (2026-12-11)

Triggered by the 2026-12-11 OS-suspend incident (laptop suspended ~4.5h; on resume the scheduler burst through every stale slice, including live book mutations under stale labels). Log review of 10-11 Dec exposed a **protocol cluster** — each item violated a stated desk protocol while unit tests stayed green (the §7.2 lesson again: seam tests or it didn't happen):

| Violation | Evidence | Fix |
|---|---|---|
| Stale slices mutated the book (put roll + harvest under "09:02" at 15:15) | Defense phase keyed off `is_trading_day` only, never wall clock | `_is_live_session_window()` (09:15–15:45 IST) gates all three defense mutation paths (`test_123`) |
| Email subject `NO ACTION` while push said `ACTION: EXIT …` | `action_headline` existed in `build_email_subject` but distribute never passed it | Headline derived from `push_alert`, threaded through (`test_124`, distribute-seam) |
| Silent >120 s scheduler waits (indistinguishable from hang) | Deliberate no-heartbeat branch | Sparse ~15-min `HEARTBEAT` in that branch (`test_126`) |
| Banner 🟢 OPEN at 07:15 pre-open; "Live Streamed Feed" on 629 m-old tape; banner clock captured before the ~89 s bridge refresh | `is_trading_day`-only badge; feed-age-blind label; `main()` ordering | PRE-OPEN/POST-CLOSE badges; session+age-aware label; clock re-read after refresh (`test_125`) |
| Duplicate bare `[LLM_GEMINI_FAIL]` log lines | `LLMMarketAnalyst._log` printed *and* called the injected logger | Emit only through the injected logger (`test_126`) |
| Suspend resume bursts through stale slices | `now >= trigger` latch fired every elapsed slice | `RESUME_SKIP` guard (>10 min stale non-critical skipped; critical tags still run) — `test_117` |

### Decay-verdict split (`interval_feedback_loop.py`, `test_127`)

`_compute_decay_velocity` previously classified **everything not positively decaying** as `PREMIUM_EXPANSION` — including measured-flat slices (`avg_decay == 0.0`, e.g. frozen quotes during the suspend burst) and slices with no measurable leg (`active_legs == 0` → default 0.0). `evaluate_self_healing_feedback` incremented `premium_expansion_streak` on that verdict, so ≥2 flat/no-data slices phantom-widened `width_scale` 1.15→1.30 (live evidence: `streak=9` on `+0.00%` slices in `current_interval.json`, 2026-12-11).

**Semantics now (operator-approved split):**

| Verdict | Condition | Streak | Width effect |
|---|---|---|---|
| `PREMIUM_EXPANSION` | measured `avg_decay < 0` (premiums rose) | **increments** | widens at ≥2 (unchanged) |
| `FLAT_NO_PREMIUM_CHANGE` | measured `avg_decay == 0.0` | **resets to 0** (strict-consecutive) | none from streak |
| `NO_DECAY_DATA` | no leg with usable `prev_prem` | **holds previous streak** | unchanged (held streak may keep prior widening) |
| `SLOWER_DECAY` / `TARGET_VELOCITY_MET` / `ACCELERATED_DECAY` | positive decay | resets | none from streak |

Realized-loss widening (`realized_fno_net < 0 → 1.30`) is untouched, as are leg-level directives (none read the verdict).

**Rationale / risks accepted:** measured-flat is neutral evidence and must not fabricate adverse evidence; missing evidence must neither fabricate nor erase genuine prior evidence (hence hold, not reset — the masked-expansion risk during frozen quotes is covered by the held streak + realized-loss path + feed-outage alerts). Classification uses the 2dp-rounded `avg_decay` (boundary error <0.005%/slice, negligible). Per-leg offsetting decays can still average to flat (pre-existing; per-leg streaks would be a larger change — deferred). Flat frozen quotes remain a feed-staleness problem addressed by `data_outage`/`VIX_STALE` alerts, not by this verdict.

---

## 7.5 P3 — Compact HTML Email Body (✅ COMPLETE Dec 2026)

**Objective:** Eliminate Gmail 102 KB clipping by moving from per-cell inline styles to CSS class-based rendering + size-budget guard.

| Metric | Pre-P3 | Post-P3 |
|--------|--------|---------|
| Email HTML size | 50+ KB | **~16.6 KB** |
| Size budget | None | 102 KB (configurable via `SUTRANA_EMAIL_BODY_MAX_BYTES`) |
| Rendering | Inline `style=` per cell | Single `<style>` block with CSS classes |

**Key Changes in `report_html_renderer.py` (original, modularized to `report_html_renderer_v2.py`):**
- `convert_report_markdown_to_html()` — uses CSS classes: `tbl`, `tbl-th`, `tbl-td`, `pill`, `num`, `num.pos`, `num.neg`, `bg-alt`, `bold-row`
- `fit_email_body(html: str, max_bytes: int = 102_000) -> str` — preserves Top Intelligence Banner + Section 1 (forecast) + Section 2 (options tables) + footer; drops trailing `<details>` sections (commentary/glossary) with `<!-- [Section N truncated – see full report on dashboard] -->` notice
- All user content escaped via `html.escape()` — XSS safe

**Tests:** `test_round2.py::test_fit_email_body_truncates`, `test_round2.py::test_fit_email_body_preserves_priority`

---

## 7.6 P4 — FLD Time-Cycle Upgrade (✅ COMPLETE Dec 2026)

**Objective:** Enrich FLD return signature with cycle phase, ZigZag pivot, half-cycle anchor, and trend strength for better Gann fade suppression and regime awareness.

**Key Changes in `cycle_regime_analyzer.py`:**
- `compute_fld(close: np.ndarray, fld_len: int = 10) -> dict` returns:
  ```python
  {
    "cycle_phase": "EXPANSION" | "CONTRACTION" | "TRANSITION" | "INVALID",
    "zigzag_pivot": float,        # last ZigZag(5%) pivot price
    "half_cycle_anchor": int,     # bars since last half-cycle turn
    "trend_strength": float       # ∈ [0, 1] directional persistence
  }
  ```
- New `compute_zigzag(close: np.ndarray, pct: float = 5.0) -> list[float]` — identifies swing highs/lows using 5% ZigZag filter
- `cycle_phase` logic:
  - **EXPANSION** = higher highs + higher lows
  - **CONTRACTION** = lower highs + lower lows
  - **TRANSITION** = mixed
  - **INVALID** = insufficient data
- `trend_strength` = normalized directional persistence (0 = choppy, 1 = strong trend)
- Consumed by `forecast_engine.py` Gann Square of 9 fade suppression gate: `FLD_BULLISH_GO` + bullish VWAP or `FLD_BEARISH_GO` + bearish VWAP suppresses ±8 pts Gann fade

**Tests:** `test_sa15.py::test_fld_return_signature`, `test_sa15.py::test_zigzag_pivot_detection`, `test_sa15.py::test_cycle_phase_enum`

---

## 8. Guardrails
