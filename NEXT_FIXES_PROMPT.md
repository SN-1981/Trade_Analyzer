# SuTrAna: sequenced fix prompt (updated for commit `b82c76b`)

Paste everything below the line into your coding agent, in your local clone of `Trade_Analyzer`.

---

You are working in my local clone of the SuTrAna repository (`Trade_Analyzer`). Read first: `sutrana_fix_status_and_todo.md` sections **10.13** (independently verified status at `b82c76b`), **10.14** (new findings V-47 to V-53) and **10.15** (work order), then `docs/ENH-16-ANALYSIS-FORECAST-REPORTING-PLAN.md`. **Section 10.15 is the source of truth for the order of work.**

## Step 0: sync and report (no code changes yet)

1. Run `git fetch`, `git status`, `git log -5 --stat`. Tell me what changed since `b82c76b`, and whether it affects any open item.
2. Run `python -m pytest -q`. Report pass and fail counts (103 expected at `b82c76b`). If anything fails, stop and show me.
3. Run `git ls-files | grep -Ei "\.db|bak|state\.json|current_interval|llm_usage|\.eml"` and report what is tracked.
4. Show me your plan for **Phase 1C** and wait for me to say **go**.

## Rules

- **One phase at a time.** Finish, run the full suite, then stop and report: tests passing, files changed, any deviation. Do not start the next phase until I say **go**.
- **Phases 1 and 9 are mine** (git history and my live `portfolio.db`). Do not run `git filter-repo`, force-push, or modify my live database. A read-only dry run is fine.
- **Commit locally, do not push.** One commit per item: `fix(V-xx): <what>`.
- **Never commit** databases, `portfolio_state.json`, `current_interval.*`, `llm_usage.json`, `alert_state.json`, `outbox/`, tokens or real email addresses.
- **Every fix gets a test** that runs in a temp directory and leaves `git status` clean.
- **Be honest in the todo file.** Mark ✅ only when the "Done when" check passes and show the command and result. Otherwise mark ⚠️ and say what remains. Do not mark something complete because code exists. Measure sizes the same way I do (AST def-to-end) when you report function lengths.
- **Stay in scope.** If you find a new problem, add it as a new V-number and carry on.
- **Do not enable** `ENABLE_AUTO_PROMOTION` or `ENABLE_CALENDAR_ROLL_W0_TO_W1`, and do not change their defaults.
- **Ask me** before deleting files, choosing a data source for history, or changing the email schedule.

## Sequence

0. **Sync and report** (above).
1. **Phase 1 (mine):** V-01 remainder and V-31. Prepare exact commands and wait.
2. **Phase 1C, make the multi-horizon learning honest** (start here):
   - **V-47** record one observation per **closed paper trade**, not per 15-minute snapshot; require n ≥ 30 closed trades per horizon and underlying, a Wilson lower bound above the baseline containment, positive expectancy and a tail check before `promotion_ready`.
   - **V-48** update `safety_multiplier` once per closed trade, with shrinkage and a daily cap.
   - **V-49** promotion must require a live quote and spread check, never overwrite a same-name ACTIVE leg, and read margin and capital cap from config or the broker endpoint with no hardcoded default.
   - **V-52** stop `INSERT OR REPLACE` on `options_legs` from overwriting history (use a collision check or a composite key).
   - **V-44** use `None` as the "no quote" signal in the put-roll path; remove the `45.0` / `140.0` sentinels.
3. **Phase 1D, measurement honesty:** **V-50** (real `daily_bars` for the backtest; label generated runs `SYNTHETIC SMOKE TEST`; retitle or remove the current backtest doc), **V-51** (hit rate shown with the base rate; do not count flat days as directional hits).
4. **Phase 4 remainder:** V-05 stored per-trade tax (cross-trade set-off; rebate and surcharge bands, confirm rules with my CA), then audit V-35 and V-43.
5. **Phase 8 remainder:** V-27, V-28 (`run_interval` to ≤ 150 lines, one function per commit with characterization tests first), V-53.
6. **Phase 9 (mine):** V-17 and V-02 data checks.
7. **Enhancements, only after steps 2 and 3 are done and I say go:** follow `docs/ENH-16-ANALYSIS-FORECAST-REPORTING-PLAN.md` in the order of its section 4 (WP-A data foundation first). Do not start WP-C before WP-A.

## What to start with right now

Do **Step 0** and stop. After I say **go**, do **Phase 1C** in this order: V-47, V-48, V-49, V-52, V-44. Wait for **go** before Phase 1D.
