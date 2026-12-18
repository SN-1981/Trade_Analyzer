# SuTrAna — Requirements

## Functional Requirements

| ID | Requirement | Status |
|----|-------------|--------|
| FR-01 | Live index quotes (Nifty, Bank Nifty) with staleness honesty | ✅ |
| FR-02 | Mark-to-market all positions each interval | ✅ |
| FR-03 | Options Greeks (Δ, Γ, Θ, ν) with gamma risk surveillance | ✅ |
| FR-04 | Overnight gap forecast (08:45 PM → 09:02/09:15 AM) | ✅ |
| FR-05 | Directional Hit, Amplitude Accuracy %, Composite Success Score | ✅ |
| FR-06 | Bayesian bias update + quantile prediction bands | ✅ |
| FR-07 | Walk-forward OLS coefficient estimation | ✅ |
| FR-08 | Technical indicators (RSI, BB, HA, VWAP) | ✅ |
| FR-09 | Strike-wise ΔOI matrix (ATM ± 5) | ✅ |
| FR-09 | Live Kite Option Chain OI matrix (`ATM ± 8`), live PCR & OI Max Pain | ✅ |
| FR-10 | Futures 4-Quadrant Buildup classifier | ✅ |
| FR-11 | Top-5 Heavyweights derivatives confluence | ✅ |
| FR-12 | Composite Directional Regime synthesis | ✅ |
| FR-13 | Anti-churn single-wing strangle defense (`|Δ| ≥ 0.35`, `≥50%` OTM buffer, 45m cooldown, 1 roll/day/leg, `≥2.0×` hard stop, Bank Nifty OTM drift guard) | ✅ |
| FR-14 | Profitable put-wing roll-up (≥70% decay) | ✅ |
| FR-15 | Cumulative Realized F&O P&L ledger with net-of-loss `31.20%` F&O tax, `20.80%` STCG, & `12.50%` LTCG tax focus | ✅ |
| FR-16 | 6-section institutional markdown (2-table Section 2 Options Engine) + HTML report with collapsible `<details>` & glossary | ✅ |
| FR-17 | <200 byte push alert | ✅ |
| FR-18 | Safe dashboard (127.0.0.1:8080, no secrets served) | ✅ |
| FR-19 | LLM commentary waterfall (OpenRouter/Gemini) | ✅ |
| FR-20 | 48 unit tests (48/48 passing) + live `--test` dry-run verification | ✅ |
| FR-21 | Pre-open options MTM session guard (`< 09:15 AM` preserves prior close) | ✅ |
| FR-22 | Expiry-day `15:00 PM` callout & `≥ 15:15 PM` `EXPIRED_SETTLED` auto-settlement | ✅ |
| FR-23 | Flexible Swing Equities capacity (`4–6w` primary / `8–12w` max horizon) | ✅ |
| FR-24 | Cycle/Macro/OLS overlays (ENH-05..ENH-09: Hurst/FLD, Gann, GIFT/Bhavcopy, OLS) | ✅ |
| FR-25 | Forward Multi-Horizon Strike Forecast (`5–21 DTE`), `M2/M3` OI Walls & Containment Learning Loop | ✅ |
| FR-26 | Stock-Specific F&O Futures Derivatives (basis, CoC %, OI buildup per F&O stock) | ✅ |
| FR-27 | Swing `NEW_ENTRY` tagging, `RUNNER_HOLD` vs `TARGET_ACHIEVED_EXIT` auto-removal, & Stage-2 `STOP_BREACH_EXIT` ledger | ✅ |
| FR-28 | Daily VIX-calibrated `adaptive_thresholds` at market open (if missing) & EOD | ✅ |
| FR-29 | NSE `holidays_YYYY.json` calendar guard (`CLOSED_STANDBY` on weekends/holidays) | ✅ |
| FR-30 | IV-scaled expected-move strangle strikes (`Spot * IV * sqrt(DTE/365) * 1.15`) | ✅ |
| FR-31 | ATR(14) Chandelier trailing floor & EMA-slope velocity + pre-breach swing trim (`TODO-P10`/`P12`) | ✅ |
| FR-32 | Bank Nifty Option-Chain OI (`PCR`, `Max Pain`) in Section 5 & dynamic rollover expiries | ✅ |
| FR-33 | Additive ATR-Renko (`0.5×ATR`) & Ichimoku (`9/26/52`) Kumo swing trend filters (`TODO-P14`/`P15`) | ✅ |
| FR-34 | GARCH(1,1) conditional volatility & Ridge/Huber Robust OLS (`TODO-P16`) | ✅ |
| FR-35 | Strict No-BSM-Entry-On-Quote-Failure guard (`[QUOTE_FAILURE_SKIP]`) + honest banner accuracy/exits (`TODO-P17`) | ✅ |
| FR-36 | Most Active Calls, Puts & Stock Futures ranking across tracked F&O universe (`TODO-P18`) | ✅ |
| FR-37 | LLM commentary truncation/thinking-budget guard & top collapsible `<details>` placement (`TODO-P19`) | ✅ |
| FR-38 | Autonomous self-healing closed-loop feedback (`2`-slice escalation, dynamic OTM `width_scale`, `[SELF_AUDIT_WARN]`) (`TODO-P25`) | ✅ |
| FR-39 | Options strike entry/exit timestamp (`entered_at`, `closed_at`), `expiry_date`, & dual decay (`15m Decay %` + `Trade Decay %`) in Table 2.1 & 2.2 (`TODO-P26`) | ✅ |
| FR-40 | 2-Tier Hard Stop with Oversold/OI-Wall Reversal Guard (`REVERSAL_SUPPORT_HOLD` vs unconditional `2.00x`/ITM Tier-2) (`TODO-P27`) | ✅ |
| FR-41 | Term-Structure Expiry Rollover overlay with `Desk Activity (Entry/Exit)` strike labels, `15m/Day` & `Since-Trade` decay %, and `InterIntervalFeedbackLoop` risk/exit callouts (`TODO-P28`) | ✅ |
| FR-42 | Forward Multi-Horizon Strike Forecast `Forecast / Entry Date`, `Breakeven Band`, and expiry-matched `Desk & Feedback Callout` overlay (`TODO-P29`) | ✅ |
| FR-43 | EMA bias clamp (`±25 pts`), `09:20+` open calibration deferral, realized-trade dedup, & `|Δ|<=0.25` strangle strike targeting (`TODO-P30`) | ✅ |
| FR-44 | `entered_at`-based `has_fresh_today_legs`, symmetric `>=50%` CE/PE profit harvest, & underlying-scoped OI wall guard (`TODO-P31`) | ✅ |
| FR-45 | **P3: Compact HTML email body < 102 KB** — CSS class-based rendering (`tbl`, `tbl-th`, `tbl-td`, `pill`, `num`, `num.pos/neg`, `bg-alt`, `bold-row`) + `fit_email_body()` size budget guard; email body **~16.6 KB** vs 50+ KB pre-P3 | ✅ (Dec 2026) |
| FR-46 | **P4: Enhanced FLD return signature** — `compute_fld()` returns `(cycle_phase, zigzag_pivot, half_cycle_anchor, trend_strength)`; `cycle_phase ∈ {EXPANSION, CONTRACTION, TRANSITION, INVALID}`; ZigZag(5%) pivot detection; Gann Square of 9 fade suppression gated by FLD + VWAP | ✅ (Dec 2026) |

## Non-Functional Requirements
- Deterministic / no-black-box ML
- Sub-50ms SQLite query latency
- Zero hardcoded fallback prices (Phase S/T)
- Dark/light email-safe HTML
- **P3: Email body size budget ≤ 102 KB (Gmail clipping threshold)**
- **P4: Cycle regime enrichment (phase, pivot, anchor, trend strength) for FLD**
'
