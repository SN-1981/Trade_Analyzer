"""SA-34 extracted seam: phase_mark_stocks."""
import sys
from typing import Any, Dict, List

def _run_phase_mark_stocks(
    heavyweights: List[Dict[str, Any]],
    swing_assets: List[Dict[str, Any]],
    mcp_data: Dict[str, Any],
    is_trading_day: bool,
) -> tuple:
    """V-28 (Phase 2A: Mark Stocks): Updates stock spots and settles breached swings."""
    import mobile_desktop_runner as _mdr

    _all_tickers = set()
    for asset in list(heavyweights) + list(swing_assets):
        ticker = asset.get("ticker") or asset.get("symbol") or asset.get("name")
        if ticker:
            _all_tickers.add(str(ticker).upper())

    mcp_stocks = mcp_data.get("stocks_ltp", {})
    _fresh_prices: Dict[str, float] = {}   # ENH-24: only prices fetched THIS interval (never a stale stored spot)
    _price_sources: Dict[str, str] = {}
    for _ticker in sorted(_all_tickers):
        _ltp = mcp_stocks.get(_ticker)
        if _ltp is None:
            _ltp = _mdr.fetch_stock_ltp(_ticker)
        if _ltp is not None:
            try:
                _mdr.portfolio.update_spot(_ticker, _ltp)
                _fresh_prices[_ticker] = _ltp
                _price_sources[_ticker] = "MCP" if _ticker in mcp_stocks else "NSE_HTTP"
                _mdr.log_telemetry("MARK_TO_MARKET", f"{_ticker} → ₹{_ltp:,.2f} (Source: {'MCP' if _ticker in mcp_stocks else 'NSE_HTTP'})", level="INFO")
            except (OSError, ValueError, RuntimeError) as _e:
                _mdr.log_telemetry("MARK_TO_MARKET", f"update_spot({_ticker}) failed: {_e}", level="WARN")

    _ist_mtm = _mdr.get_ist_now()
    _capture_post_close_prices(_mdr, _ist_mtm, is_trading_day, _fresh_prices, _price_sources)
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


# ENH-24: from 16:00 IST the cash market (including the closing session) is over, so a fresh quote is the day's
# closing price. The 04:00 PM, 04:30 PM and 08:45 PM intervals each overwrite the day's row (last one wins).
CLOSE_CAPTURE_FROM_MINUTE = 16 * 60


def _capture_post_close_prices(_mdr, now, is_trading_day: bool, prices: Dict[str, float], sources: Dict[str, str]) -> int:
    """Record fresh post-close prices as the day's close. Never raises; never runs under --test."""
    if "--test" in sys.argv or not is_trading_day or not prices:
        return 0
    if (now.hour * 60 + now.minute) < CLOSE_CAPTURE_FROM_MINUTE:
        return 0
    try:
        n = _mdr.portfolio.record_stock_daily_closes(now.strftime("%Y-%m-%d"), prices, sources)
        _mdr.log_telemetry("DAILY_CLOSE", f"Captured {n}/{len(prices)} post-close prices for {now.strftime('%Y-%m-%d')}.")
        return n
    except Exception as exc:  # noqa: BLE001 - price capture must never fail an interval
        _mdr.log_telemetry("DAILY_CLOSE", f"post-close price capture skipped: {exc}", level="WARN")
        return 0
