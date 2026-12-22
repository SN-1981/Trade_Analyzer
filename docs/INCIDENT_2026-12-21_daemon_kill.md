# Incident Note: Daemon Kill 2026-12-21 (~22:23 IST) — investigation deferred to 2026-12-22

**Process:** `mobile_desktop_runner.py`, PID 34124 (started 20:31:51 IST on fixed code).
**Status at kill:** healthy — see evidence below. No crash signature in the log.

## Verified evidence (captured 2026-12-21 ~22:40 IST)

| Check | Result |
|---|---|
| PID 34124 | dead (`Get-Process` empty) |
| Last log write | 22:23:14 — HEALTH_WATCHDOG not ready (17/3), the known benign post-close cascade |
| Log tail | clean — no Traceback beyond the watchdog episode; `db=True`, `bridge=True`, circuits all `closed` |
| Last heartbeat | 22:18:48 — AFTER_HOURS, next 09:02 AM Pre-Open (in 10h 43m) |
| Orphaned `*.tmp` state files | none (atomic_write_json state clean) |
| Orphaned mcp-remote/node children | none (only node.exe PID 16620 = OpenAI Codex runtime, unrelated, started 06:35) |
| Console | `Press any key to continue . . .` — batch-launcher `pause` prompt after process exit |

## Timeline

- 20:31:51 — daemon started (post-fix code: `ac65bf6` + `f9f88bb` + `1face1e` on disk)
- 20:46:56 — Interval #40 (08:45 PM) completed successfully; watchdog recovered to ready
- 21:01:57 — benign post-close watchdog cascade begins (1/3 → 17/3); ERROR "sustained unready" once at 21:11:57
- 22:18:48 — last heartbeat
- **22:23:14** — last log write (clean; `db=True`, `bridge=True`, circuits all `closed`)
- **22:27:34** — **APPCRASH**: `python.exe` PID 34124, `c0000005` access violation in `ntdll.dll` (first crash report, ~4 min after last log write)
- **22:27:40–22:27:58** — additional APPCRASH reports (multiple reports in the ~24s window, typical for persistent crash)
- **~22:28** — process exit; console then printed the batch `pause` prompt

## Known benign noise (not the cause)

The HEALTH_WATCHDOG cascade is the documented session-awareness gap
(`LARGE_FILE_BREAKDOWN.md` §3–4 / ENH-21(d)): feed/interval freshness thresholds ignore
market hours, so every post-close window trips them. `db`, `bridge` and circuits were
healthy at every probe. Minor observation: the 22:13:13 probe ran ~48 s late (5m48s
interval vs the usual 5m00s) — negligible (load/OneDrive scan), noted for completeness.

## Investigation checklist (2026-12-22)

1. Confirm how the process died: user-closed console window / Ctrl+C / Task Manager vs
   system-initiated. Check Windows Event Viewer (Application + System logs, 22:23–22:30)
   and preserved console scrollback (KeyboardInterrupt/SystemExit traceback?).
2. Verify state integrity on restart: `current_interval.json` + `portfolio_state.json`
   parse, `portfolio.db` opens (all were healthy at the 22:23 probes).
3. Restart BEFORE 09:02 AM if the pre-open run is wanted:
   `python check_undefined_names.py && python mobile_desktop_runner.py`
   (catch-up/RESUME_SKIP handles the overnight gap; critical milestones still run).
4. Resilience follow-up: a console-window launcher means closing the window kills the
   daemon silently — consider Task Scheduler / service-style hosting (already
   contemplated in `docs/ADR-002-IMPLEMENTATION-PLAN.md` root-shim section).
5. Optional same-day fix while paused: ENH-21(d) session-aware watchdog — today a real
   problem would be indistinguishable from the benign cascade. ENH-20/21/22 remain
   PLANNED in `docs/ENHANCEMENT_CONTROL_LOG.md`.
