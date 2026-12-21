"""SA-34 extracted seam: phase_mark_stocks."""
import sys
from typing import Any, Dict, List
from mobile_desktop_runner import fetch_stock_ltp
import mobile_desktop_runner as _mdr
def _run_phase_mark_stocks(
    heavyweights: List[Dict[str, Any]],
    swing_assets: List[Dict[str, Any]],
    mcp_data: Dict[str, Any],
    is_trading_day: bool,
) -> tuple:
    """V-28 (Phase 2A: Mark Stocks): Updates stock spots and settles breached swings."""
    _all_tickers = set()
    for asset in list(heavyweights) + list(swing_assets):
        ticker = asset.get("ticker") or asset.get("symbol") or asset.get("name")
        if ticker:
            _all_tickers.add(str(ticker).upper())

    mcp_stocks = mcp_data.get("stocks_ltp", {})
    for _ticker in sorted(_all_tickers):
        _ltp = mcp_stocks.get(_ticker)
        if _ltp is None:
            _ltp = fetch_stock_ltp(_ticker)
        if _ltp is not None:
            try:
                _mdr.portfolio.update_spot(_ticker, _ltp)
                _mdr.log_telemetry("MARK_TO_MARKET", f"{_ticker} → ₹{_ltp:,.2f} (Source: {'MCP' if _ticker in mcp_stocks else 'NSE_HTTP'})", level="INFO")
            except (OSError, ValueError, RuntimeError) as _e:
                _mdr.log_telemetry("MARK_TO_MARKET", f"update_spot({_ticker}) failed: {_e}", level="WARN")

    _ist_mtm = _mdr.get_ist_now()
    if "--test" not in sys.argv and is_trading_day and (_ist_mtm.hour * 60 + _ist_mtm.minute) >= (9 * 60 + 15):
        try:
            _settled_sw = _mdr.portfolio.settle_breached_swings(session_date=_ist_mtm.strftime("%Y-%m-%d"))
            if _settled_sw:
                swing_assets = _mdr.portfolio.get_swing_assets()
            for _sw in _settled_sw:
                _mdr.log_telemetry(
                    "SWING_EXIT_SETTLED",
                    f"Closed {_sw['ticker']} ({_sw['close_reason']}) | Entry ₹{_sw['entry_price']:,.2f} → Exit ₹{_sw['exit_price']:,.2f} | Net ₹{_sw['net_pnl']:+,.2f}",
                    level="WARN",
                )
        except (OSError, ValueError, RuntimeError, KeyError) as _swe:
            _mdr.log_telemetry("SWING_EXIT_SETTLED", f"Swing exit settlement notice: {_swe}", level="WARN")

    return _mdr.portfolio.get_heavyweights(), _mdr.portfolio.get_swing_assets()
