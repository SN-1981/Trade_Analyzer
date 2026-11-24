# STANDARDIZED OPERATIONAL REPORTING ARCHITECTURE (TRADING DESK FROZEN SPEC)

### FLASH ALERT (<200 Bytes)
- Enforces strict Separation of Concerns. Lightweight alert to mobile lockscreen (<200 bytes).

### MARKET RADAR
- Nifty 50 & Bank Nifty Cash Spot, Session Range, and distance to VWAP.
- Put Wall & Structural Support Buffers (e.g. Nifty ₹25,200 Support Base).
- Basket A Heavyweight Cushion Points (+11.45 to +14.30 pts).

### OPTIONS ENGINE (31.20% F&O Business Tax)
- 15-minute slice P&L vs. Aggregated Session P&L.
- Dual Fibonacci Theta Decay vs. 4.0% - 5.0% target band.
- 50% Trailing Stop-to-Breakeven trigger tracking.
- Non-speculative F&O Business Income Tax deduction at 31.20% (30% slab + 4% cess).

### INDEX PILLARS
- Independent callout tracking for the 10 core index drivers (55.1% Nifty / 77.5% Bank Nifty).
- Net index cushion contribution per heavyweight against structural safe floors.

### SWING PORTFOLIO (20.80% Section 111A STCG Tax)
- High-beta swing setups (standard ₹1,00,000 retail tranches / +18% target band).
- Whole-share cash delivery accumulation and safe floors.
- Section 111A Short-Term Capital Gains Tax at 20.80% (20% base + 4% cess).

### RISK & MACRO GAUGES
- Pre-Removal Warning Watchlist (Two-Stage Graceful Protocol).
- Real-Time Global Macro 3σ Shock Monitor (Brent >$2.50 shift, US 10Y >±12 bps, DXY >±0.85%).
