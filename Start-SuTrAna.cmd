@echo off
rem SuTrAna launcher (double-click fallback if .ps1 execution is blocked).
rem Delegates to Start-SuTrAna.ps1 with unlimited execution policy for this process only.
cd /d "C:\Users\sunil\OneDrive\trade-analysis\latest"
powershell -NoProfile -ExecutionPolicy Bypass -File "C:\Users\sunil\OneDrive\trade-analysis\latest\Start-SuTrAna.ps1" %*
pause
