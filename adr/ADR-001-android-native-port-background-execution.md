# ADR-001: Android Native Port & Background Execution Strategy for SuTrAna
**Status:** Proposed  
**Date:** 2026-11-26  
**Author:** ARCHITECT Agent  

## 1. Context & Drivers
SuTrAna is a Python-first deterministic trading system. Core modules: forecast_engine.py (overnight-gap forecast, Bayesian bias, EWMA sigma, quantile bands, walk-forward OLS, Gann Square of 9), cycle_regime_analyzer.py (Hurst/FLD), trading_automation_engine.py (orchestrator, dispatch_native_alert), report_html_renderer.py (markdown→HTML), interval_feedback_loop.py, mobile_desktop_runner.py (interval scheduler + HTTP server port 8080), kite_mcp_server.py, webapp_dashboard.html (polls /current_interval.json every 60s), adaptive_thresholds_engine.py. Constraints: deterministic forecasting (no black-box ML), Kite API connectivity, overnight 08:45 PM → 09:02/09:15 AM pipeline, push alerts <200 bytes, battery/processing budget, background execution at exact IST milestones.

## 2. Decision Drivers & Constraints
Exact timing via AlarmManager.setExactAndAllowWhileIdle or WorkManager.setExpedited; Doze/Standby survival via FOREGROUND_SERVICE_SPECIAL_USE + PARTIAL_WAKE_LOCK + REQUEST_IGNORE_BATTERY_OPTIMIZATIONS; POST_NOTIFICATIONS (Android 13+) + HIGH importance channel; INTERNET + ACCESS_NETWORK_STATE; MANAGE_EXTERNAL_STORAGE or scoped storage; RECEIVE_BOOT_COMPLETED; Python runtime must support numpy, pandas, scipy, scikit-learn, ephem, sqlite3 WAL; memory <150 MB RSS during intervals, <50 MB idle.

## 3. Considered Options
A) Chaquopy embedded Python + WorkManager: single APK, full lifecycle control, Chaquopy license cost, APK ~80–120 MB. B) Kivy/python-for-android: pure Python UI, brittle background via pyjnius, ~60 MB bootstrap. C) Termux + shell: zero Python changes, not Play Store distributable, termux-wake-lock high battery. D) Full Kotlin rewrite: optimal battery, 6–12 months, high porting risk.

## 4. Proposed Decision
Recommendation: Option A — Chaquopy Embedded Python + WorkManager + ForegroundService. Preserves Python math integrity, single APK/AAB, first-class WorkManager/AlarmManager/ForegroundService/NotificationManager access, controlled battery profile (foreground service only during active intervals ~2–3 min per 15 min + overnight forecast), push maps cleanly via Chaquopy bridge, HTTP server in foreground service serving webapp_dashboard.html.

## 5. Consequences & Mitigations
Battery ~8–12%/day → expedited jobs only at milestones, wake lock released immediately, BatteryManager dynamic interval scaling. Processing cold start 2–3s → Python instance alive in Application singleton. 10+ dangerous permissions → runtime request flow in MainActivity.onResume. POST_NOTIFICATIONS opt-in → NotificationChannel IMPORTANCE_HIGH. Doze restrictions → WorkManager.setExpedited API 31+, AlarmManager pre-31. APK ~100 MB → abiFilters arm64-v8a only. Kite token expiry → EncryptedSharedPreferences + background refresh WorkManager at 07:30 AM.

## 6. Implementation Plan
P0 Spike (1 week): build.gradle + Chaquopy + pip install numpy/pandas/scipy/sklearn/ephem, Application singleton init, JUnit test import forecast_engine. P1 Core Port (2 weeks): CoroutineWorker interval loop, WorkManager PeriodicWorkRequest 15 min flex + OneTimeWorkRequest expedited exact milestones, ForegroundService FOREGROUND_SERVICE_SPECIAL_USE dataSync, NotificationManager bridge from dispatch_native_alert. P2 HTTP Dashboard (1 week): ThreadingHTTPServer port 8080 in foreground service, serve webapp_dashboard.html + current_interval.json. P3 Permissions & Boot (1 week): runtime permission flow, REQUEST_IGNORE_BATTERY_OPTIMIZATIONS + SCHEDULE_EXACT_ALARM UI, BOOT_COMPLETED BroadcastReceiver warm-up, MANAGE_EXTERNAL_STORAGE. P4 Battery & Observability (1 week): BatteryManager listener dynamic scaling, WorkManager diagnostics logging, battery_pct/doze_mode in current_interval.json. P5 Hardening (1 week): ProGuard/R8, abiFilters arm64-v8a, internal test track release, docs/ANDROID_DEPLOYMENT_GUIDE.md.

## 7. Risks & Open Questions
Chaquopy license cost (Medium/Blocking): confirm budget, p4a fallback. ephem/sklearn wheel build fails on NDK (Medium/High): pre-build via cibuildwheel manylinux_aarch64. WorkManager expedited quota 10 min/day insufficient for 15-min intervals (High/High): hybrid AlarmManager.setExactAndAllowWhileIdle for milestones. Kite session expiry breaks overnight forecast (High/High): headless token refresh via kite_mcp_server.py. Android 14+ SCHEDULE_EXACT_ALARM revocation (Medium/Medium): in-app nudge + Settings deep link. WebView vs Chrome CORS/CSP (Low/Low): CSP default-src self. Numerical divergence Chaquopy vs desktop Python (Low/Critical): run test vectors byte-for-byte compare.

## 8. References
trading_automation_engine.py:1671 dispatch_native_alert; mobile_desktop_runner.py:73 PORT=8080 HTTP server; webapp_dashboard.html:590 60s poll; docs/ARCHITECTURE_HLD.md system topology; Chaquopy https://chaquo.com/chaquopy/doc/current/; Android WorkManager Expedited https://developer.android.com/topic/libraries/architecture/workmanager/advanced/expedited; FOREGROUND_SERVICE_SPECIAL_USE https://developer.android.com/reference/android/Manifest.permission#FOREGROUND_SERVICE_SPECIAL_USE
