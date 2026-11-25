# SuTrAna — High-Level Design (HLD)

## System Architecture

```mermaid
graph TD
    A[Scheduler mobile_desktop_runner.py] --> B[MCP Bridge refresh_mcp_bridge]
    B --> C[Kite MCP / NSE HTTP #1 / NSE HTTP #2]
    C --> D[Mark-to-Market: update_spot]
    D --> E[Forecast Engine: generate_overnight_gap_forecast]
    E --> F[Options Greeks: Black-Scholes]
    F --> G[Derivatives: OI Matrix + Futures + Heavyweights]
    G --> H[Interval Feedback Loop]
    H --> I[Report Assembler: 6-section markdown]
    I --> J[HTML Renderer: email-safe HTML]
    J --> K[Push Alert (<200 bytes) + Email]
```

## Component Boundaries
- **Data Layer**: MCP bridge → `mcp_live_feed.json` → portfolio.db
- **Forecast Layer**: `ForecastEngine` (deterministic, no ML)
- **Analysis Layer**: `derivatives_engine`, `technical_indicators`, `options_greeks`
- **Presentation Layer**: `trading_automation_engine.CanonicalReportAssembler` + `report_html_renderer`
- **Persistence**: SQLite WAL mode, `portfolio.db`, `current_interval.json`

## Security Model
- Kite read-only proxy (unconditional)
- Safe HTTP handler on 127.0.0.1:8080 (403 on .env, *.py, logs/)
- Stale data labeled `[STALE - prior close]`
- No silent prior-close disguise

## Data Flow (per 15-min interval)
1. `refresh_mcp_bridge()` — live quotes (Kite → NSE #1 → NSE #2)
2. `run_interval()` — mark-to-market, Greeks, derivatives, feedback
3. `CanonicalReportAssembler.assemble_report()` — 6 sections + realized ledger
4. `report_html_renderer.convert_report_markdown_to_html()` — email HTML
5. `dispatch_native_alert()` — <200 byte push
'
