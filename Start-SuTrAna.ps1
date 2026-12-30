<#
.SYNOPSIS
    SuTrAna desktop launcher (PowerShell).

.DESCRIPTION
    Double-click (or run from Desktop) to start SuTrAna from this working
    directory tree without changing its layout. All state (reports/, logs/,
    state/, portfolio.db) stays exactly where it already is.

.PARAMETER Mode
    run   : live scheduler (default)
    test  : one-shot diagnostic interval for the current IST time
    clean : prune log archives older than -Days

.PARAMETER Days
    Retention for -Mode clean (default 7).

.EXAMPLE
    .\Start-SuTrAna.ps1
    .\Start-SuTrAna.ps1 -Mode test
    .\Start-SuTrAna.ps1 -Mode clean -Days 14
#>
[CmdletBinding()]
param(
    [ValidateSet("run", "test", "clean")]
    [string]$Mode = "run",
    [int]$Days = 7
)

$ErrorActionPreference = "Stop"

# Working directory: prefer the repo copy's own location; when this script
# runs from Desktop, fall back to the canonical workspace path.
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
if (Test-Path (Join-Path $ScriptDir "mobile_desktop_runner.py")) {
    $WorkDir = $ScriptDir
} else {
    $WorkDir = "C:\Users\sunil\OneDrive\trade-analysis\latest"
}
if (-not (Test-Path (Join-Path $WorkDir "mobile_desktop_runner.py"))) {
    Write-Host "ERROR: mobile_desktop_runner.py not found under '$WorkDir'" -ForegroundColor Red
    exit 1
}

Set-Location $WorkDir
Write-Host "SuTrAna workspace : $WorkDir" -ForegroundColor Cyan
Write-Host "Dashboard (loopback): http://127.0.0.1:8080/webapp_dashboard.html" -ForegroundColor DarkGray
Write-Host "Metrics              : http://127.0.0.1:8080/metrics" -ForegroundColor DarkGray

$python = Get-Command python -ErrorAction SilentlyContinue
if (-not $python) {
    Write-Host "ERROR: python not found on PATH. Install Python 3.10+ and retry." -ForegroundColor Red
    exit 1
}

# Ensure runtime deps for the ops layer are present (psutil is used by
# resource_monitor / prometheus_metrics; installation is idempotent).
python -c "import psutil" 2>$null
if ($LASTEXITCODE -ne 0) {
    Write-Host "Installing missing dependency: psutil" -ForegroundColor Yellow
    python -m pip install psutil
    if ($LASTEXITCODE -ne 0) { Write-Host "ERROR: pip install psutil failed." -ForegroundColor Red; exit 1 }
}

switch ($Mode) {
    "test"  { python mobile_desktop_runner.py --test }
    "clean" { python mobile_desktop_runner.py --clean-logs $Days }
    default {
        # Restart after a crash (non-zero exit). A deliberate stop exits 0 and is not restarted.
        $crashes = @()
        while ($true) {
            python mobile_desktop_runner.py
            if ($LASTEXITCODE -eq 0) { break }
            $now = Get-Date
            $crashes = @($crashes | Where-Object { $_ -gt $now.AddHours(-1) }) + $now
            if ($crashes.Count -gt 5) {
                Write-Host "ERROR: more than 5 crashes in an hour; not restarting." -ForegroundColor Red
                break
            }
            Write-Host "Runner exited with code $LASTEXITCODE. Restarting in 15 seconds..." -ForegroundColor Yellow
            Start-Sleep -Seconds 15
        }
    }
}
exit $LASTEXITCODE
