"""SA-34 extracted seam: phase_execute_and_render."""
import os
import sys
from typing import Any, Dict


def _run_phase_execute_and_render(
    interval_num: int,
    timestamp_str: str,
    ing: Dict[str, Any],
    df: Dict[str, Any],
) -> None:
    """V-28: Execute options defense, OI snapshot, stock matrix, forecasts/paper horizons, and report dispatch."""
    import mobile_desktop_runner as _mdr
    nifty_spot = ing["nifty_spot"]
    banknifty_spot = ing["banknifty_spot"]
    mcp_data = ing["mcp_data"]
    data_is_stale = ing["data_is_stale"]
    data_source_label = ing["data_source_label"]
    is_trading_day = ing["is_trading_day"]
    session_desc = ing["session_desc"]
    options_legs = ing["options_legs"]
    heavyweights = ing["heavyweights"]
    swing_assets = ing["swing_assets"]

    macro = df["macro"]
    base_push_note = df["base_push_note"]
    feedback_loop = df["feedback_loop"]
    options_greeks_engine = df["options_greeks_engine"]
    derivatives_engine = df["derivatives_engine"]
    adaptive_threshold_engine = df["adaptive_threshold_engine"]
    forecast_engine = df["forecast_engine"]
    stock_action_engine = df["stock_action_engine"]
    nifty_ohlc = df["nifty_ohlc"]
    banknifty_ohlc = df["banknifty_ohlc"]
    nifty_tech = df["nifty_tech"]
    banknifty_tech = df["banknifty_tech"]
    tech_bundle = df["tech_bundle"]
    live_vix_val = df["live_vix_val"]
    vix_source = df["vix_source"]
    portfolio_greeks = df["portfolio_greeks"]
    current_date_str = df["current_date_str"]
    time_tag = df["time_tag"]
    nifty_fut_val = df["nifty_fut_val"]
    bn_fut_val = df["bn_fut_val"]
    n_basis = df["n_basis"]
    bn_basis = df["bn_basis"]
    n_coc = df["n_coc"]
    bn_coc = df["bn_coc"]
    curr_nifty_oi = df["curr_nifty_oi"]
    fut_buildup = df["fut_buildup"]
    chain_data = df["chain_data"]
    strike_oi_analysis = df["strike_oi_analysis"]
    heavyweights_confluence = df["heavyweights_confluence"]
    hist_closes = df["hist_closes"]
    feedback = df["feedback"]
    self_healing = df["self_healing"]
    effective_width_scale = df["effective_width_scale"]
    feedback_md = df["feedback_md"]

    options_legs, portfolio_greeks, greeks_table_md, directives, has_proactive_crit = _mdr._run_phase_options_defense_and_rolls(
        options_legs=options_legs,
        feedback=feedback,
        portfolio_greeks=portfolio_greeks,
        self_healing=self_healing,
        nifty_spot=nifty_spot,
        banknifty_spot=banknifty_spot,
        effective_width_scale=effective_width_scale,
        nifty_tech=nifty_tech,
        banknifty_tech=banknifty_tech,
        is_trading_day=is_trading_day,
        session_desc=session_desc,
        live_vix_val=live_vix_val,
        options_greeks_engine=options_greeks_engine,
        feedback_loop=feedback_loop,
        mcp_data=mcp_data,
    )

    live_pcr_oi, live_pcr_vol, live_max_pain, bn_pcr_oi, bn_max_pain, bn_net_gex_cr, snapshot_dict = _mdr._run_phase_oi_and_snapshot(
        chain_data=chain_data,
        strike_oi_analysis=strike_oi_analysis,
        mcp_data=mcp_data,
        banknifty_spot=banknifty_spot,
        nifty_spot=nifty_spot,
        live_vix_val=live_vix_val,
        derivatives_engine=derivatives_engine,
        current_date_str=current_date_str,
        interval_num=interval_num,
        timestamp_str=timestamp_str,
        nifty_fut_val=nifty_fut_val,
        n_basis=n_basis,
        n_coc=n_coc,
        bn_fut_val=bn_fut_val,
        bn_basis=bn_basis,
        bn_coc=bn_coc,
        portfolio_greeks=portfolio_greeks,
    )

    n_vwap_spread = float(nifty_tech.get("vwap_spread_pct", 0.0)) if nifty_tech else 0.0
    active_thresholds, stock_decisions, swing_assets, latest_eval, pre_market_audit = _mdr._run_phase_stocks_and_morning_reconcile(
        current_date_str=current_date_str,
        timestamp_str=timestamp_str,
        interval_num=interval_num,
        live_vix_val=live_vix_val,
        vix_source=vix_source,
        heavyweights=heavyweights,
        swing_assets=swing_assets,
        nifty_tech=nifty_tech,
        n_basis=n_basis,
        n_coc=n_coc,
        mcp_data=mcp_data,
        is_trading_day=is_trading_day,
        nifty_spot=nifty_spot,
        nifty_ohlc=nifty_ohlc,
        adaptive_threshold_engine=adaptive_threshold_engine,
        stock_action_engine=stock_action_engine,
        forecast_engine=forecast_engine,
        data_is_stale=data_is_stale,
    )

    (
        latest_forecast,
        rolling_metrics,
        fwd_strikes_analysis,
        fwd_learning_stats,
        paper_horizon_legs,
        horizon_feedback_stats,
        horizon_fb_eval,
        options_legs,
    ) = _mdr._run_phase_forecasts_and_paper_horizons(
        current_date_str=current_date_str,
        timestamp_str=timestamp_str,
        interval_num=interval_num,
        time_tag=time_tag,
        latest_eval=latest_eval,
        mcp_data=mcp_data,
        nifty_spot=nifty_spot,
        banknifty_spot=banknifty_spot,
        nifty_fut_val=nifty_fut_val,
        n_basis=n_basis,
        heavyweights_confluence=heavyweights_confluence,
        fut_buildup=fut_buildup,
        n_vwap_spread=n_vwap_spread,
        snapshot_dict=snapshot_dict,
        hist_closes=hist_closes,
        live_vix_val=live_vix_val,
        is_trading_day=is_trading_day,
        feedback=feedback,
        options_legs=options_legs,
        forecast_engine=forecast_engine,
        feedback_loop=feedback_loop,
        data_is_stale=data_is_stale,
    )

    _mdr._run_phase_render_and_dispatch(
        timestamp_str=timestamp_str,
        interval_num=interval_num,
        nifty_spot=nifty_spot,
        banknifty_spot=banknifty_spot,
        options_legs=options_legs,
        heavyweights=heavyweights,
        swing_assets=swing_assets,
        macro=macro,
        base_push_note=base_push_note,
        data_source_label=data_source_label,
        data_is_stale=data_is_stale,
        feedback_md=feedback_md,
        nifty_ohlc=nifty_ohlc,
        banknifty_ohlc=banknifty_ohlc,
        snapshot_dict=snapshot_dict,
        latest_forecast=latest_forecast,
        latest_eval=latest_eval,
        rolling_metrics=rolling_metrics,
        stock_decisions=stock_decisions,
        fwd_strikes_analysis=fwd_strikes_analysis,
        fwd_learning_stats=fwd_learning_stats,
        current_date_str=current_date_str,
        feedback=feedback,
        paper_horizon_legs=paper_horizon_legs,
        horizon_feedback_stats=horizon_feedback_stats,
        portfolio_greeks=portfolio_greeks,
        tech_bundle=tech_bundle,
        nifty_fut_val=nifty_fut_val,
        curr_nifty_oi=curr_nifty_oi,
        n_basis=n_basis,
        active_thresholds=active_thresholds,
        pre_market_audit=pre_market_audit,
        volatility_context=df.get("volatility_context"),
        macro_vix_regime=df.get("macro_vix_regime"),
    )

    _post_close_housekeeping(timestamp_str)


def _post_close_housekeeping(timestamp_str: str) -> None:
    """ENH-21 / ENH-22 / ENH-23: end-of-day work, run once after the 08:45 PM official-close interval.

    * archive the day's decision rows (copy only; deletes nothing);
    * score stock decisions whose 1/3/5-day horizon has arrived (ENH-24);
    * delete old decision rows ONLY if SUTRANA_DECISION_PRUNE_ENABLED is set (default: off);
    * optional report-folder purge (own opt-in variable);
    * log the LEARNING_STATE line.
    Never runs under --test, never raises (housekeeping must not fail an interval).
    """
    import mobile_desktop_runner as _mdr
    if "08:45" not in str(timestamp_str) or "--test" in sys.argv:
        return
    import holiday_calendar
    holiday_calendar.refresh_if_enabled()  # P10: opt-in, no-op by default, never raises
    try:  # P13: monthly sectoral-family scan; opt-in, advisory only
        import sector_family
        sector_family.family_if_due(_mdr.portfolio, log=_mdr.log_telemetry)
    except Exception as exc:  # noqa: BLE001
        _mdr.log_telemetry("SECTOR_FAMILY", f"skipped: {type(exc).__name__}", level="WARN")
    try:
        if os.getenv("SUTRANA_DECISION_PRUNE_ENABLED", "").strip().lower() in ("1", "true", "yes", "on"):
            keep = int(os.getenv("SUTRANA_DECISION_RETENTION_SESSIONS", "5") or 5)
            res = _mdr.portfolio.prune_stock_decision_matrix(keep_sessions=keep)
            _mdr.log_telemetry("DB_RETENTION", f"stock_decision_matrix pruned: {res}")
        else:
            res = _mdr.portfolio.archive_stock_decision_matrix()
            _mdr.log_telemetry("DB_ARCHIVE", f"stock_decision_matrix archived (rows kept in DB): {res}")
    except Exception as exc:  # noqa: BLE001 - housekeeping is best effort
        _mdr.log_telemetry("DB_ARCHIVE", f"decision-matrix archive/prune skipped: {exc}", level="WARN")
    try:
        import decision_outcomes
        _mdr.log_telemetry("OUTCOMES_SCORED", f"stock decision outcomes: {decision_outcomes.score_pending_outcomes(_mdr.portfolio)}")
    except Exception as exc:  # noqa: BLE001
        _mdr.log_telemetry("OUTCOMES_SCORED", f"outcome scoring skipped: {exc}", level="WARN")
    try:
        n = _mdr.prune_older_reports()
        if n:
            _mdr.log_telemetry("REPORT_RETENTION", f"Removed {n} expired report day-folder(s).")
    except Exception as exc:  # noqa: BLE001
        _mdr.log_telemetry("REPORT_RETENTION", f"report prune skipped: {exc}", level="WARN")
    try:
        import learning_state
        _mdr.log_telemetry("LEARNING_STATE", learning_state.format_line(learning_state.summarize(_mdr.portfolio)))
    except Exception as exc:  # noqa: BLE001
        _mdr.log_telemetry("LEARNING_STATE", f"unavailable ({exc})", level="WARN")
    try:  # P12: last, so the day's housekeeping writes are included
        import db_backup
        from ist_clock import now_ist
        res = db_backup.checkpoint_once_daily(_mdr.portfolio.db_path, now_ist().strftime("%Y-%m-%d"))
        if res and res[0]:
            _mdr.log_telemetry("WAL_CHECKPOINT", res[1])
        elif res:
            _mdr.log_telemetry("WAL_CHECKPOINT_BUSY", res[1], level="WARN")
    except Exception as exc:  # noqa: BLE001
        _mdr.log_telemetry("WAL_CHECKPOINT_BUSY", f"checkpoint skipped: {exc}", level="WARN")
