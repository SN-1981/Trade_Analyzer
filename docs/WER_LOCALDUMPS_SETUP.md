# WER LocalDumps Configuration for python.exe

## Purpose
Enable full memory dump (`.dmp`) generation on unhandled exceptions (access violations, c0000005, etc.) for `python.exe`. This captures the complete process state including all thread stacks, heap, and module list — essential for post-mortem analysis of silent kills.

## Registry Configuration (Run as Administrator)

```reg
Windows Registry Editor Version 5.00

[HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Windows\Windows Error Reporting\LocalDumps\python.exe]
"DumpFolder"=hex(2):25,00,4c,00,4f,00,43,00,41,00,4c,00,41,00,50,00,50,00,44,00,41,00,54,00,41,00,25,00,5c,00,43,00,72,00,61,00,73,00,68,00,44,00,75,00,6d,00,70,00,73,00,00,00
"DumpType"=dword:00000002
"DumpCount"=dword:0000000a
"CustomDumpFlags"=dword:00000000
```

### Decoded Values
- **DumpFolder**: `%LOCALAPPDATA%\CrashDumps` (expands to `C:\Users\<user>\AppData\Local\CrashDumps`)
- **DumpType**: `2` = Full dump (includes all memory, handles, threads)
- **DumpCount**: `10` = Keep up to 10 most recent dumps (auto-rotate)
- **CustomDumpFlags**: `0` = Default (no special flags)

## PowerShell One-Liner (Run as Admin)

```powershell
$path = "HKLM:\SOFTWARE\Microsoft\Windows\Windows Error Reporting\LocalDumps\python.exe"
if (-not (Test-Path $path)) { New-Item -Path $path -Force | Out-Null }
Set-ItemProperty -Path $path -Name "DumpFolder" -Value "$env:LOCALAPPDATA\CrashDumps" -Type ExpandString
Set-ItemProperty -Path $path -Name "DumpType" -Value 2 -Type DWord
Set-ItemProperty -Path $path -Name "DumpCount" -Value 10 -Type DWord
Set-ItemProperty -Path $path -Name "CustomDumpFlags" -Value 0 -Type DWord
# Create the folder
New-Item -ItemType Directory -Force -Path "$env:LOCALAPPDATA\CrashDumps" | Out-Null
```

## Verification

After a crash, check:
```powershell
Get-ChildItem "$env:LOCALAPPDATA\CrashDumps\python.exe*.dmp" | Sort-Object LastWriteTime -Descending | Select-Object -First 5
```

Open with WinDbg:
```cmd
windbg -z "C:\Users\sunil\AppData\Local\CrashDumps\python.exe.34124.dmp"
```

Then run:
```
!analyze -v
~* kv
```

## Notes
- Requires **Administrator** privileges to write to `HKLM`.
- The `DumpFolder` uses `REG_EXPAND_SZ` (hex(2) encoding) so `%LOCALAPPDATA%` expands per-user.
- Full dumps (`DumpType=2`) can be large (100MB–1GB+). Ensure disk space in `%LOCALAPPDATA%\CrashDumps`.
- This config is **per-machine**, not per-process — affects all `python.exe` invocations. If multiple Python apps run, consider a unique process name (e.g., rename `python.exe` to `sutrana.exe` via PyInstaller or a launcher shim).

## Integration with faulthandler
The `faulthandler.enable()` in `mobile_desktop_runner.py` writes a **text traceback** (`logs/crash_traceback_YYYYMMDD.log`) immediately on fault. The WER LocalDumps produces a **binary `.dmp`** for deep analysis. Both are complementary — the text log gives quick thread+call-site; the dump gives full heap/handles for root-cause (e.g., handle leak, ntdll AV).
