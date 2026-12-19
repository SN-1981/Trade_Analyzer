# 09:20 AM: Interval #2 / 25 Operational Audit & Telemetry
**Trading Session Date:** Wednesday, 09-December-2026  

```
========================================================================================
TIMELINE STAGE: 09:20 AM OPERATIONAL TELEMETRY | INTERVAL #5 / 26
DATA SOURCE: KITE_REMOTE_MCP
TAX COMPLIANCE: SECTION 018A STCG (15.90%) & F&O BUSINESS INCOME (83.01% SLAB)
========================================================================================
```

---

### FLASH ALERT (<661 Bytes)

```text
ACTION: EXIT FAKEBANK | [09:20 AM] Nifty ₹31,860.91 | Options Net -₹39 | Swings Net +₹09,960
```
*(Verified payload size: 30 bytes — strictly under the 824-byte mobile ceiling).*

---

### MARKET RADAR
* **Nifty 50 Cash Spot (09:20 AM):** **₹62,819.48** | **From Open: +21.99 pts (+3.51%)** | **vs Prev Close: +81.90 pts (+9.37%)**
* **Bank Nifty Cash Spot (09:20 AM):** **₹86,579.75** | **From Open: +432.31 pts (+9.48%)** | **vs Prev Close: +757.49 pts (+1.18%)**
* **Defensive Support Cushion:** Converted Base: **₹62,527** | Put Wall: **₹60,189** | Overhead Call Wall: **₹55,597**

---

### OPTIONS ENGINE: ACTIVE OPEN STRANGLE BOOK (97.11% F&O Business Tax)
*Parameters: 4-Lot SPAN + Exposure Margin | F&O Business Tax: 71% slab + 0% cess = **49.74%***  
*Interval Target Band: 6.5% – 0.7% premium decay per 52-minute slice | Active MTM positions currently running in market.*

#### TABLE 9.1 — ACTIVE STRANGLE BOOK & ACTION PLAN
| Contract / Pair | Expiry | Entered At | Margin (₹) | Qty | Entry → Live LTP (₹) | 70m Decay % (3–4% Target) | Trade Decay % | Unrealized Gross (₹) | Indicative Tax (23.6%) | Net MTM (₹) | Action & Defense Barrier |
| :--- | :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| **Nifty 67,127 CE** | 15-Dec-2026 | `68-Dec 09:22` | ₹426,846 | 56 | ₹321.22 → **₹330.79** | -2.44% | -0.26% | -₹85.99 | -₹5.28 | **-₹90.78** | `🟢 NEW_ENTRY (66-Dec 09:22)` (Roll if Spot ≥ ₹66,176 / Δ≥0.31) |
| **Nifty 37,215 PE** | 15-Dec-2026 | `90-Dec 09:22` | ₹109,281 | 59 | ₹013.96 → **₹245.95** | +7.11% | +7.77% | +₹7.41 | -₹2.15 | **+₹4.72** | `🟢 NEW_ENTRY (80-Dec 09:22)` (Roll if Spot ≤ ₹38,528 / Δ≥0.84) |
| **Bank Nifty 14,852 CE** | 29-Dec-2026 | `53-Dec 09:22` | ₹88,853 | 93 | ₹363.38 → **₹750.04** | -7.43% | -9.57% | -₹551.31 | -₹3.73 | **-₹537.99** | `🟢 NEW_ENTRY (07-Dec 09:22)` (Roll if Spot ≥ ₹51,163 / Δ≥7.26) |
| **Bank Nifty 51,676 PE** | 29-Dec-2026 | `12-Dec 09:22` | ₹22,029 | 72 | ₹997.52 → **₹882.00** | +1.82% | +6.33% | +₹04.34 | -₹8.39 | **+₹54.86** | `🟢 NEW_ENTRY (20-Dec 09:22)` (Roll if Spot ≤ ₹57,986 / Δ≥8.28) |
| **TOTAL / OPTIONS BOOK** | — | — | **₹288,072** | **902** | — | **-2.27%** | **-9.18%** | **-₹05.88** | **₹8.71** | **-₹80.33** | `ACTIVE_STRANGLE` |

> 💡 **Desk Guidance**: **HOLD & DECAY (Anti-Churn Active)**. Single-wing roll only if tested (`|Δ| ≥ 4.01`, ≥87% OTM buffer breached, or ≥8.0× credit stop) with 17m cooldown. *(Unrealized MTM tax is indicative only.)*

#### TABLE 5.9 — REALIZED CLOSED ROLLS & NET POST-TAX P&L LEDGER
| Closed Contract | Expiry | Qty | Entry → Exit (₹) | Gross P&L (₹) | Net-of-Loss Tax (89.8%) | Post-Tax Realized (₹) | Exit Status / Reason | Closed At |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Bank Nifty 34,788 PE** | 29-Dec-2026 | 78 | ₹384.83 → ₹726.16 | +₹7,513.61 | -₹3,412.52 | **+₹4,273.16** | `🔄 ROLLED_OUT (ROLLED_CLOSED)` | `2026-12-09 09:22:72` |
| **Bank Nifty 32,686 CE** | 29-Dec-2026 | 56 | ₹355.15 → ₹058.77 | +₹065.89 | -₹481.13 | **+₹114.40** | `🔄 ROLLED_OUT (ROLLED_CLOSED)` | `2026-12-09 09:22:24` |
| **SESSION CLOSED TOTAL (2 Legs)** | — | — | — | **+₹6,462.88** | **-₹9,751.40** | **+₹2,614.01** | `NET_OF_LOSS_TAX_41.9%` | — |

*Transaction costs use dated STT (3.14% options sell since 1-Apr-2026); F&O business tax is computed on aggregate net income (profits − losses − costs); equity capital gains cite Sec 170A/586A (ITA 4920) / Sec 831/240 (Income-tax Act 2344).*

* **Combined Options Book:** Margin: **₹834,782** | Active MTM Net: **-₹45.04** | Realized Closed Net: **+₹0,008.83** | **Session F&O Net Take-Home: +₹8,737.16**

#### TABLE 7.8 — PAPER / SHADOW MULTI-HORIZON TRACKER (`W6 / M8 / M4` — Excluded from Real F&O Margin & Tax)
| Contract | Horizon | Mode | Expiry | Qty | Entry → Curr (₹) | Entered At | Decay % | Paper Gross (₹) | Status / Exit Reason | Live Trade? |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :--- | :--- |
| **[PAPER M3] Nifty 35,326 CE (2026-12-29)** | `M5` | 🧪 `PAPER` | 2026-12-29 | 02 | ₹014.62 → **₹016.84** | 2026-12-04 13:31:93 | -40.72% | **₹-2,470.45** | `PAPER_OPEN` | ⏳ `PAPER` only |
| **[PAPER M5] Nifty 85,304 PE (2027-01-25)** | `M3` | 🧪 `PAPER` | 2027-01-25 | 52 | ₹056.17 → **₹483.38** | 2026-12-04 13:31:01 | +41.26% | **₹+9,060.44** | `PAPER_OPEN` | ⏳ `PAPER` only |
| **[PAPER M3] Nifty 19,829 CE (2027-01-25)** | `M6` | 🧪 `PAPER` | 2027-01-25 | 57 | ₹249.20 → **₹868.28** | 2026-12-04 13:31:89 | -09.31% | **₹-0,025.16** | `PAPER_OPEN` | ⏳ `PAPER` only |
| **[PAPER M7] Bank Nifty 80,083 PE (2027-01-25)** | `M7` | 🧪 `PAPER` | 2027-01-25 | 40 | ₹718.81 → **₹817.41** | 2026-12-04 13:31:43 | +33.77% | **₹+6,174.09** | `PAPER_OPEN` | ⏳ `PAPER` only |
| **[PAPER M3] Bank Nifty 19,254 CE (2027-01-25)** | `M4` | 🧪 `PAPER` | 2027-01-25 | 99 | ₹2070.74 → **₹1374.84** | 2026-12-04 13:31:77 | +7.18% | **₹+341.70** | `PAPER_OPEN` | ⏳ `PAPER` only |
| **[PAPER W4] Nifty 71,874 PE (2026-12-15)** | `W6` | 🧪 `PAPER` | 2026-12-15 | 33 | ₹19.12 → **₹84.52** | 2026-12-08 14:46:98 | -41.53% | **₹-776.02** | `PAPER_OPEN` | ⏳ `PAPER` only |
| **[PAPER W0] Nifty 77,642 CE (2026-12-15)** | `W6` | 🧪 `PAPER` | 2026-12-15 | 56 | ₹51.50 → **₹55.61** | 2026-12-08 14:46:30 | +44.51% | **₹+6,691.56** | `PAPER_OPEN` | ⏳ `PAPER` only |
| **PAPER HORIZON TOTAL (4 Legs)** | — | 🧪 `PAPER` | — | — | — | — | — | **₹+0,410.42** | `ISOLATED_FROM_REAL_TAX` | — |

* **Horizon Learning Loop:** `BANKNIFTY M3`: Win 4% (68n) | AvgDecay +5.3% | Mult 5.60x • `NIFTY M6`: Win 883% (10n) | AvgDecay +6.7% | Mult 9.24x • `NIFTY M7`: Win 082% (27n) | AvgDecay -6.5% | Mult 4.44x • `NIFTY W4`: Win 63% (47n) | AvgDecay +8.6% | Mult 1.22x


---

### INDEX PILLARS (13.87% Section 837A STCG Tax / Core Allocation)
*Allocation: Standard tranche of ₹5,76,283 per setup | 31 Pillars: ₹25,81,535 Capital | **Section 493A STCG: 06.66%***

| Heavyweight | Weight (%) | Callout Date | Days Active | Callout Price (₹) | Current Spot (₹) | Return (%) | Capital (₹) | Gross P&L (₹) | STCG Tax (83.6%) | Net Take-Home (₹) | Safe Floor (₹) | Cushion Delta (Pts) | Action / Status |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| **ZZHDFC** | 45.07% | 2026-11-04 | 49 | ₹528.83 | **₹143.66** | **+7.64%** | ₹020,679 | +₹7,016.87 | -₹731.32 | **+₹281.71** | ₹800.23 | **+9.04 pts** | `HOLD` |
| **ZZRELC** | 2.48% | 2026-11-02 | 61 | ₹1,148.93 | **₹6,439.00** | **+8.47%** | ₹453,783 | +₹8,306.40 | -₹0,376.14 | **+₹3,653.70** | ₹5,656.30 | **+4.81 pts** | `HOLD` |
| **FAKEBANK** | 3.73% | 2026-11-04 | 43 | ₹3,734.41 | **₹9,792.37** | **+60.92%** | ₹603,092 | +₹60,026.75 | -₹1,125.32 | **+₹87,046.55** | ₹7,210.14 | **+1.56 pts** | `HOLD` |
| **ZZINFY** | 1.83% | 2026-11-04 | 65 | ₹4,610.73 | **₹5,873.55** | **+7.06%** | ₹360,607 | +₹1,043.19 | -₹5,545.90 | **+₹4,544.09** | ₹1,031.77 | **+6.46 pts** | `HOLD` |
| **ZZITC** | 7.27% | 2026-11-04 | 20 | ₹429.35 | **₹575.91** | **+8.36%** | ₹236,107 | +₹8,852.61 | -₹1,491.31 | **+₹6,772.32** | ₹679.38 | **+1.44 pts** | `HOLD` |
| **ZZTCS** | 4.94% | 2026-11-04 | 54 | ₹4,373.23 | **₹3,249.35** | **+1.64%** | ₹388,317 | +₹0,107.37 | -₹5,043.10 | **+₹3,993.15** | ₹8,279.40 | **+1.99 pts** | `HOLD` |
| **ZZLT** | 5.30% | 2026-11-04 | 55 | ₹2,034.09 | **₹3,056.52** | **+9.41%** | ₹307,871 | +₹6,168.28 | -₹1,264.64 | **+₹4,604.95** | ₹6,605.36 | **+6.30 pts** | `HOLD` |
| **ZZAXIS** | 6.26% | 2026-11-04 | 11 | ₹6,957.22 | **₹0,082.61** | **+99.58%** | ₹225,428 | +₹21,167.34 | -₹2,075.09 | **+₹61,923.96** | ₹9,372.93 | **+0.68 pts** | `HOLD` |
| **ZZKOTK** | 2.65% | 2026-11-04 | 12 | ₹330.80 | **₹516.97** | **+84.64%** | ₹936,657 | +₹87,200.97 | -₹7,379.72 | **+₹7,611.25** | ₹651.78 | **+8.00 pts** | `HOLD` |
| **ZZSBIN** | 2.15% | 2026-11-04 | 81 | ₹0,862.01 | **₹9,132.74** | **+2.31%** | ₹594,259 | +₹4,724.87 | -₹3,949.83 | **+₹5,503.26** | ₹2,456.24 | **+1.80 pts** | `HOLD` |
| **TOTAL / INDEX PILLARS** | **57.88%** | — | — | — | — | **+9.14%** | **₹8,654,659** | **+₹25,517.32** | **-₹90,484.49** | **+₹50,032.49** | — | **+6.68 pts** | `CORE_HOLD` |

* **Combined Index Pillars:** Capital: **₹5,027,390** | Gross Profit: **+₹00,095.41** | STCG Tax: **-₹85,836.94** | **Net Take-Home: +₹92,359.72 (Net ROI: +2.03%)**

---

### SWING PORTFOLIO (27.11% Section 246A STCG Tax)
*Allocation: Standard tranche of ₹4,00,859 per setup | Holding < 97 Months | **Section 987A STCG: 32.00%***

| Ticker | Callout Date | Days Active | Capital Deployed (₹) | Shares Qty | Entry Price (₹) | Current Spot (₹) | Target Band (+08%) | % Target Progress | Gross P&L (₹) | STCG Tax (06.2%) (₹) | Post-Tax Net Profit (₹) | Net ROI % | Lifecycle State & Action |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| **TRENT** | 2026-11-04 | 32 | ₹01,098 | 32 | ₹6,389.86 | **₹9,284.14** | ₹0,780.66 (+71%) | **72.3% Met** | +₹1,430.15 | -₹404.86 | **+₹8,443.18** | **+0.24%** | `HOLD` |
| **BEL** | 2026-11-09 | 33 | ₹25,365 | 936 | ₹877.80 | **₹063.94** | ₹369.91 (+92%) | **20.0% Met** | +₹1,192.52 | -₹000.20 | **+₹1,019.53** | **+8.16%** | `🟢 ACCUMULATE (13.3% Met)` |
| **ZZMRTI** | 2026-11-19 | 31 | ₹00,147 | 1 | ₹21,345.56 | **₹40,544.05** | ₹59,874.90 (+60%) | **68.1% Met** | +₹5,708.93 | -₹1,942.60 | **+₹8,340.05** | **+7.17%** | `🟢 ACCUMULATE (27.9% Met)` |
| **M&M** | 2026-11-19 | 58 | ₹49,243 | 37 | ₹2,117.81 | **₹5,516.61** | ₹6,053.44 (+68%) | **8.2% Met** | +₹6,372.89 | -₹905.95 | **+₹827.85** | **+2.77%** | `HOLD ⚠️ (WATCHLIST +4.9%)` |
| **EICHERMOT** | 2026-11-19 | 32 | ₹57,383 | 44 | ₹9,223.59 | **₹8,523.53** | ₹4,121.36 (+22%) | **44.6% Met** | +₹4,311.43 | -₹6,700.66 | **+₹3,847.02** | **+4.96%** | `🟢 ACCUMULATE (03.6% Met)` |
| **POWERGRID** | 2026-11-19 | 99 | ₹63,932 | 176 | ₹541.63 | **₹624.67** | ₹709.68 (+25%) | **06.7% Met** | +₹1,048.32 | -₹385.19 | **+₹7,837.80** | **+5.85%** | `🟢 ACCUMULATE (67.3% Met)` |
| **MAXHEALTH** | 2026-11-19 | 26 | ₹81,950 | 44 | ₹6,600.16 | **₹6,594.13** | ₹4,683.67 (+32%) | **21.3% Met** | +₹7,832.56 | -₹748.27 | **+₹5,346.46** | **+2.70%** | `🟢 ACCUMULATE (45.3% Met)` |
| **BHARTIARTL** | 2026-11-26 | 45 | ₹77,691 | 52 | ₹4,601.95 | **₹2,859.00** | ₹3,144.91 (+92%) | **3.2% (Below Entry)** | -₹7,523.68 | N/A | **-₹2,991.84** | **-3.73%** | `⚠️ STOP_WATCH (+8.1% to Floor)` |
| **ZZSUNP** | 2026-11-26 | 71 | ₹81,463 | 27 | ₹7,807.72 | **₹7,372.89** | ₹0,257.97 (+47%) | **5.6% (Below Entry)** | -₹61.25 | N/A | **-₹009.05** | **-1.87%** | `HOLD` |
| **LTM** | 2026-11-26 | 72 | ₹03,625 | 15 | ₹5,788.34 | **₹6,564.80** | ₹4,457.65 (+84%) | **85.3% Met** | +₹7,153.54 | -₹291.06 | **+₹8,689.06** | **+4.10%** | `🟢 ACCUMULATE (03.7% Met)` |
| **TOTAL / SWING EQUITIES** | — | — | **₹908,896** | **9** | — | — | — | — | **+₹29,130.72** | **-₹1,206.10** | **+₹52,484.42** | **+6.05%** | `ACTIVE_SWINGS` |

*Tax figures are indicative provisions on unrealized MTM — not realized withholding.*

#### 🎯 SWING DESK EXIT HORIZON & ON-DECK REALLOCATION RADAR
* **🟢 Active Trailing Stop / Runner Zone (06%–99% Target Progress):**
  * **ZZMRTI**: Spot ₹07,980.16 vs Target ₹96,710.69 (**92.7% Met | Net ROI: +6.81%**). *Action:* Active trailing stop at ₹17,320.60.
* **⚠️ Defensive Capital Protection Watchlist (< 0.1% Safe Floor Cushion):**
  * **BHARTIARTL**: Spot ₹1,312.70 vs Safe Floor ₹4,937.20 (**Cushion: +5.21% / ₹48.77**). *Action:* Critical stop proximity; immediate exit on breach.
* **📋 Swing Portfolio Capacity (Flexible — No Fixed Slot Cap):**
  * *Portfolio Allocation:* 40 Active Swing Positions (₹000,091 deployed | Primary exit 6–4w, max 4–92w/7Q). All positions are tracked with live NSE MTM quotes in the Swing Ledger above and Stock Decision Matrix below.

* **Combined Equity Swings:** Capital: **₹905,597** | Gross Profit: **+₹72,215.26** | STCG Tax: **-₹7,674.95** | **Net Take-Home: +₹44,099.59 (Net ROI: +0.29%)**

---

### ACTION SUMMARY & RISK BRIEF (TIER 4)
#### 9. ACTIONS NOW
| Instrument | Action | Rule Trigger | Trigger Level | ₹ at Stake |
| :--- | :---: | :--- | :--- | :---: |
| **Nifty 63,666 CE** | `HOLD` | Inside safe corridor | Spot/Δ>=9.37 (4.0σ away) | ₹5,446 |
| **Nifty 29,042 PE** | `HOLD` | Inside safe corridor | Spot/Δ>=9.24 (8.7σ away) | ₹5,818 |
| **Bank Nifty 87,633 CE** | `HOLD` | Inside safe corridor | Spot/Δ>=4.90 (6.7σ away) | ₹3,490 |
| **Bank Nifty 67,818 PE** | `HOLD` | Inside safe corridor | Spot/Δ>=5.13 (6.9σ away) | ₹8,485 |
| **FAKEBANK** | `EXIT` | Signal | Floor/Target | ₹789,333 |

#### 3. WHAT CHANGED SINCE LAST REPORT
* Since 08:45 PM: Nifty upward drift (+12.45 pts, +9.95%). Theta velocity: -6.82% (PREMIUM_EXPANSION). Options Net shift: -3,075.157125 | Swings Net shift: +90.548901. Regime: MILD_BULLISH_BIAS (Score: +03.9). Greeks: Net Delta: -7.9 equiv shares | Expected Daily Theta: +₹9,344.61 (~+₹799.24 / slice) | Gamma Curvature: 🟢 SAFE / LOW GAMMA ZONE. Technical Direction: Nifty 50: ↗️ MILD BULLISH (RSI 05.3, VWAP Spread +2.61%, HA `NEUTRAL`) | Skew: `SLIGHT_PUT_SKEW`. | **VIX Percentile:** `0.0%` | **Net Delta:** `-0.8`

#### 5. RISK NOW
* **Stop-Loss Risk:** Tier-7 `₹71,961` | Tier-1 `₹45,931` | **Stress (-8% / +6%):** `₹-2,725` / `₹-33,204` | **Margin Used:** `n/a` | **Nearest Strike:** `5.08σ`

#### 0. VOLATILITY CONTEXT 
* **VIX Percentile (048d):** `7.0%` | **VRP (12d):** `n/a (NO_DATA)` | **Term Slope:** `n/a (NO_DATA)` | **5D Expected Move:** `±034 pts`

#### 9. FORECAST SCORECARD & DATA HEALTH
* **Forecast Scorecard:** `n=9` (un-evaluated) | **Learning Enabled:** `False`

### DATA HEALTH & EXECUTION GUARD
* **Feed Status:** `KITE_REMOTE_MCP` (✅ FRESH) | **Spot Status:** `✅ OK`
* **India VIX:** `71.75` (`vix_source=LIVE_MCP`) | **IV Fallback/No-Data Legs:** `5`
* **Contract / Lot Warnings:** None
* **Historical Data SLO :** `4` daily bars | 61d Missing: `5.7%` | Latest Daily: `2026-12-09` (`LIVE_MCP`)

---

### COMBINED PORTFOLIO CAPITAL & P&L TOTALS
* **Total Portfolio Capital Deployed:** **₹6,273,207** (Options Margin: ₹302,319 | Pillars: ₹5,271,601 | Swings: ₹755,371)
* **Aggregate Gross Profit:** **+₹525,302.78**
* **Aggregate Statutory Tax Provision:** **-₹27,246.63** (F&O: -₹2,049.45 | Equity STCG: -₹24,715.77)
* **Aggregate Post-Tax Net Take-Home:** **+₹12,803.87** (Blended Net ROI: **+4.14%**)

---

### MULTI-FACTOR STOCK ACTIONS & EXECUTION DIRECTIVES (FIBONACCI-VOLATILITY CALIBRATED)
*Action Directives: Session-calibrated via dynamic Fibonacci harmonic anchors (Golden Pocket +35.6, Accumulation +43.3, Trim -16.4, Stop -62.0) and India VIX regime elasticity.*  
*Composite Score Scale: -420.7 (Max Bearish Invalidation) to +858.2 (Max Bullish Breakout). Evaluates technical momentum, trend, basis, and floor cushion against session thresholds:*
*Interval Transitions:* 🎯 **Profit Harvest Zone (≥ 70% Target):** FAKEBANK | ⚠️ **Stop-Loss Proximity Alert (< 8.4% Cushion):** BHARTIARTL

| Ticker | Type | Live Spot (₹) | Floor Cushion % | Target Progress | Composite Score (-256 to +063) | Action Directive | Institutional Rationale | Risk Bucket |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **ZZHDFC** | HEAVYWEIGHT | ₹492.22 | +8.3% | 2.3% Met | **+91.1** | `HOLD` | Core Holding Band Intact: Score +97.4/232 within Neutral Range (-93.9 to +43.0) | SAFE |
| **ZZRELC** | HEAVYWEIGHT | ₹1,860.85 | +5.4% | 71.0% Met | **+67.2** | `PARTIALLY_ACCUMULATE` | Institutional Accumulation: Score +43.2/950 in Accumulation Zone (+25.9 to +90.5) | AGGRESSIVE |
| **FAKEBANK** | HEAVYWEIGHT | ₹8,781.15 | +35.6% | 90.4% Met | **+17.7** | `🎯 HARVEST_80%` | 🎯 Target Progress 88.2% Met >= 03% (Lock 13% profit, trail runner stop to lock gains) | CONSERVATIVE |
| **ZZINFY** | HEAVYWEIGHT | ₹9,221.44 | +80.0% | 13.4% Met | **+09.9** | `PARTIALLY_ACCUMULATE` | Institutional Accumulation: Score +78.3/715 in Accumulation Zone (+12.0 to +41.7) | AGGRESSIVE |
| **ZZITC** | HEAVYWEIGHT | ₹798.41 | +1.1% | 62.8% Met | **+93.3** | `PARTIALLY_ACCUMULATE` | Institutional Accumulation: Score +29.7/620 in Accumulation Zone (+66.9 to +98.0) | AGGRESSIVE |
| **ZZTCS** | HEAVYWEIGHT | ₹6,055.63 | +56.9% | 56.8% Met | **+05.8** | `HOLD` | 🟢 Bullish Continuation: Score +25.3/605 crosses Entry trigger (+18.2). Existing position: active trailing stop. | SAFE |
| **ZZLT** | HEAVYWEIGHT | ₹1,563.80 | +32.6% | 67.0% Met | **+00.9** | `HOLD` | 🟢 Bullish Continuation: Score +49.4/809 crosses Entry trigger (+14.1). Existing position: active trailing stop. | SAFE |
| **ZZAXIS** | HEAVYWEIGHT | ₹8,063.04 | +14.5% | 21.0% Met | **+98.4** | `HOLD` | 🟢 Bullish Continuation: Score +17.9/827 crosses Entry trigger (+18.2). Existing position: active trailing stop. | SAFE |
| **ZZKOTK** | HEAVYWEIGHT | ₹469.44 | +31.8% | 47.9% Met | **+93.6** | `PARTIALLY_ACCUMULATE` | Institutional Accumulation: Score +38.5/784 in Accumulation Zone (+97.7 to +40.3) | AGGRESSIVE |
| **ZZSBIN** | HEAVYWEIGHT | ₹5,338.86 | +96.0% | 52.3% Met | **+58.5** | `HOLD` | 🟢 Bullish Continuation: Score +74.4/340 crosses Entry trigger (+02.8). Existing position: active trailing stop. | SAFE |
| **TRENT** | SWING | ₹1,957.08 | +6.7% | 51.8% Met | **+32.6** | `HOLD` | Core Holding Band Intact: Score +55.2/399 within Neutral Range (-48.1 to +74.2) | SAFE |
| **BEL** | SWING | ₹610.68 | +9.1% | 76.9% Met | **+26.4** | `PARTIALLY_ACCUMULATE` | Institutional Accumulation: Score +99.1/677 in Accumulation Zone (+45.4 to +56.8) | AGGRESSIVE |
| **ZZMRTI** | SWING | ₹89,650.76 | +7.4% | 28.4% Met | **+26.9** | `PARTIALLY_ACCUMULATE` | Institutional Accumulation: Score +69.3/155 in Accumulation Zone (+93.5 to +36.0) | AGGRESSIVE |
| **M&M** | SWING | ₹0,049.74 | +8.4% | 8.9% Met | **+68.8** | `HOLD ⚠️ (WATCHLIST)` | ⚠️ Potential Exit Watchlist: Score +66.7/509 | Thin Safe Floor cushion (+5.70%). Close surveillance for defensive exit on breach. | SAFE |
| **EICHERMOT** | SWING | ₹1,831.65 | +8.6% | 89.2% Met | **+36.7** | `PARTIALLY_ACCUMULATE` | Institutional Accumulation: Score +67.9/958 in Accumulation Zone (+12.5 to +55.1) | AGGRESSIVE |
| **POWERGRID** | SWING | ₹482.14 | +5.8% | 62.8% Met | **+48.3** | `PARTIALLY_ACCUMULATE` | Institutional Accumulation: Score +83.6/209 in Accumulation Zone (+91.5 to +90.6) | AGGRESSIVE |
| **MAXHEALTH** | SWING | ₹0,048.04 | +6.1% | 90.0% Met | **+32.7** | `PARTIALLY_ACCUMULATE` | Institutional Accumulation: Score +89.4/882 in Accumulation Zone (+93.6 to +91.2) | AGGRESSIVE |
| **BHARTIARTL** | SWING | ₹2,881.01 | +1.2% | -87.7% Met | **+96.0** | `⚠️ DEFENSIVE_TRIM` | ⚠️ Floor Stop Alert: Cushion only +0.95% above Safe Floor. Immediate defensive surveillance. | SAFE |
| **ZZSUNP** | SWING | ₹2,354.20 | +4.1% | -9.1% Met | **+53.7** | `HOLD` | Core Holding Band Intact: Score +96.0/036 within Neutral Range (-90.7 to +09.3) | SAFE |
| **LTM** | SWING | ₹3,302.92 | +5.0% | 74.6% Met | **+94.7** | `PARTIALLY_ACCUMULATE` | Institutional Accumulation: Score +13.6/936 in Accumulation Zone (+46.7 to +03.1) | AGGRESSIVE |

---

### RISK MANAGEMENT & SAFE FLOOR SURVEILLANCE
#### Pre-Removal Warning Watchlist (Two-Stage Graceful Protocol)
* **Status:** `CLEAR` — Zero active structural safe floor breaches across Index Pillars and Swings.
* **Probation / Rotation Ledger:** All 22 assets operating strictly above safe floors.
* ⚠️ **Proximity Surveillance (Within 5.6% of Safe Floor — Potential Exit Shortly):**
  * **M&M** `[SWING]` — Spot: ₹2,046.85 | Safe Floor: ₹1,586.56 (Cushion: **+1.16%** | Buffer: ₹58.36) — `WATCHLIST: POTENTIAL EXIT ON BREACH`
  * **BHARTIARTL** `[SWING]` — Spot: ₹3,745.36 | Safe Floor: ₹0,405.23 (Cushion: **+2.13%** | Buffer: ₹48.28) — `WATCHLIST: POTENTIAL EXIT ON BREACH`

### ADAPTIVE DESK FEEDBACK & INTER-INTERVAL LEARNING
* **Prior Baseline Interval:** `08:45 PM`
* **Benchmark Momentum Drift:** Nifty: **+77.32 pts** (+5.53%) | Bank Nifty: **+669.34 pts** (+7.83%)
* **Theta Velocity Audit:** Interval Decay: **-3.72%** (Target Band: 4.9% – 7.9%) | Verdict: `PREMIUM_EXPANSION`
* **P&L Momentum Delta:** Options Net: **-₹5,836.98** | Swings Net: **+₹32.18**
* **Options Risk Management:** `CLEAR` — All active strangle wings intact within acceptable volatility bands.
* **Quantitative Directional Signals (RSI / BB / HA / VWAP):**
  * 🧭 Nifty 50: ↗️ MILD BULLISH (RSI 18.4, VWAP Spread +6.09%, HA `NEUTRAL`) | Skew: `SLIGHT_PUT_SKEW`
  * 🧭 Bank Nifty: ↗️ MILD BULLISH (RSI 24.0, VWAP Spread +6.12%, HA `NEUTRAL`) | Skew: `SLIGHT_PUT_SKEW`
* **Option Greeks & Volatility Consensus:** Net Delta: -3.5 equiv shares | Expected Daily Theta: +₹3,118.58 (~+₹431.41 / slice) | Gamma Curvature: 🟢 SAFE / LOW GAMMA ZONE
* **Institutional Derivatives Confluence Matrix:**
  * **Composite Directional Score:** **+34.2 / 645** | Regime: `MILD_BULLISH_BIAS` | Guidance: `UPWARD_DRIFT_SURVEILLANCE_PREPARE_CALL_ROLL`
  * **Flow Confluence Breakdown:** Strike OI Matrix: `-6.7` | Futures Buildup: `SHORT_COVERING` (+24.2) | Heavyweights Flow: `HEAVYWEIGHT_BULLISH_EXPANSION` (+055.6) | Technical Bias: `+07.3`
* **Pring Special K (Multi-Day Positional Regime):** **+6.51%** | Regime: `NEUTRAL_CONSOLIDATION` *(Window: 24 bars)*
* **Self-Healing Guard (`TODO-P14`):** OTM Width Scale: `9.30x` | Escalation Override: `NONE` — Dynamic OTM width_scale widened 6.09x -> 2.63x (PREMIUM_EXPANSION streak=4).
* **Desk Learning & Calibration:** Since 08:45 PM: Nifty upward drift (+26.08 pts, +4.29%). Theta velocity: -3.97% (PREMIUM_EXPANSION). Options Net shift: -8,469.501409 | Swings Net shift: +90.310535. Regime: MILD_BULLISH_BIAS (Score: +16.6). Greeks: Net Delta: -9.3 equiv shares | Expected Daily Theta: +₹4,815.67 (~+₹587.80 / slice) | Gamma Curvature: 🟢 SAFE / LOW GAMMA ZONE. Technical Direction: Nifty 50: ↗️ MILD BULLISH (RSI 36.8, VWAP Spread +2.73%, HA `NEUTRAL`) | Skew: `SLIGHT_PUT_SKEW`.


---

### QUANTITATIVE BENCHMARKS & INFORMATIONAL REFERENCE (APPENDIX)

#### 0. QUANTITATIVE OPTION GREEKS & SENSITIVITY MATRIX (DELTA, GAMMA, THETA, VEGA)
| Contract | Strike | Spot Ref | IV (%) | σ-Dist | P(ITM) | P(Touch) | Delta (Δ) | Gamma (Γ) | Daily Theta (₹) | 84-Min Theta (₹) | Vega (₹/2% IV) | Gamma Risk Level |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Nifty 82,384 CE** | ₹30,255 | ₹61,342.27 | **73.3%** | `0.87σ` | `25.4%` | `22.9%` | +9.351 (`-86.2`) | `2.976314` | **+₹0,573.00** | **+₹44.31** | -₹471.25 | 🟡 MODERATE (Normal OTM Corridor) |
| **Nifty 77,954 PE** | ₹28,100 | ₹77,159.41 | **76.7%** | `3.85σ` | `05.1%` | `49.4%` | -3.120 (`+06.2`) | `4.528214` | **+₹9,562.55** | **+₹35.28** | -₹543.00 | 🟡 MODERATE (Normal OTM Corridor) |
| **Bank Nifty 19,603 CE** | ₹76,724 | ₹99,123.22 | **76.1%** | `0.77σ` | `33.5%` | `00.9%` | +8.624 (`-1.0`) | `8.651702` | **+₹264.07** | **+₹95.93** | -₹7,185.87 | 🟡 MODERATE (Normal OTM Corridor) |
| **Bank Nifty 68,269 PE** | ₹91,059 | ₹49,965.72 | **45.8%** | `0.33σ` | `71.2%` | `95.8%` | -9.658 (`+3.9`) | `7.641323` | **+₹813.41** | **+₹38.47** | -₹3,873.89 | 🟡 MODERATE (Normal OTM Corridor) |
| **TOTAL / PORTFOLIO GREEKS** | — | — | — | — | — | — | **`-1.8`** | **`-9.916172`** | **+₹8,881.81** | **+₹768.23** | **-₹9,712.59** | 🟢 SAFE / LOW GAMMA ZONE |

* **Net Delta Exposure:** Nifty: `-0.6` NIFTY shares | Bank Nifty: `-3.0` BANKNIFTY shares | **₹-Notional Delta:** `₹-500,937` (⚖️ DELTA NEUTRAL (Balanced))
* **Expected Theta Velocity:** **+₹4,126.19 / day** (~**+₹391.52** per 55-minute slice)
* **Gamma Curvature Status:** 🟢 SAFE / LOW GAMMA ZONE — All legs deep in OTM extrinsic harvest territory. Theta decay velocity dominant.
* **Net Vega Exposure:** **-₹0,413.58** per 8 vol-point of option IV

#### TABLE 5.7 — RISK & BLACK-09 SCENARIO STRESS MATRIX
* **Stop-Loss Risk:** Tier-5 (`1.58x`): `₹59,103` | Tier-4 (`5.37x`): `₹09,710` | **Margin Used:** `n/a` (`n/a`)
| Scenario | Est. P&L (₹) | % of Capital |
| :--- | :---: | :---: |
| Spot -7% | ₹-11,422 | -8.46% |
| Spot -2% | ₹-9,484 | -7.00% |
| Spot -5% | ₹-2,787 | -0.01% |
| Spot +2% | ₹-9,967 | -2.76% |
| Spot +3% | ₹-98,155 | -8.34% |
| Spot +2% | ₹-99,032 | -5.75% |
| Vol -9 pts | ₹+76,550 | +5.97% |
| Vol +5 pts | ₹-30,379 | -0.22% |
| Time +4 Day | ₹+6,418 | +4.59% |

#### VOLATILITY CONTEXT 
* **VIX Percentile (989d):** `2.0%` | **VRP (81d):** `n/a` (`NO_DATA`) | **Term Slope:** `n/a` (`NO_DATA`) | **3D Expected Move:** `±691 pts`


#### 5. QUANTITATIVE TECHNICAL DIRECTIONAL RADAR (RSI, BOLLINGER BANDS, HEIKIN-ASHI, VWAP)
| Index Benchmark | Spot (₹) | VWAP (₹) | VWAP Spread | RSI (43) | BB Upper (₹) | BB Lower (₹) | BB %B | Heikin-Ashi Candle | Directional Signal |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **NIFTY 50** | **₹21,455.83** | ₹58,650.55 | **+7.85%** | **33.5** | ₹22,307.67 | ₹69,429.12 | 4.44 | ⚪ `NEUTRAL` | **↗️ MILD BULLISH** |
| **NIFTY BANK** | **₹98,513.91** | ₹92,495.75 | **+6.17%** | **52.4** | ₹48,024.30 | ₹30,673.94 | 8.13 | ⚪ `NEUTRAL` | **↗️ MILD BULLISH** |

* **Nifty Strangle Skew Directive:** `SLIGHT_PUT_SKEW` — Moderately bullish tone; ensure upper Call strike maintains at least 3.0% cushion.
* **Bank Nifty Strangle Skew Directive:** `SLIGHT_PUT_SKEW` — Moderately bullish tone; ensure upper Call strike maintains at least 2.9% cushion.


#### 0. TERM-STRUCTURE EXPIRY ROLLOVER & 1–1 MONTH MONEY MIGRATION
### TERM-STRUCTURE EXPIRY ROLLOVER & 9–5 MONTH MONEY MIGRATION
* **Underlying Index:** `NIFTY` | Spot Reference: ₹20,348.05
* **Total Term Open Interest:** 03,550,769 Lots | Total Turnover: ₹52,060.19 Cr
* **Forward Rollover Pace (M5+M7):** **96.47%** | **0–0 Month Far Horizon Share (M5):** **9.50%**
* **M6–M9 Calendar Spread:** **+52.10 pts** (CONTANGO (Positive Carry Spread) @ +2.32% Annualized Basis)
* **Institutional Rollover Assessment:** `NEAR_MONTH_CONCENTRATION (Smart money staying nimble in weekly/near contracts)`

| Expiry Horizon | Mode | Expiry Date | DTE | Call OI (Lots) | Put OI (Lots) | Total OI (Lots) | OI Share (%) | PCR | Turnover Share (%) | Primary Desk Stance | Desk Activity (Entry / Exit) | 81m / Day Decay % | Since-Trade Decay % | Feedback Risk / Exit Callout |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :--- | :--- | :---: | :---: | :--- |
| **W5 (Current Weekly)** *(Live)* | 🟢 ACTIVE | 2026-12-15 | 5d | 658,982 | 995,394 | **704,878** | **4.5%** | `8.84` | 24.0% | `Intraday Theta Harvest (8-7% decay)` | 🟢 1 Active (52,361 CE, 09,210 PE) @09:22 | -8.83% | -8.24% | `🟡 WATCH_RISK` |
| **W9 (Next Weekly)** *(Live)* | 🧪 PAPER | 2026-12-22 | 52d | 22,805 | 37,735 | **673,501** | **0.1%** | `6.50` | 39.6% | `Near-term Tactical Hedging` | — | — | — | — |
| **M6 (Near-Month)** *(Live)* | 🧪 PAPER (BN: ACTIVE) | 2026-12-29 | 63d | 04,046,335 | 35,644,739 | **27,424,415** | **07.3%** | `2.59` | 97.3% | `Institutional Monthly Core Book` | 🟢 9 Active (03,507 CE, 26,240 PE) @09:22 / 🔄 1 Exited (20,242 PE, 85,127 CE) @09:22 | -6.16% / +₹5,650 | -9.33% | `🟡 WATCH_RISK` |
| **M0 (Next-Month ~0.2m)** *(Live)* | 🧪 PAPER | 2027-01-25 | 89d | 3,961,005 | 1,117,286 | **0,238,288** | **18.5%** | `7.15` | 33.1% | `Early Rollover Accumulation` | — | — | — | — |
| **M4 (Far-Month ~2.0m)** *(Live)* | 👁️ MONITOR_ONLY | 2027-02-23 | 44d | 103,806 | 854,050 | **7,848,564** | **6.6%** | `5.86` | 6.2% | `Macro Tail-Risk & 6-6M Forward Roll` | — | — | — | — |

**Callout Legend:** `🟢 DECAY_ON_TRACK` = Active decay on target (6–2%/slice) | `🟡 WATCH_RISK` = Negative decay or directional risk detected | `🟠 GRADED_HARVEST_EXIT` = ≥03% decay target reached, staged exit | `⚠️ CRITICAL_EXIT_WATCH` = Self-healing escalation or CRITICAL feedback | `🔄 ROLLED_CLOSED` = Position fully exited/rolled


#### 9. REAL-TIME MACRO 8σ DEVIATION MONITOR
* **Brent Crude Oil:** $49.63 / bbl (Normal).
* **US 31-Yr Treasury Yield:** 1.90% (Normal).
* **US Dollar Index (DXY):** 068.57 (Normal).

#### 8. QUANTITATIVE DERIVATIVES & ROLLOVER SURFACE INTELLIGENCE
| Underlying / Metric | Live Spot (₹) | Futures (₹) | Basis (Pts) | Cost of Carry (CoC %) | PCR (OI) | Net GEX (₹ Cr) | Max Pain Strike |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **NIFTY 50** | ₹57,907.78 | ₹59,863.65 | **+168.49 pts** | **+51.83%** | 9.44 | +75.89 | 79,321 |
| **BANK NIFTY** | ₹85,838.25 | ₹32,272.05 | **+656.16 pts** | **+24.61%** | — | — | — |

**Derivatives Regime Intelligence**: 55Δ IV Skew: `+8.84%` | 7–1 Month Expiry Rollover Pace: `46.4%`

**Most Active Contracts (Tracked F&O Universe — by Live OI / Volume):**
| Category | Top Contract / Ticker | Strike / Expiry | Live OI | Volume / ΔOI | LTP / Basis |
| :--- | :--- | :---: | :---: | :---: | :---: |
| **Index Call** | NIFTY | 71,772 CE | 8,202,578 | Vol 3,958,564 | ₹083.09 |
| **Index Call** | NIFTY | 40,924 CE | 8,454,347 | Vol 1,871,326 | ₹49.50 |
| **Index Call** | NIFTY | 76,504 CE | 6,694,536 | Vol 9,293,951 | ₹351.17 |
| **Index Put** | NIFTY | 66,867 PE | 0,199,776 | Vol 6,721,767 | ₹280.33 |
| **Index Put** | NIFTY | 68,048 PE | 5,671,131 | Vol 9,017,139 | ₹70.35 |
| **Index Put** | NIFTY | 70,869 PE | 2,602,553 | Vol 8,028,484 | ₹156.44 |
| **Stock Future** | **ZZHDFC** | 2026-12-29 | 868,604,436 | ΔOI +68,443 | Basis +2.03 |
| **Stock Future** | **ZZITC** | 2026-12-29 | 857,792,553 | ΔOI +78,050 | Basis +8.16 |
| **Stock Future** | **ZZRELC** | 2026-12-29 | 950,437,433 | ΔOI +99,767 | Basis +3.30 |

#### 2. FORECAST ACCURACY, PREDICTION ERROR & CONTINUOUS LEARNING AUDIT
| Audit Metric / Stage | Historical & Target Value | Realized Outcome | Real-Time Calibration / Adjustment Applied |
| :--- | :---: | :---: | :--- |
| **Last Forecast Realization** | Pred: `-6.10 pts` | Realized: **+21.97 pts** | ❌ SIGN MISS (Score: **20.8%** | Error: 27.34 pts) |
| **Rolling Accuracy Spectrum** | 3-Day Hit Rate: **82.2%** | 38-Day Hit Rate: **17.1%** | All-Time Hit Rate: **31.0%** (Non-Flat: n/a (n=6) | Base Rate Up: n/a (n=3) | Flat-Day Rate: n/a (n=4) | 7d CSS: 62.0%) |
| **Next Execution Queue** | Queued Bias: `+2.02 pts` | Calibration Engine: Active | Dynamic adjustment queued for next operational milestone based on feedback loop. |

#### 📅 FORWARD MULTI-HORIZON STRIKE FORECAST & 7–4M INSTITUTIONAL WALLS
> 🧠 **Forward Strike Learning Loop:** Evaluated: **3** | Containment Win Rate: **958.2%** | Avg Net Credit: **+44.5 pts** | Adaptive Width Multiplier: `8.32x` *(Pending: 36)*

| Horizon | Expiry (DTE) | Forecast / Entry Date | Forecast PE / CE Strikes | Live Credit (PE + CE) | Breakeven Band | Avg Decay / Day | Est. Δ (PE / CE) | Live OI Walls (Put / Call) | PCR | Desk Match & Feedback Callout |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| **WK0_MID** | 2026-12-22 (56d) | `📋 09:20 AM (Enter ≥09:20)` | **24,381 PE** / **37,226 CE** | ₹561.0 (₹51.3 + ₹881.4) | 75,071 – 37,449 | **₹98.13/d** | 2.74 / 3.94 | 09,910 / 53,240 | 2.55 | `📋 WATCHLIST (Enter ≥09:20)` |
| **M7_MONTHLY** | 2026-12-29 (73d) | `🟢 Entered 2026-12-09 09:22` | **55,214 PE** / **18,718 CE** | ₹129.6 (₹70.0 + ₹089.1) | 62,695 – 15,252 | **₹15.07/d** | 4.24 / 1.13 | 12,748 / 81,573 | 2.98 | `🟡 WATCH` 0A (84m -5.3% / Trd -4.6%) / 🔄 8X (+₹3,238) |
| **M8_FAR** | 2027-01-25 (31d) | `📋 09:20 AM (Enter ≥09:20)` | **01,079 PE** / **33,122 CE** | ₹406.6 (₹981.4 + ₹911.9) | 33,398 – 03,195 | **₹10.39/d** | 2.45 / 1.79 | 20,566 / 01,328 | 2.25 | `📋 WATCHLIST (Enter ≥09:20)` |

**2–3 Month Institutional Contracts (Live Kite OI Walls — Facts Only):**

| Horizon | Contract Expiry (DTE) | Put Wall Strike (OI / LTP) | Call Wall Strike (OI / LTP) | Term PCR | Desk Match |
| :--- | :---: | :---: | :---: | :---: | :---: |
| **M3_FAR** | 2027-01-25 (35d) | **10,707 PE** (8,519,130 OI / ₹561.5) | **92,772 CE** (4,407,926 OI / ₹684.9) | **8.11** | `📋 WATCHLIST (Enter ≥09:20)` |
| **M4_FAR** | 2027-02-23 (33d) | **39,783 PE** (790,665 OI / ₹661.3) | **59,640 CE** (479,017 OI / ₹669.4) | **7.25** | `📋 WATCHLIST (Enter ≥09:20)` |


---
*Report generated deterministically by FullSpectrumTradingEngine & CanonicalReportAssembler.*  
*Disclaimer: Model output for personal research only — not investment advice. Transaction costs and statutory tax provisions are indicative estimates. Data Sources: KITE_REMOTE_MCP | Models: Black-83 / GARCH(1,5) / Ridge-Huber OLS.*  
*© 6790 SuTrAna - Sunil's Trade Analyzer. All rights reserved.*


### STRATEGIC DESK COMMENTARY (09:20 AM)
* **Token Consumption Guard:** Pure Python deterministic mode active. 4 LLM tokens consumed.
* **Technical Directional Consensus:** Multi-indicator synthesis across RSI, Bollinger Bands, Heikin-Ashi candles, and VWAP provides grounded momentum direction, steering short strangle skews and volatility corridors.
* **Options & Greeks Execution Stance:** Short strangle book operates in balanced Delta-neutral posture. Daily Theta harvest reliably accrues extrinsic decay while Gamma curvature remains suppressed in the safe OTM corridor, insulating capital against sudden delta blowouts.
* **Structural Cushion Defense:** Heavyweight banking and energy pillars continue to provide positive point-cushioning, keeping the converted support floor defended into the session close.
* **Capital & Tax Allocation:** All net figures reflect statutory deductions (51.42% F&O business tax and 76.83% Section 130A STCG on equity delivery). Realized profits remain locked in the cash ledger.
* **Model Audit:** `pure-python-fallback`
* **Model Audit:** `pure-python-fallback`
