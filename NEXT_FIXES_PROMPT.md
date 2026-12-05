# SuTrAna: sequenced fix prompt (updated 04-Dec-2026, after the CAS / settlement-safety patches)

Paste everything below the line into your coding agent, in your local clone of `Trade_Analyzer`.

---

You are working in my local clone of the SuTrAna repository (`Trade_Analyzer`). Read first: `sutrana_fix_status_and_todo.md` sections **10.13** to **10.16a** (verified status, new findings, and the progress log), and `docs/ENH-17-CAS-VWAP-SETTLEMENT-PLAN.md` (new NSE closing-auction and VWAP-settlement rules from Monday 7 Dec 2026; the first expiry under them is Tuesday 8 Dec).

## Step 0: sync and report (no code changes yet)

1. `git fetch`, `git status`, `git log -5 --stat`. Tell me what changed since commit `6dada96`.
2. Check that the two settlement-safety commits are present: `git log --oneline | grep -E "ENH-17|V-54"`. They add `exchange_specs.py` rules (`settlement_basis`, `session_times`), the `expiry_settlement` table, `PENDING_SETTLEMENT` handling, and `tests/test_settlement_safety.py`. **If they are missing, stop and tell me.**
3. `python -m pytest -q` (137 expected). If anything fails, stop and show me.
4. Show me your plan for **Phase A** and wait for me to say **go**.

## Rules

- **One phase at a time.** Finish, run the full suite, then stop and report: tests passing, files changed, any deviation. Do not start the next phase until I say **go**.
- **Never book or settle P&L from uncertain data.** Booking an expired leg is irreversible. If a price is stale, missing or not tied to the expiry date, the correct result is "pending", never a guess.
- **Phases mine:** the git-history cleanup (V-01 and V-31) and anything that modifies my live `portfolio.db`. Do not run `git filter-repo`, force-push, or write to my live database. A read-only dry run is fine.
- **Commit locally, do not push.** One commit per item: `fix(V-xx): <what>`.
- **Never commit** databases, `portfolio_state.json`, `current_interval.*`, `llm_usage.json`, `alert_state.json`, `settlement_prices.json`, `outbox/`, tokens or real email addresses.
- **Every fix gets a test** that runs in a temp directory and leaves `git status` clean. Test the failure path (feed down, missing price, empty premium), not only the happy path.
- **Be honest in the todo file.** Mark ✅ only when the "Done when" check passes and show the command and result. Otherwise ⚠️ with what remains.
- **Stay in scope.** If you find a new problem, add it as a new V-number and carry on.
- **Do not enable** `ENABLE_AUTO_PROMOTION` or `ENABLE_CALENDAR_ROLL_W0_TO_W1`.
- **Ask me** before choosing where to fetch NSE's published settlement price, changing the email schedule, or deleting files.

## Sequence

0. **Sync and report** (above).
1. **Phase A, finish the stale-data handling (V-56 remainder).** When the feed is stale or missing, the report body must withhold the overnight forecast block and show the technical regime as `NO_DATA` (today it still prints "BULLISH_GAP_UP +56 pts" and "STRONG_BULLISH at 0.00%" from the cached price). Test with a feed-down run of the 08:45 PM interval.
2. **Phase B, CAS timetable and labels (V-57, ENH-17 CAS-4).** Replace the hardcoded 15:15 "Terminal Square-Off", 15:30 "Cash Market Close" and the F&O boundaries (about `portfolio_manager.py` 2242-2244, `mobile_desktop_runner.py` 2980 and 3013) with values from `exchange_specs.session_times`. From 7 Dec the 03:30 PM figure is **provisional** (official close comes after the auction); the 04:30 PM and 08:45 PM runs use the official close. **Ask me** whether to keep a self-imposed exit time on expiry day.
3. **Phase C, expiry-day report block (CAS-5) and the VWAP estimator (CAS-3).** A "Settlement mechanics" section on expiry days (basis, status PENDING / FINAL, published price when known). The 15:00 to 15:30 window VWAP estimate is for display only, labelled `ESTIMATE`, and never used for booking.
4. **Phase D, automatic fetch of the published settlement price.** Only after I confirm the source and timing for weekly index options. Until then the entry path is `settlement_prices.json`.
5. **Phase E, make the multi-horizon learning honest** (V-47, V-48, V-49, V-52, V-44), then **measurement honesty** (V-50, V-51), as described in todo section 10.14.
6. **Remaining items** from todo 10.15 in order: V-05 stored per-trade tax, V-27, V-28, V-53.
7. **Enhancements** (`docs/ENH-16-ANALYSIS-FORECAST-REPORTING-PLAN.md`) only after Phases A to E and I say go.

## What to start with right now

Do **Step 0** and stop. After I say **go**, do **Phase A**.
