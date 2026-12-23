# py-spy Playbook: Live Stack Capture for Wedged SuTrAna Process

## When to Use
The SuTrAna runner is **wedged** (heartbeat stopped, no interval progress, but process still alive in Task Manager). Do **NOT** kill it yet — capture stacks first.

## Prerequisites
```bash
# Install py-spy (once, in the project venv or globally)
pip install py-spy
# On Windows, py-spy requires admin for some features; run terminal as Administrator
```

## Capture Commands

### 1. Quick Top-Down View (All Threads, 10s sampling)
```bash
# Find the PID (from dashboard /health, or Task Manager, or runner.lock)
PID=<pid_from_runner.lock>

# Capture 10 seconds of profiling, output as flamegraph SVG
py-spy record --pid $PID --duration 10 --output wedge_flamegraph.svg --format flamegraph

# Or: raw text stacks (easier to grep)
py-spy dump --pid $PID --output wedge_stacks.txt
```

### 2. Native Stack Trace (Includes C/Extension Frames)
```bash
# Use --native for C-level frames (ntdll, python311.dll, etc.)
py-spy dump --pid $PID --native --output wedge_native_stacks.txt
```

### 3. Continuous Monitoring (If Wedging Is Intermittent)
```bash
# Top-like live view; press 'q' to quit
py-spy top --pid $PID
```

## Expected Findings for Known Wedges

### Thread/Handle Exhaustion (Leaked `node.exe` Pipe Readers)
Look for multiple threads stuck in:
```
Thread 0xXXXX:
  File "...\kite_mcp_server.py", line ~1221, in _worker
    line1 = proc.stdout.readline()
  File "...\threading.py", line ~1000, in join
    self._wait_for_tstate_lock()
  File "...\threading.py", line ~1400, in start
    _start_new_thread(...)
```
- **Signature**: Many `Thread-xxx` threads all blocked in `readline()` / `join()` / `Thread.start()`
- **Root**: `_kill_proc_box` killed `cmd.exe` but `node.exe` grandchild survived holding pipe

### QuickEdit Console Freeze
Look for:
```
Thread 0xXXXX (MainThread):
  File "...\logging\__init__.py", line ~1080, in emit
    stream.write(msg + terminator)
  File "...\io.py", line ~2000, in write
    return self._write_buf(...)
```
- **Signature**: Main thread blocked in `StreamHandler.emit` / `FileHandler.emit` → `stdout.write`
- **Root**: User selected text in console window (QuickEdit mode blocks writes)

### Health Watchdog json.load Block
Look for:
```
Thread 0xXXXX (health-watchdog):
  File "...\health_watchdog.py", line ~70, in _get_interval_age_seconds
    data = json.load(f)
```
- **Signature**: Watchdog thread blocked parsing 27MB `current_interval.json`
- **Fix**: Use `os.path.getmtime` instead (already implemented)

## Post-Capture Steps

1. **Save the output** (`wedge_*.txt/.svg`) to `logs/wedge_captures/` with timestamp
2. **Kill the process** (Task Manager → End Task, or `taskkill /PID <pid> /F`)
3. **Check Event Viewer** for Event ID 1000 (APPCRASH) vs none (clean kill)
4. **Compare** with `logs/crash_traceback_YYYYMMDD.log` (faulthandler) and `CrashDumps\*.dmp` (WER)

## Automation: One-Liner for Emergency
```powershell
# Run from another terminal AS ADMIN
$pid = (Get-Content runner.lock).Trim(); py-spy dump --pid $pid --native --output "logs\wedge_captures\wedge_$(Get-Date -Format 'yyyyMMdd_HHmmss').txt"
```

## Notes
- **Do not** run py-spy on the same terminal that's wedged (QuickEdit may block its output too).
- Run from a **separate Administrator terminal**.
- py-spy uses `ptrace`/`ProcessVmRead` — works even when Python GIL is held.
- If `py-spy` fails with "Access denied", ensure terminal is **Run as Administrator**.
