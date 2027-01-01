"""When the engine may book an exit into the local holdings ledger, and how it announces it."""
from __future__ import annotations

import os
from datetime import datetime
from typing import Any, Dict, Sequence

OPEN_MINUTE = 9 * 60 + 15
CLOSE_MINUTE = 15 * 60 + 30


def env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, "").strip() or default)
    except ValueError:
        return default


def gate(argv: Sequence[str], is_trading_day: bool, data_is_stale: bool, now: datetime) -> bool:
    """True only for a live run, in market hours, on fresh data, with the kill switch on."""
    if os.getenv("SUTRANA_AUTO_SETTLE_EXITS", "true").strip().lower() in ("0", "false", "no", "off"):
        return False
    if "--test" in argv or "--dry-run" in argv or data_is_stale or not is_trading_day:
        return False
    return OPEN_MINUTE <= now.hour * 60 + now.minute <= CLOSE_MINUTE


def announce(mdr: Any, trade: Dict[str, Any]) -> None:
    """One telemetry line and one push per booked exit. Never raises."""
    try:
        mdr.log_telemetry(
            "EXIT_SETTLED",
            f"Closed {trade['ticker']} ({trade.get('asset_type', 'SWING')}, {trade['close_reason']}) | "
            f"Entry ₹{trade['entry_price']:,.2f} → Exit ₹{trade['exit_price']:,.2f} | Net ₹{trade['net_pnl']:+,.2f}",
            level="INFO")
        mdr.dispatch_native_alert(
            f"EXIT BOOKED {trade['ticker']} at Rs {trade['exit_price']:,.2f} | net Rs {trade['net_pnl']:+,.0f} "
            f"({trade['close_reason']}). Local ledger only: sell with your broker.")
    except Exception as exc:  # noqa: BLE001 - the booking is committed; the notice must not fail the interval
        mdr.log_telemetry("EXIT_SETTLED", f"exit notice failed for {trade.get('ticker')}: {exc}", level="WARN")
