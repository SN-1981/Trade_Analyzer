"""SA-34 extracted seam: phase_forecasts_and_paper_horizons."""
import logging
import os
import sys
from typing import Any, Dict, List, Optional, Tuple

_logger = logging.getLogger("sutrana.runner")


def _run_phase_forecasts_and_paper_horizons(
    current_date_str: str,
    timestamp_str: str,
    interval_num: int,
    time_tag: str,
    latest_eval: Optional[Dict[str, Any]],
    mcp_data: Dict[str, Any],
    nifty_spot: float,
    banknifty_spot: float,
    nifty_fut_val: float,
    n_basis: float,
    heavyweights_confluence: Dict[str, Any],
    fut_buildup: Dict[str, Any],
    n_vwap_spread: float,
    snapshot_dict: Dict[str, Any],
    hist_closes: List[float],
    live_vix_val: Optional[float],
    is_trading_day: bool,
    feedback: Dict[str, Any],
    options_legs: List[Dict[str, Any]],
    forecast_engine: Any,
    feedback_loop: Any,
    data_is_stale: bool = False,
) -> Tuple[
    Optional[Dict[str, Any]],
    Optional[Dict[str, Any]],
    Optional[Dict[str, Any]],
    Optional[Dict[str, Any]],
    List[Dict[str, Any]],
    List[Dict[str, Any]],
    Dict[str, Any],
    List[Dict[str, Any]],
]:
    """V-28: Generate overnight forecast, multi-horizon strike analysis, and ENH-14 paper horizon tracking."""
    import mobile_desktop_runner as _mdr
    latest_forecast = None
    rolling_metrics = _mdr.portfolio.get_rolling_forecast_metrics(current_date_str)
    bias_offset = (float(latest_eval["new_bias_offset"]) if latest_eval and latest_eval.get("new_bias_offset") is not None else None)
    if bias_offset is None:
        bias_offset = float(rolling_metrics.get("current_bias_offset", 0.0)) if rolling_metrics else 0.0

    is_overnight_prod = ("08:45" in timestamp_str or "20:45" in timestamp_str) and ("--test" not in sys.argv)
    if is_overnight_prod or "--test" in sys.argv:
        if data_is_stale or not nifty_spot or float(nifty_spot) <= 0.0:
            latest_forecast = {
                "status": "WITHHELD_STALE_DATA",
                "withheld": True,
                "reason": "Live feed is stale or missing; overnight gap forecast withheld.",
            }
            _mdr.log_telemetry("FORECAST_WITHHELD", "Overnight forecast withheld: feed is stale or missing.", level="WARN")
        else:
            macro_shifts = {
                "us_10y_change_bp": float(mcp_data.get("us_10y_change_bp", 0.0) or 0.0),
                "brent_pct": float(mcp_data.get("brent_pct", 0.0) or 0.0),
                "dxy_pct": float(mcp_data.get("dxy_pct", 0.0) or 0.0),
            }
            gift_nifty_live = mcp_data.get("gift_nifty")
            if not gift_nifty_live:
                try:
                    from kite_mcp_server import query_nse_gift_nifty_mcp
                    gift_nifty_live = query_nse_gift_nifty_mcp(timeout=5)
                except Exception:
                    gift_nifty_live = None

            latest_forecast = forecast_engine.generate_overnight_gap_forecast(
                nifty_spot=nifty_spot,
                nifty_fut=nifty_fut_val,
                basis=n_basis,
                gift_nifty_price=gift_nifty_live,
                global_macro=macro_shifts,
                iv_skew=1.20,
                rolling_bias_offset=bias_offset,
                forecast_id=f"FCST_{current_date_str.replace('-', '')}_{time_tag}",
                heavyweights_confluence=heavyweights_confluence,
                futures_buildup=fut_buildup,
                vwap_spread_pct=n_vwap_spread,
                pcr_oi=snapshot_dict.get("pcr_oi", 1.05),
                close_series=hist_closes,
                india_vix=live_vix_val,
            )
            try:
                # ENH-23: guarded SHADOW regression (30+ pairs, ridge, out-of-sample check). Always returns a
                # dict with a status; nothing in the prediction path applies it.
                clean_pairs = _mdr.portfolio.get_clean_eval_pairs(limit=60)
                ols_cal = forecast_engine.estimate_coefficients_guarded(clean_pairs)
                latest_forecast["ols_calibration"] = ols_cal
            except (ValueError, TypeError, KeyError) as _e:
                _logger.debug("OLS calibration skipped: %s", _e)

            if is_overnight_prod:
                try:
                    _mdr.portfolio.record_forecast(latest_forecast)
                    _mdr.log_telemetry("FORECAST_GENERATED", f"Generated forecast: {latest_forecast['directional_bias']} ({latest_forecast['predicted_gap_pts']:+.2f} pts | Confidence: {latest_forecast['confidence_score']}%)")
                except Exception as _fge:
                    _mdr.log_telemetry("FORECAST_GEN_WARN", f"record_forecast notice: {_fge}", level="WARN")

    fwd_strikes_analysis = None
    fwd_learning_stats = None
    _fresh_horizon_quotes: Dict[str, float] = {}
    try:
        due_fwd = _mdr.portfolio.evaluate_due_forward_strike_forecasts(current_date_str, nifty_spot)
        for _df in due_fwd:
            _mdr.log_telemetry(
                "FWD_STRIKE_EVAL",
                f"Evaluated {_df['horizon_label']} ({_df['target_expiry']}): Contained={_df['contained']} | Net={_df['realized_net_pts']:+.2f} pts"
            )
        fwd_learning_stats = _mdr.portfolio.get_forward_strike_learning_stats()
        is_fwd_milestone = any(m in timestamp_str for m in ("09:15", "09:20", "15:30", "16:30", "20:45", "03:30", "04:30", "08:45")) or interval_num in (1, 24, 25) or ("--test" in sys.argv)
        _paper_enabled = os.getenv("ENABLE_PAPER_HORIZON_TRACKING", "true").lower() in ("true", "1", "yes")
        _existing_paper_open = _mdr.portfolio.get_paper_horizon_legs(status="PAPER_OPEN") if _paper_enabled else []
        _needs_paper_bootstrap = _paper_enabled and (not _existing_paper_open) and ("--test" not in sys.argv)
        if (is_fwd_milestone or _needs_paper_bootstrap) and (is_trading_day or "--test" in sys.argv):
            from kite_mcp_server import fetch_forward_horizon_chains
            _horizons = fetch_forward_horizon_chains(nifty_spot, ref_date=_mdr.get_ist_now().date(), timeout=15, underlying="NIFTY")
            if _horizons:
                _cycle_h = float((latest_forecast or {}).get("hurst_exponent") or (feedback.get("cycle_regime") or {}).get("hurst_exponent") or 0.5)
                _daily_sig = float((latest_forecast or {}).get("daily_sigma") or 0.008)
                fwd_strikes_analysis = forecast_engine.build_forward_horizon_analysis(
                    spot_price=nifty_spot,
                    horizons_data=_horizons,
                    hurst_h=_cycle_h,
                    daily_sigma=_daily_sig,
                    safety_multiplier=float(fwd_learning_stats.get("safety_multiplier", 1.0)),
                    india_vix=live_vix_val,
                    underlying="NIFTY",
                )
                fwd_strikes_analysis["horizons_raw"] = _horizons
                for _hl, _ho in _horizons.items():
                    for _hr in (_ho.get("chain") or []):
                        if isinstance(_hr, dict) and _hr.get("instrument") and float(_hr.get("ltp") or 0) > 0:
                            _fresh_horizon_quotes[str(_hr["instrument"])] = float(_hr["ltp"])
                if "--test" not in sys.argv:
                    for _sf in fwd_strikes_analysis.get("strike_forecasts", []):
                        _mdr.portfolio.record_forward_strike_forecast({
                            "created_date": current_date_str,
                            **_sf,
                        })
                fwd_learning_stats = _mdr.portfolio.get_forward_strike_learning_stats()
                _mdr.log_telemetry(
                    "FWD_STRIKE_FORECAST",
                    f"Generated {len(fwd_strikes_analysis.get('strike_forecasts', []))} forward strike horizons & "
                    f"{len(fwd_strikes_analysis.get('far_walls', []))} M2/M3 institutional walls (Mult: {fwd_learning_stats.get('safety_multiplier', 1.0):.2f}x)"
                )
                if _paper_enabled:
                    _h_map = {"WK1_NEXT": "W1", "M1_MONTHLY": "M1", "M2_FAR": "M2"}
                    for _sf in fwd_strikes_analysis.get("strike_forecasts", []):
                        _ptag = _h_map.get(str(_sf.get("horizon_label", "")).upper())
                        if _ptag:
                            _mdr.portfolio.open_paper_horizon_strangle(
                                underlying="NIFTY",
                                horizon_tag=_ptag,
                                expiry_date=str(_sf.get("target_expiry", ""))[:10],
                                ce_strike=float(_sf.get("ce_strike", 0.0)),
                                ce_prem=float(_sf.get("ce_entry_prem", 0.0)),
                                pe_strike=float(_sf.get("pe_strike", 0.0)),
                                pe_prem=float(_sf.get("pe_entry_prem", 0.0)),
                                ce_inst=str(_sf.get("ce_instrument") or ""),
                                pe_inst=str(_sf.get("pe_instrument") or ""),
                                now_str=_mdr.get_ist_now().strftime("%Y-%m-%d %H:%M:%S"),
                            )
            if _paper_enabled:
                try:
                    _bn_horizons = fetch_forward_horizon_chains(banknifty_spot, ref_date=_mdr.get_ist_now().date(), timeout=15, underlying="BANKNIFTY")
                    if _bn_horizons:
                        _bn_fwd = forecast_engine.build_forward_horizon_analysis(
                            spot_price=banknifty_spot,
                            horizons_data=_bn_horizons,
                            hurst_h=float((latest_forecast or {}).get("hurst_exponent") or 0.5),
                            daily_sigma=0.010,
                            safety_multiplier=float(fwd_learning_stats.get("safety_multiplier", 1.0)),
                            india_vix=live_vix_val,
                            underlying="BANKNIFTY",
                        )
                        for _hl, _ho in _bn_horizons.items():
                            for _hr in (_ho.get("chain") or []):
                                if isinstance(_hr, dict) and _hr.get("instrument") and float(_hr.get("ltp") or 0) > 0:
                                    _fresh_horizon_quotes[str(_hr["instrument"])] = float(_hr["ltp"])
                        for _sf in _bn_fwd.get("strike_forecasts", []):
                            if str(_sf.get("horizon_label", "")).upper() == "M2_FAR":
                                _mdr.portfolio.open_paper_horizon_strangle(
                                    underlying="BANKNIFTY",
                                    horizon_tag="M2",
                                    expiry_date=str(_sf.get("target_expiry", ""))[:10],
                                    ce_strike=float(_sf.get("ce_strike", 0.0)),
                                    ce_prem=float(_sf.get("ce_entry_prem", 0.0)),
                                    pe_strike=float(_sf.get("pe_strike", 0.0)),
                                    pe_prem=float(_sf.get("pe_entry_prem", 0.0)),
                                    ce_inst=str(_sf.get("ce_instrument") or ""),
                                    pe_inst=str(_sf.get("pe_instrument") or ""),
                                    now_str=_mdr.get_ist_now().strftime("%Y-%m-%d %H:%M:%S"),
                                )
                except Exception as _bnfe:
                    _mdr.log_telemetry("BN_FWD_STRIKE_WARN", f"Bank Nifty forward chain notice: {_bnfe}", level="WARN")
    except Exception as _fwde:
        _mdr.log_telemetry("FWD_STRIKE_WARN", f"Forward strike analysis notice: {_fwde}", level="WARN")

    paper_horizon_legs: List[Dict[str, Any]] = []
    horizon_feedback_stats: List[Dict[str, Any]] = []
    horizon_fb_eval: Dict[str, Any] = {}
    if os.getenv("ENABLE_PAPER_HORIZON_TRACKING", "true").lower() in ("true", "1", "yes"):
        try:
            _paper_quotes: Dict[str, float] = dict(_fresh_horizon_quotes)
            for _pk, _pv in (mcp_data.get("paper_quotes") or {}).items():
                if float(_pv or 0) > 0:
                    _paper_quotes[str(_pk)] = float(_pv)
            for _row in (mcp_data.get("option_chain") or []) + (mcp_data.get("banknifty_option_chain") or []):
                if isinstance(_row, dict) and _row.get("instrument") and float(_row.get("ltp") or 0) > 0:
                    _paper_quotes[str(_row["instrument"])] = float(_row["ltp"])
            _closed_paper = _mdr.portfolio.mark_and_manage_paper_horizon_legs(
                quotes_by_inst=_paper_quotes,
                spot_map={"NIFTY": nifty_spot, "BANKNIFTY": banknifty_spot},
                now_str=_mdr.get_ist_now().strftime("%Y-%m-%d %H:%M:%S"),
            )
            for _cp_leg in _closed_paper:
                _mdr.log_telemetry("PAPER_HORIZON_EXIT", f"Closed {_cp_leg['name']} ({_cp_leg['exit_reason']})", level="INFO")
            paper_horizon_legs = _mdr.portfolio.get_paper_horizon_legs(status="PAPER_OPEN")
            horizon_feedback_stats = _mdr.portfolio.get_horizon_feedback_stats()
            _comp_sc = float(((feedback.get("composite_regime") or {}).get("composite_score")) or 0.0)
            horizon_fb_eval = feedback_loop.evaluate_horizon_feedback(
                paper_legs=paper_horizon_legs,
                active_legs=options_legs,
                horizon_stats=horizon_feedback_stats,
                vix_val=live_vix_val,
                composite_score=_comp_sc,
                spot_map={"NIFTY": nifty_spot, "BANKNIFTY": banknifty_spot},
            )
            horizon_feedback_stats = _mdr.portfolio.get_horizon_feedback_stats()
            # ENH-16 WP-G (B2 wiring, 2026-12-10): fixed-baseline comparison per horizon.
            # Baseline = mean expectancy across horizons with n>=1 (honest proxy until a
            # true fixed-delta baseline book exists); stored on the feedback eval dict.
            try:
                _cmp_rows = feedback_loop.compare_horizon_vs_baseline(
                    [
                        {
                            "horizon_tag": str(s.get("horizon_tag", "")),
                            "underlying": str(s.get("underlying", "NIFTY")),
                            "sample_count": int(s.get("sample_count") or 0),
                            "expectancy_inr": float(s.get("expectancy_inr") or 0.0),
                        }
                        for s in (horizon_feedback_stats or [])
                    ],
                    baseline_expectancy_inr=(
                        sum(float(s.get("expectancy_inr") or 0.0) for s in (horizon_feedback_stats or []))
                        / max(1, len(horizon_feedback_stats or []))
                    ),
                )
                horizon_fb_eval["baseline_comparison"] = _cmp_rows
                for _cr in _cmp_rows:
                    if _cr.get("beats_baseline"):
                        _mdr.log_telemetry(
                            "HORIZON_BASELINE_BEAT",
                            f"{_cr.get('underlying')}:{_cr.get('horizon_tag')} expectancy beats baseline by "
                            f"₹{_cr.get('excess_expectancy_inr', 0.0):+,.2f} (n={_cr.get('sample_count')})",
                        )
            except Exception as _cmp_exc:
                _logger.debug("WP-G baseline comparison skipped: %s", _cmp_exc)
            for _psig in horizon_fb_eval.get("promotion_signals", []):
                _mdr.log_telemetry("HORIZON_PROMOTION_READY", _psig["reason"], level="WARN")
                if os.getenv("ENABLE_AUTO_PROMOTION", "false").lower() in ("true", "1", "yes") and "--test" not in sys.argv:
                    _raw_cap = os.getenv("TOTAL_FNO_CAPITAL_CAP", "").strip()
                    if _raw_cap:
                        _prom = _mdr.portfolio.promote_paper_horizon_to_active(
                            _psig["horizon_tag"], _psig["underlying"],
                            live_quote_map=_paper_quotes, capital_cap=float(_raw_cap),
                        )
                        if _prom:
                            options_legs = _mdr.portfolio.get_options_legs()
                            _mdr.log_telemetry("HORIZON_PROMOTED_ACTIVE", f"Graduated {len(_prom)} PAPER leg(s) on {_psig['underlying']} {_psig['horizon_tag']} to ACTIVE.", level="SUCCESS")
        except Exception as _phe:
            _mdr.log_telemetry("PAPER_HORIZON_WARN", f"Paper horizon tracking notice: {_phe}", level="WARN")

    # E-07: Multi-horizon coherence (W0 vs W1/M1/M2). Compare latest forecast bias
    # against per-horizon PCR skew; warn on contradictions.
    multi_horizon_result = forecast_engine.check_multi_horizon_coherence(latest_forecast, fwd_strikes_analysis)
    if multi_horizon_result.get("warning"):
        _mdr.log_telemetry("MULTI_HORIZON_CONFLICT", multi_horizon_result["warning"], level="WARN")
    if isinstance(fwd_strikes_analysis, dict):
        fwd_strikes_analysis["multi_horizon_coherence"] = multi_horizon_result

    return latest_forecast, rolling_metrics, fwd_strikes_analysis, fwd_learning_stats, paper_horizon_legs, horizon_feedback_stats, horizon_fb_eval, options_legs
