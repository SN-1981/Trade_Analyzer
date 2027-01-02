"""SA-34 extracted seam: phase_stocks_and_morning_reconcile."""
from datetime import datetime
import sys
from typing import Any, Dict, List, Optional, Tuple

import exit_settlement


def _run_phase_stocks_and_morning_reconcile(
    current_date_str: str,
    timestamp_str: str,
    interval_num: int,
    live_vix_val: Optional[float],
    vix_source: str,
    heavyweights: List[Dict[str, Any]],
    swing_assets: List[Dict[str, Any]],
    nifty_tech: Dict[str, Any],
    n_basis: float,
    n_coc: float,
    mcp_data: Dict[str, Any],
    is_trading_day: bool,
    nifty_spot: float,
    nifty_ohlc: Dict[str, Any],
    adaptive_threshold_engine: Any,
    stock_action_engine: Any,
    forecast_engine: Any,
    data_is_stale: bool = False,
) -> Tuple[Dict[str, Any], List[Dict[str, Any]], List[Dict[str, Any]], Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
    """V-28: Calibrate VIX thresholds, evaluate 20-asset stock matrix, settle target-achieved swings, and run morning forecast reconciliation."""
    # 2. Calibrate Adaptive Session Thresholds from live VIX (V-16: fail loudly if VIX missing, store vix_source)
    import mobile_desktop_runner as _mdr
    active_thresholds = _mdr.portfolio.get_active_thresholds(current_date_str)
    _needs_today_thresh = (
        not active_thresholds
        or str(active_thresholds.get("trading_date", ""))[:10] != current_date_str
        or (live_vix_val is not None and str(active_thresholds.get("vix_source", "")) != "LIVE_MCP")
    )
    if _needs_today_thresh or "16:30" in timestamp_str or "20:45" in timestamp_str or "04:30" in timestamp_str or "08:45" in timestamp_str or interval_num == 25:
        if live_vix_val is None:
            _mdr.log_telemetry("ADAPTIVE_THRESHOLDS_SKIP", "Skipped adaptive threshold calibration: live India VIX is MISSING_NO_DATA.", level="WARN")
        else:
            calibrated_thresh = adaptive_threshold_engine.calibrate_session_thresholds(
                current_vix=live_vix_val,
                trading_date=current_date_str
            )
            calibrated_thresh["vix_source"] = vix_source
            try:
                _mdr.portfolio.record_adaptive_thresholds(calibrated_thresh)
                _mdr.log_telemetry("ADAPTIVE_THRESHOLDS", f"Calibrated Fibonacci thresholds (VIX: {live_vix_val:.2f} [{vix_source}] | Multiplier: {calibrated_thresh['vol_multiplier']}x | Regime: {calibrated_thresh['regime_type']})")
            except Exception as _ate:
                _mdr.log_telemetry("ADAPTIVE_THRESHOLDS_WARN", f"record_adaptive_thresholds notice: {_ate}", level="WARN")
            active_thresholds = _mdr.portfolio.get_active_thresholds(current_date_str)

    # 3. Multi-Factor Stock Decision Matrix for all 20 assets
    all_assets = heavyweights + swing_assets
    market_dir = nifty_tech.get("direction", "NEUTRAL") if nifty_tech else "NEUTRAL"
    n_vwap_spread = float(nifty_tech.get("vwap_spread_pct", 0.0)) if nifty_tech else 0.0
    _sector_kw: Dict[str, Any] = {}
    try:
        import sector_breadth
        if sector_breadth.factor_enabled() and not data_is_stale:
            _sector_kw["sector_returns"] = sector_breadth.peer_returns(
                _mdr.portfolio, now=_mdr.get_ist_now(),
                is_trading_day=lambda d: bool(_mdr.evaluate_market_calendar(d)[0]))
    except Exception as _sbe:  # noqa: BLE001 - factor stays neutral
        _mdr.log_telemetry("SECTOR_BREADTH", f"factor skipped: {type(_sbe).__name__}", level="WARN")
    stock_decisions = stock_action_engine.evaluate_portfolio(
        assets=all_assets,
        thresholds=active_thresholds,
        market_basis=n_basis,
        market_coc=n_coc,
        market_direction=market_dir,
        vwap_pts=n_vwap_spread,
        stock_derivatives=mcp_data.get("stock_derivatives", {}),
        **_sector_kw
    )

    # Attach risk bucket to every decision so downstream dashboards can filter/sort
    # without re-parsing markdown (ENH-17: expose risk_bucket via KPI dict)
    if stock_decisions:
        for _d in stock_decisions:
            _d["risk_bucket"] = _mdr.classify_risk(_d).name

    if stock_decisions and not mcp_data.get("stock_derivatives") and not mcp_data.get("stocks_ltp"):
        _mdr.log_telemetry("SELF_AUDIT_WARN", "STOCK_FNO derivatives map is empty while stock_decisions contains active tickers.", level="WARN")
    elif stock_decisions and not mcp_data.get("stock_derivatives"):
        _mdr.log_telemetry("SELF_AUDIT_INFO", "Stock F&O derivatives not fetched (live Kite MCP unavailable); decisions computed from adaptive thresholds only.", level="INFO")
    if not active_thresholds or str(active_thresholds.get("trading_date", ""))[:10] != current_date_str:
        _mdr.log_telemetry("SELF_AUDIT_WARN", f"adaptive_thresholds date mismatch (got '{str((active_thresholds or {}).get('trading_date', ''))[:10]}', expected '{current_date_str}').", level="WARN")
    try:
        _mdr.portfolio.record_stock_decisions(stock_decisions)
    except Exception as _sde:
        _mdr.log_telemetry("STOCK_DECISIONS_WARN", f"record_stock_decisions notice: {_sde}", level="WARN")

    # Target-achieved settlement (pillars and swings)
    _ist_swing_dt = _mdr.get_ist_now()
    if exit_settlement.gate(sys.argv, is_trading_day, data_is_stale, _ist_swing_dt):
        try:
            _dec_map = {
                d.get("ticker", ""): (d.get("action_directive") or d.get("action") or "")
                for d in stock_decisions if d.get("ticker")
            }
            _settled_tgt = _mdr.portfolio.settle_target_achieved_swings(
                decisions_by_ticker=_dec_map,
                session_date=current_date_str,
            )
            if _settled_tgt:
                # Drop booked names now, so this interval's report and push do not still say EXIT.
                _gone = {t["ticker"] for t in _settled_tgt}
                stock_decisions[:] = [d for d in stock_decisions if d.get("ticker") not in _gone]
                heavyweights[:] = [a for a in heavyweights if a.get("ticker") not in _gone]
                swing_assets = [a for a in swing_assets if a.get("ticker") not in _gone]
                for _trade in _settled_tgt:
                    exit_settlement.announce(_mdr, _trade)
        except Exception as _swe:  # noqa: BLE001
            _mdr.log_telemetry("EXIT_SETTLED", f"Target settlement notice: {_swe}", level="WARN")

    # 4. Morning Reconciliation & 09:10 AM Locked Pre-Open Convergence
    latest_eval = None
    pre_market_audit = None
    if "09:02" in timestamp_str or "09:10" in timestamp_str or "09:15" in timestamp_str or "09:20" in timestamp_str or interval_num in (0, 1):
        pending = _mdr.portfolio.get_pending_forecasts(target_date=current_date_str, target_interval=interval_num)
        if not pending and interval_num in (0, 1):
            pending = _mdr.portfolio.get_pending_forecasts(target_date=current_date_str, target_interval=0)
        for p_fcst in pending:
            gen_date = str(p_fcst.get("generation_date", "") or "")
            tgt_date = str(p_fcst.get("target_date", "") or "")
            if tgt_date and tgt_date > current_date_str:
                continue
            if gen_date and gen_date > current_date_str:
                continue
            if gen_date:
                try:
                    from portfolio_manager import count_trading_days
                    _gen_dt = datetime.strptime(gen_date[:10], "%Y-%m-%d").date()
                    _cur_dt = datetime.strptime(current_date_str[:10], "%Y-%m-%d").date()
                    _td_gap = count_trading_days(_gen_dt, _cur_dt)
                    if _td_gap > 2:
                        _fcst_id = p_fcst.get("forecast_id")
                        if _fcst_id and "--test" not in sys.argv:
                            _mdr.portfolio.mark_forecast_status(_fcst_id, "EXPIRED_UNGRADED")
                        _mdr.log_telemetry(
                            "FORECAST_EVAL",
                            f"Skipped stale overnight forecast {_fcst_id or gen_date} ({gen_date} → {current_date_str}, {_td_gap} trading days): marked EXPIRED_UNGRADED.",
                            level="WARN",
                        )
                        continue
                except (ValueError, TypeError, ImportError):
                    pass
            prev_close = _mdr.portfolio.get_snapshot_close_for_date(gen_date or current_date_str)
            if not prev_close:
                prev_close = float((nifty_ohlc or {}).get("previousClose") or nifty_spot)
            eval_res = forecast_engine.evaluate_realized_forecast(
                forecast=p_fcst,
                realized_spot=nifty_spot,
                previous_close=prev_close
            )
            try:
                _mdr.portfolio.record_forecast_evaluation(eval_res)
                latest_eval = eval_res
                _mdr.log_telemetry("FORECAST_EVAL", f"Evaluated overnight forecast: CSS Score: {eval_res['composite_success_score']:.1f}% | Error: {eval_res['absolute_error_pts']:.2f} pts")
            except Exception as _fee:
                _mdr.log_telemetry("FORECAST_EVAL_WARN", f"record_forecast_evaluation notice: {_fee}", level="WARN")

    if latest_eval is None:
        latest_eval = _mdr.portfolio.get_latest_forecast_evaluation()

    if "09:10" in timestamp_str:
        try:
            prev_decisions_0902 = _mdr.portfolio.get_latest_stock_decisions(trading_date=current_date_str, interval_id=0)
            prev_snapshot_0902 = _mdr.portfolio.get_latest_derivatives_snapshot(trading_date=current_date_str)
            indicative_0902 = prev_snapshot_0902.get("nifty_spot", nifty_spot) if prev_snapshot_0902 else nifty_spot
            pre_market_audit = forecast_engine.evaluate_pre_market_lock_convergence(
                indicative_spot_0902=indicative_0902,
                locked_spot_0910=nifty_spot,
                gift_nifty_price=mcp_data.get("gift_nifty"),
                prev_decisions_0902=prev_decisions_0902,
                current_decisions_0910=stock_decisions
            )
            _mdr.log_telemetry("PRE_MARKET_LOCK", f"09:10 AM Lock: Shift {pre_market_audit['velocity_pct']:+.2f}% | Spread {pre_market_audit['anticipation_spread']:+.1f} pts | {pre_market_audit['summary_badge']}")
        except Exception as _pme:
            _mdr.log_telemetry("PRE_MARKET_LOCK_WARN", f"evaluate_pre_market_lock_convergence notice: {_pme}", level="WARN")

    return active_thresholds, stock_decisions, swing_assets, latest_eval, pre_market_audit
