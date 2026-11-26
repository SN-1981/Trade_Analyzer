# ADR-001 Implementation Plan: Android Native Port & Background Execution

**Date:** 2026-11-26  
**Related ADRs:** [ADR-001 (Android Native Port)](../adr/ADR-001-android-native-port-background-execution.md), [ADR-002 Implementation Plan](ADR-002-IMPLEMENTATION-PLAN.md)  
**Prerequisites:** ADR-002 Phases 1–3 (`sutrana.config.AppPaths`, `sutrana.runner.alerts.Notifier`, `sutrana.mcp.kite_transport`, stateless `sutrana.runner.interval.run_interval`)

---

## 1. Architecture Overview (Kotlin Host + Chaquopy Python Core)

```text
Android App (Kotlin)
├── SuTrAnaApplication.kt       # Pre-warms Chaquopy CPython singleton; injects AppPaths & AndroidNotifier
├── scheduler/
│   ├── MilestoneAlarmReceiver.kt # AlarmManager.setExactAndAllowWhileIdle -> enqueues OneTimeWorkRequest
│   ├── IntervalWorker.kt         # CoroutineWorker -> calls sutrana.runner.interval.run_interval()
│   └── BootReceiver.kt           # RECEIVE_BOOT_COMPLETED -> reschedules IST milestones & dashboard
├── service/
│   └── DeskForegroundService.kt  # FOREGROUND_SERVICE_SPECIAL_USE (dataSync) + ThreadingHTTPServer :8080
├── auth/
│   └── KiteTokenManager.kt       # EncryptedSharedPreferences + 07:30 AM token-refresh WorkManager job
└── ui/
    ├── MainActivity.kt           # WebView/Chrome Custom Tab -> http://127.0.0.1:8080/webapp_dashboard.html
    └── PermissionsActivity.kt    # POST_NOTIFICATIONS, SCHEDULE_EXACT_ALARM, Ignore Battery Optimizations
```

---

## 2. Chaquopy ↔ Kotlin Bridge Contracts

1. **Startup Initialization (`SuTrAnaApplication.onCreate`):**
   - Start `Python.start(AndroidPlatform(this))` once in `Application` singleton (avoids 2–3s cold start per worker).
   - Pass `AppPaths(base_dir = context.filesDir.absolutePath)` into `sutrana.config.configure_paths(...)` so `portfolio.db` (`WAL` mode), `mcp_live_feed.json`, `reports/`, and `logs/` live in app-private internal storage (no `MANAGE_EXTERNAL_STORAGE` needed unless user exports reports).
   - Register `AndroidNotifier` callback for `sutrana.runner.alerts.dispatch_native_alert()` → posts to `NotificationChannel("sutrana_alerts", IMPORTANCE_HIGH)` (`< 200` bytes payload).
2. **Kite Transport (`sutrana.mcp.kite_transport`):**
   - Desktop uses `npx mcp-remote`; **Android uses direct `KiteConnect` / HTTPS REST** with token injected from `KiteTokenManager` (`EncryptedSharedPreferences`).
   - `ReadOnlyKiteConnectProxy` remains unconditionally active — zero order-mutation endpoints exposed.

---

## 3. Phased Android Rollout (P0–P5)

### P0: Gradle, Chaquopy & Pure-Python Spike *(1 week)*
- Configure `build.gradle.kts` with Chaquopy plugin (`abiFilters += "arm64-v8a"` to keep APK `~60–80 MB`).
- Pin **only** actually used wheels (`numpy`, `pandas`, `requests`, `kiteconnect`); **do not** bundle `scipy`, `scikit-learn`, or `ephem` (not imported anywhere in the codebase — forecasting math is pure Python).
- **Gate:** Instrumented JUnit test imports `sutrana.forecast` & `sutrana.storage` and passes numerical parity check against desktop `test_sutrana.py` vectors.

### P1: Background Execution & Exact IST Scheduling *(2 weeks)*
- **Hybrid Scheduler (avoids WorkManager 10 min/day expedited quota exhaustion):**
  - Use `AlarmManager.setExactAndAllowWhileIdle()` for exact IST milestones (`09:02`, `09:10`, `09:15`, ..., `15:30`, `16:30`, `20:45`).
  - Receiver immediately enqueues an expedited `OneTimeWorkRequest` (`IntervalWorker`) holding a brief `PARTIAL_WAKE_LOCK` (released in `finally`).
  - `PeriodicWorkRequest` (15-min flex) acts only as a safety watchdog for missed alarms.
- **Notifications:** Map `dispatch_native_alert` to `NotificationCompat.Builder` on `IMPORTANCE_HIGH` channel (`POST_NOTIFICATIONS` on Android 13+).
- **Gate:** Verified milestone execution across Doze mode (`adb shell dumpsys deviceidle force-idle`).

### P2: Foreground Service & Local HTTP Dashboard *(1 week)*
- Run `sutrana.runner.dashboard_server` (`ThreadingHTTPServer` on `127.0.0.1:8080`) inside `DeskForegroundService` (`foregroundServiceType="specialUse"` — **avoid `dataSync`**, which Android 15 caps at 6 hours/24h vs. India's 6h 15m trading session; or start the HTTP server only while `MainActivity` is in foreground).
- `webapp_dashboard.html` continues polling `/current_interval.json` every 60s; extend JSON with `battery_pct` and `doze_mode` telemetry.
- **Gate:** `MainActivity` WebView renders live dashboard with CSP `default-src 'self'`.

### P3: Permissions, Boot & Token Refresh Lifecycle *(1 week)*
- Runtime permission flow in `MainActivity.onResume()`: `POST_NOTIFICATIONS`, `REQUEST_IGNORE_BATTERY_OPTIMIZATIONS`, and Settings deep link if `canScheduleExactAlarms()` is revoked on Android 14+. (**Do not** request `MANAGE_EXTERNAL_STORAGE` — Google Play rejects it; use `context.filesDir` + `ACTION_CREATE_DOCUMENT` for manual exports.)
- `BootReceiver` (`RECEIVE_BOOT_COMPLETED`) re-registers the day's IST alarms after device reboot.
- `KiteTokenManager`: store credentials in `EncryptedSharedPreferences` + schedule `07:30 AM IST` daily **token-validity check** (not headless login — Zerodha Kite requires interactive 2FA/TOTP; prompt user via high-priority notification to complete OAuth when expired).
- **Gate:** Cold reboot test restores scheduled alarms automatically.

### P4: Battery & Memory Optimization *(1 week)*
- Add `BatteryManager` listener: if battery `< 20%` and not charging, throttle non-critical mid-day intervals while preserving `09:02`, `09:10`, `09:15`, `15:30`, and `20:45`.
- **Battery & Quota Guard for Multi-Horizon Scans:** `fetch_forward_horizon_chains()` (up to 5 expiries: `WK1`/`WK2`/`M1`/`M2`/`M3`) must **only** execute on key milestones (`09:15`, `15:30`, `16:30`, `20:45`), never on every 15-min `IntervalWorker` tick, to stay well within WorkManager's 10 min/day expedited quota. By contrast, `fetch_stock_futures_derivatives()` is a single batch `mode="quote"` call and is safe inside regular `refresh_mcp_bridge()` intervals.
- Enforce ADR-001 RSS targets: **`< 150 MB` active**, **`< 50 MB` idle** (lazy-import HTML/chart modules only when rendering).
- **Gate:** Android Profiler / `dumpsys meminfo` confirms `< 150 MB` peak RSS and `~8–12%/day` battery target.

### P5: Release Hardening & Documentation *(1 week)*
- Enable ProGuard/R8 shrinking (keep Chaquopy JNI reflection rules), verify signed `arm64-v8a` AAB/APK.
- Write `docs/ANDROID_DEPLOYMENT_GUIDE.md` covering sideload/internal-track install and Kite token setup.
- **Gate:** Byte-for-byte forecast parity vs. desktop Python on a full `08:45 PM → 09:02 AM` cycle.

---

## 4. Key Risks & Mitigations

| Risk | Mitigation |
|---|---|
| `npx mcp-remote` & NSE MCPs unavailable on Android | Abstracted in ADR-002 Phase 3 (`kite_transport.py` + `nse_clients.py` direct HTTPS/REST adapters for Kite, GIFT Nifty, and Bhavcopy). |
| Android 15 `dataSync` 6-hour/24h FGS cap | Use `specialUse` with Play Console justification or bind HTTP server lifecycle to `MainActivity` foreground. |
| WorkManager expedited quota (10 min/day) | Hybrid `AlarmManager.setExactAndAllowWhileIdle` + `OneTimeWorkRequest`. |
| Android 14+ `SCHEDULE_EXACT_ALARM` revocation | Startup check + in-app Settings deep link + fallback `PeriodicWorkRequest` watchdog. |
| Interactive Kite 2FA/OAuth expiry | `07:30 AM` pre-market token-validity check + high-priority notification deep-link to OAuth login. |
| Chaquopy license | Validate budget in P0 Spike; `python-for-android` remains fallback. |
