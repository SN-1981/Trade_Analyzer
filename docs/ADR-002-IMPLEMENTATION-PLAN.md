# ADR-002 Implementation Plan: Modularizing SuTrAna (Aligned with ADR-001)

**Date:** 2026-11-26  
**Related ADRs:** [ADR-001 (Android Native Port)](../adr/ADR-001-android-native-port-background-execution.md), [ADR-002 (Modularize Source Files)](../adr/ADR-002-modularize-source-files.md)  
**Strategy:** **Option D — Strangler-Fig `sutrana/` Package + Root Compatibility Shims** (refined alternative to ADR-002 Option A)

---

## 1. Why Refine ADR-002 Before Coding

Auditing the actual repository against ADR-001 and ADR-002 surfaced four critical mismatches:

1. **Real Monoliths vs. Assumed Targets:**
   The largest files are `mobile_desktop_runner.py` (**1,754 lines**), `portfolio_manager.py` (**1,572 lines**, omitted in ADR-002), `trading_automation_engine.py` (**1,505 lines**), and `kite_mcp_server.py` (**1,205 lines**). Splitting `forecast_engine.py` (626 lines) into `gann/strategy.py` while leaving 1,500+ line files untouched does not reduce maintenance risk.
2. **Android / Chaquopy Blockers from ADR-001:**
   - **Subprocess Dependency:** `kite_mcp_server.py` currently relies on `subprocess.Popen("npx.cmd -y mcp-remote ...")`, which cannot run inside an Android Chaquopy APK. A transport abstraction (`DirectHTTP/KiteConnect` vs. `DesktopMCPRPC`) is required.
   - **Import-Time Side Effects:** Modules such as `portfolio_manager.py` (`portfolio = PortfolioManager()`) and `kite_mcp_server.py` (`connector = MultiMCPConnector()`) execute DB connections/migrations on import. On Android, `Application` pre-warms CPython before storage permissions or paths are injected.
   - **Hardcoded Paths:** `portfolio.db`, `mcp_live_feed.json`, `logs/`, and `reports/` resolve relative to `__file__`, whereas Android requires configurable `Context.getFilesDir()` / scoped storage paths.
3. **Memory & Cold-Start Bottleneck:**
   ADR-001 budgets **`< 150 MB` RSS active / `< 50 MB` idle**. That budget is dominated by eager imports (`numpy`, `pandas`, `scipy`) and subprocesses, not local dicts like `fcst` or `cycle_info`.
4. **Windows Symlink Fragility:**
   ADR-002's suggestion to create `src/` symlinks breaks on Windows/OneDrive without Admin/Developer Mode. Thin Python re-export facades at the repo root achieve zero-breakage backward compatibility cleanly on both Windows and Android.

---

## 2. Target Package Architecture (`sutrana/`)

```text
latest/
├── sutrana/                         # Importable package for Desktop CLI & Android Chaquopy
│   ├── __init__.py
│   ├── config.py                    # AppPaths (db_path, feed_path, reports_dir, logs_dir) + env config
│   ├── mcp/                         # Split from kite_mcp_server.py (1,205 lines)
│   │   ├── __init__.py
│   │   ├── proxy.py                 # ReadOnlyKiteConnectProxy (unconditional read-only guard)
│   │   ├── kite_transport.py        # Pluggable transport: Desktop npx RPC vs. Android/Direct REST (index + forward chains + stock F&O futures)
│   │   ├── nse_clients.py           # CM-Market & Bhavcopy MCP / HTTP clients
│   │   └── connector.py             # MultiMCPConnector & get_spot_indices_impl
│   ├── storage/                     # Split from portfolio_manager.py (1,572 lines)
│   │   ├── __init__.py
│   │   ├── schema.py                # SQLite WAL setup, zero-loss migrations, seed helpers
│   │   ├── positions.py             # Options legs, expiry settlement (EXPIRED_SETTLED), Swings (flexible capacity) & Heavyweights CRUD
│   │   └── forecast_ledger.py       # Overnight forecast_ledger + forward_strike_forecasts containment learning loop
│   ├── forecast/                    # Pure-math core (zero I/O, zero subprocesses, Chaquopy-safe)
│   │   ├── __init__.py              # ForecastEngine (gap + forward multi-horizon strikes + M2/M3 walls), GannSquare9, CycleRegimeAnalyzer
│   │   └── ...                      # Reuses forecast_engine.py & cycle_regime_analyzer.py cleanly
│   ├── reporting/                   # Split from trading_automation_engine.py (1,505) + report_html_renderer.py (617)
│   │   ├── __init__.py
│   │   ├── tables.py                # Options (15:00 PM expiry callout, created_at NEW_ENTRY), Swings (4-6w/8-12w), Heavyweights, Macro builders
│   │   ├── assembler.py             # CanonicalReportAssembler & push alert (<200 bytes)
│   │   └── html.py                  # Markdown -> HTML renderer, intelligence banner, Gmail size guards
│   └── runner/                      # Split from mobile_desktop_runner.py (1,754 lines)
│       ├── __init__.py
│       ├── bridge.py                # refresh_mcp_bridge(), live option chain OI, proactive 90m refresh & macro ingestion
│       ├── alerts.py                # Pluggable Notifier: Desktop Toast/SMTP vs. Android NotificationManager
│       ├── interval.py              # run_interval() single-tick pipeline (pre-open guard <09:15, expiry settlement >=15:15)
│       ├── dashboard_server.py      # ThreadingHTTPServer (port 8080) serving webapp_dashboard.html
│       └── scheduler.py             # MASTER_TIMETABLE, calendar guard, desktop loop
│
└── [Root Compatibility Shims]       # Existing filenames stay intact, re-exporting sutrana.*
    ├── mobile_desktop_runner.py     # CLI entry point -> sutrana.runner.*
    ├── trading_automation_engine.py # Re-exports CanonicalReportAssembler
    ├── portfolio_manager.py         # Re-exports PortfolioManager & lazy default instance
    ├── kite_mcp_server.py           # Re-exports connector, fetch_*, query_*
    └── forecast_engine.py           # Kept cohesive (or thin facade)
```

---

## 3. Phased Rollout & Verification Gates

### Phase 0: Baseline & Guardrails *(Before Moving Any Code)*
- Measure desktop cold-start import graph (`python -X importtime -c "import mobile_desktop_runner"`) and baseline RSS (`tracemalloc` / `psutil`).
- Capture reference outputs (`.md`, `.html`, `current_interval.json`) from a `--test --no-email` run for byte-for-byte comparison.
- **Gate:** `python -m unittest tests/test_sutrana.py` → **38/38 OK**.

### Phase 1: Config, Paths & Pluggable Notifier (`sutrana/config.py`, `sutrana/runner/alerts.py`)
- Centralize all file paths (`portfolio.db`, `mcp_live_feed.json`, `logs/`, `reports/`) into `AppPaths` so ADR-001 can pass Android's `Context.getFilesDir()` without patching module globals.
- Extract `dispatch_native_alert()` and SMTP email dispatch behind a `Notifier` protocol so Android WorkManager can register a Kotlin/Chaquopy callback.
- **Gate:** Desktop `--test --no-email` output matches Phase 0; 38/38 tests pass.

### Phase 2: Split `mobile_desktop_runner.py` (1,754 lines → 5 focused modules)
- Extract `bridge.py`, `interval.py`, `dashboard_server.py`, and `scheduler.py` into `sutrana/runner/`.
- Keep `mobile_desktop_runner.py` at root as a thin CLI entrypoint + re-export shim so Windows Task Scheduler and existing commands require **zero changes**.
- Preserve Phase D pre-open options session guard (`< 09:15 AM`), Phase D2 expiry-day callout (`15:00 PM`) & auto-settlement (`>= 15:15 PM`), and proactive 90-min stale-data MCP refresh.
- **Critical for ADR-001:** `run_interval(interval_num, timestamp_str)` becomes a clean, stateless-friendly function callable directly from Android `CoroutineWorker` without importing the desktop `while True` scheduler loop or `smtplib`.
- **Gate:** 38/38 tests pass; scheduler startup, `--test`, and `PORT=8080` dashboard verified.

### Phase 3: Split `kite_mcp_server.py` (1,205 lines) & Remove Import Side Effects
- Separate `ReadOnlyKiteConnectProxy` (`proxy.py`), NSE HTTP/MCP clients (`nse_clients.py`), and Kite transport (`kite_transport.py`).
- Add a transport abstraction so Desktop uses `npx mcp-remote` JSON-RPC while Android uses direct `KiteConnect` / HTTPS REST (`EncryptedSharedPreferences` token from ADR-001).
- Convert module-level `connector = MultiMCPConnector()` to lazy initialization on first use.
- **Gate:** Live `fetch_nifty_option_chain_with_oi`, `fetch_stock_futures_derivatives`, and `test_30`, `test_31`, `test_34`, `test_37` pass.

### Phase 4: Split `portfolio_manager.py` (1,572 lines)
- Split into `storage/schema.py`, `storage/positions.py` (including `settle_expiring_options` & flexible swing capacity), and `storage/forecast_ledger.py`.
- Accept `db_path: Path` explicitly (defaulting to `AppPaths.db_path`) and defer connection/migration until initialization so `import sutrana.storage` performs zero disk I/O.
- **Gate:** `test_20` (WAL mode, <50 ms queries), `test_29` (pollution guard), `test_35` (expiry settlement), and `test_36` (forward strike learning loop) pass.

### Phase 5: Split `trading_automation_engine.py` (1,505 lines) & Reporting (`sutrana/reporting/`)
- Separate table builders (`tables.py`), report assembly (`assembler.py`), and HTML rendering (`html.py`).
- Lazy-import `html.py` only when rendering HTML/email so background alert-only runs stay under ADR-001's `< 50 MB` idle / `< 150 MB` active RSS budget.
- **Gate:** Byte-identical `.md` and `.html` reports vs. Phase 0; 38/38 tests pass.

### Phase 6: Lazy Heavy Imports & Android P0 Verification
- Defer heavy optional imports (`numpy`, `pandas`, `kiteconnect`) inside functions where used rather than at module top level.
- Re-run Phase 0 `importtime` & RSS benchmarks and document before/after numbers.
- Verify `sutrana.forecast` and `sutrana.runner.interval` import cleanly with zero desktop-only dependencies (`win10toast`, `npx`, `smtplib`) present.

---

## 4. Non-Negotiable Invariants
1. **Zero dilution of core math:** All forecasting weights, tax rates (F&O `31.20%`, Equity STCG `20.80%`), NSE lot sizes (`NIFTY=75`, `BANKNIFTY=30`), and `ReadOnlyKiteConnectProxy` safety guards remain unchanged.
2. **Root compatibility at every step:** Every existing test and CLI command continues working without mass-rewriting imports all at once.
3. **One phase per PR/commit:** Each phase must leave all unit tests green before starting the next.
