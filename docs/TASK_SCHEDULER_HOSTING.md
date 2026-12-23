# Task Scheduler Hosting for SuTrAna Runner

## Purpose
Run `mobile_desktop_runner.py` under Windows Task Scheduler instead of interactive console. This eliminates:
- QuickEdit console freeze (no console = no selection block)
- Process death on console close (Task Scheduler runs in session 0 / background)
- Silent kills without evidence (Task Scheduler records exit codes + timestamps)
- Manual restart requirement (auto-restart on failure with exponential backoff)

## Quick Setup (PowerShell as Administrator)

```powershell
# 1. Create the task
$action = New-ScheduledTaskAction -Execute "python.exe" -Argument "-m mobile_desktop_runner" -WorkingDirectory "C:\Users\sunil\OneDrive\trade-analysis\latest"
$trigger = New-ScheduledTaskTrigger -AtStartup
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 5)
$principal = New-ScheduledTaskPrincipal -UserId "SYSTEM" -LogonType ServiceAccount -RunLevel Highest
Register-ScheduledTask -TaskName "SuTrAna Runner" -Action $action -Trigger $trigger -Settings $settings -Principal $principal -Description "SuTrAna Trading Desk Protocol Runner (auto-restart, no console)"
```

## Key Settings Explained

| Setting | Value | Reason |
|---------|-------|--------|
| **Trigger** | At startup | Runs before user login, survives reboots |
| **Principal** | SYSTEM / ServiceAccount | No interactive session, no console |
| **RunLevel** | Highest | Required for `faulthandler` / WER dumps |
| **RestartCount** | 3 | Auto-retry on crash (exit code != 0) |
| **RestartInterval** | 5 min | Exponential backoff handled by Task Scheduler |
| **AllowStartIfOnBatteries** | True | Laptop-friendly |

## Verification

```powershell
# Check task status
Get-ScheduledTask -TaskName "SuTrAna Runner" | Get-ScheduledTaskInfo

# View last run result (0 = success, 0xC0000005 = access violation)
Get-ScheduledTask -TaskName "SuTrAna Runner" | Get-ScheduledTaskInfo | Select-Object LastRunTime, LastTaskResult, NextRunTime

# View Task Scheduler operational log (Event ID 200/201 = action start/complete, 102 = failed)
Get-WinEvent -LogName "Microsoft-Windows-TaskScheduler/Operational" -MaxEvents 20 | Where-Object { $_.Message -like "*SuTrAna*" }
```

## Exit Code Mapping (for Task Scheduler History)

| Exit Code | Meaning | Action |
|-----------|---------|--------|
| `0` | Clean shutdown (SIGTERM/SIGINT) | Normal |
| `1` | Configuration error / lock conflict | Check logs |
| `2` | `--test` / `--clean-logs` completed | Normal for one-shot |
| `0xC0000005` (3221225477) | Access violation (c0000005) | **Check `CrashDumps\` + `crash_traceback_*.log`** |
| `0xC000013A` (3221225786) | Ctrl+C / Console close | Should not occur under Task Scheduler |
| Other > 0 | Unhandled Python exception | Check `logs/` + `crash_traceback_*.log` |

## Integration with Existing Monitoring

1. **Health Watchdog** (`health_watchdog.py`): Still runs inside the process, probes `/ready` endpoint. If `ENABLE_AUTO_RESTART=true`, it spawns a new process via `subprocess.Popen` (not `os.execv`). Task Scheduler will see the old process exit and may also restart — acceptable redundancy.

2. **Liveness File** (`state/scheduler_liveness.txt`): Written every scheduler loop pass (~5s). External monitor (or Task Scheduler custom trigger) can check `mtime` for staleness.

3. **faulthandler + WER LocalDumps**: On `c0000005`, produces:
   - `logs/crash_traceback_YYYYMMDD.log` (text, all thread stacks)
   - `%LOCALAPPDATA%\CrashDumps\python.exe.<pid>.dmp` (full memory dump)
   - Event Viewer → Application → Event ID 1000 (records `FaultingModule=ntdll.dll`, `ExceptionCode=c0000005`)

## Migration Checklist

- [ ] Create Task Scheduler task (see above)
- [ ] Verify `--test --no-email` works under SYSTEM account
- [ ] Confirm `logs/` and `reports/` directories are writable by SYSTEM (grant Modify on `C:\Users\sunil\OneDrive\trade-analysis\latest\logs` and `reports`)
- [ ] Disable any manual startup shortcuts / Startup folder entries
- [ ] Test reboot → auto-start → dashboard at `http://localhost:8080/health`
- [ ] Simulate crash: `SUTRANA_CRASH_TEST=1` env var → verify Task Scheduler restarts + dumps captured

## Notes

- **OneDrive Sync**: The `logs/` and `reports/` directories are on OneDrive. SYSTEM account may not have OneDrive mapped. Consider moving data directories to a local path (e.g., `C:\SuTrAna\data\`) via `AppPaths` config (ADR-002 Phase 1) or grant SYSTEM access to the OneDrive folder.
- **Environment Variables**: `.env` file is read from the working directory. Ensure `C:\Users\sunil\OneDrive\trade-analysis\latest\.env` is accessible by SYSTEM, or move secrets to Windows Credential Manager / Task Scheduler environment variables.
- **Python Path**: Use full path to `python.exe` if not in SYSTEM PATH (e.g., `C:\Users\sunil\AppData\Local\Programs\Python\Python312\python.exe`).

## ADR-002 Alignment
This Task Scheduler hosting is the **first step** of ADR-002 Phase 2 (splitting `mobile_desktop_runner.py` into `sutrana/runner/`). The runner module's `scheduler.py` will expose a clean `run_interval()` function callable from:
- Desktop: Task Scheduler → `python -m sutrana.runner.scheduler`
- Android: WorkManager → `Chaquotopy` → `sutrana.runner.interval.run_interval()`

The current monolithic `mobile_desktop_runner.py` remains as a **root compatibility shim** (re-exports `sutrana.runner.*`) so this Task Scheduler setup works **today** without waiting for the full modularization.
