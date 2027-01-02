"""SA-34 extracted seam: phase_render_and_dispatch."""
import json
import logging
import os
import sys
from typing import Any, Dict, List, Optional

from trading_automation_engine import CanonicalReportAssembler

_logger = logging.getLogger("sutrana.runner")



# ENH-20: tripwire for the snapshot-chain regression (steady state is ~0.1 MiB).
CURRENT_INTERVAL_MAX_BYTES = int(os.getenv("SUTRANA_CURRENT_INTERVAL_MAX_BYTES", str(2 * 1024 * 1024)) or 2 * 1024 * 1024)


def _snapshot_for_embedding(prev: Any) -> Optional[Dict[str, Any]]:
    """Depth-1 copy of the previous interval snapshot: everything except its own ``prev_kpis``.

    Returns None for anything that is not a non-empty dict. Never mutates ``prev``.
    """
    if not isinstance(prev, dict) or not prev:
        return None
    return {k: v for k, v in prev.items() if k != "prev_kpis"}

def _session_learning_kpis(timestamp_str: str, interval_num: int, nifty_spot: float,
                           stock_decisions: List[Dict[str, Any]], feedback: Dict[str, Any],
                           current_date_str: str, data_is_stale: bool) -> Dict[str, Any]:
    """Display-only learning KPIs for this interval. Each part fails soft on its own."""
    import mobile_desktop_runner as _mdr
    out: Dict[str, Any] = {}
    try:
        import learning_state
        state = learning_state.summarize(_mdr.portfolio)
        out["learning_state"] = {"line": learning_state.format_brief_line(state), "ok": bool(state.get("ok"))}
        _mdr.log_telemetry("LEARNING_STATE", learning_state.format_line(state), level="DEBUG")
    except Exception as exc:  # noqa: BLE001
        out["learning_state"] = {"line": "learning state unavailable", "ok": False}
        _logger.debug("learning state skipped: %s", exc)
    try:
        if os.getenv("SUTRANA_INTERIM_SCORING", "on").strip().lower() not in ("0", "false", "no", "off"):
            import decision_outcomes
            now = _mdr.get_ist_now()
            now_str = now.strftime("%Y-%m-%d %H:%M:%S")
            spots = {d["ticker"]: d.get("current_spot") for d in (stock_decisions or [])
                     if d.get("ticker") and not data_is_stale
                     and _mdr.portfolio._spot_freshness(d.get("spot_updated_at"), now_str)[1] == 1}
            snap = decision_outcomes.interim_snapshot(_mdr.portfolio, spots, as_of=now.date(),
                                                      current_interval_id=interval_num)
            if snap.get("ok"):
                out["interim_directives"] = snap
            else:
                _logger.debug("interim scoring skipped: %s", snap.get("error"))
    except Exception as exc:  # noqa: BLE001
        _logger.debug("interim scoring skipped: %s", exc)
    try:
        import intraday_hits
        regime = (feedback or {}).get("composite_regime") or {}
        if regime:
            dry = "--test" in sys.argv or "--dry-run" in sys.argv
            acc = intraday_hits.update(
                _mdr.STATE_DIR, _mdr.get_ist_now(), interval_num, timestamp_str, regime.get("regime"),
                regime.get("composite_score", 0.0), nifty_spot, data_is_stale=data_is_stale, write=not dry)
            changed = acc.pop("changed")
            out["intraday_accuracy"] = acc
            if changed:
                _mdr.log_telemetry("INTRADAY_ACCURACY",
                                   f"hits={acc['hits']}/{acc['graded']} streak={acc['streak']} ({current_date_str})")
    except Exception as exc:  # noqa: BLE001
        _logger.debug("intraday hit-rate skipped: %s", exc)
    return out


def _llm_track_record(nifty_spot: float, data_is_stale: bool) -> Optional[str]:
    """P8: grade the previous desk call against this reading, then return the scored record. Fail-soft."""
    import mobile_desktop_runner as _mdr
    try:
        import llm_self_scoring
        now = _mdr.get_ist_now()
        dry = "--test" in sys.argv or "--dry-run" in sys.argv
        outcome = llm_self_scoring.grade_pending(_mdr.STATE_DIR, now, nifty_spot, data_is_stale, write=not dry)
        if outcome:
            today = llm_self_scoring.today_summary(_mdr.STATE_DIR, now) or {}
            _mdr.log_telemetry("LLM_TRACK_RECORD", f"last={outcome} hits={today.get('hits')}/{today.get('graded')}")
        return llm_self_scoring.track_record(_mdr.STATE_DIR, now)
    except Exception as exc:  # noqa: BLE001
        _logger.debug("llm grading skipped: %s", exc)
        return None


def _llm_journal(analyst: Any, timestamp_str: str, interval_num: int, nifty_spot: float,
                 data_is_stale: bool) -> Optional[Dict[str, Any]]:
    """P8: journal this interval's real LLM call; returns today's record for the brief. Fail-soft."""
    import mobile_desktop_runner as _mdr
    try:
        import llm_self_scoring
        now = _mdr.get_ist_now()
        dry = "--test" in sys.argv or "--dry-run" in sys.argv
        content = getattr(analyst, "last_call_content", None)
        recorded = llm_self_scoring.record_call(
            _mdr.STATE_DIR, now, timestamp_str, interval_num, getattr(analyst, "last_model_used", None),
            content, nifty_spot, data_is_stale, write=not dry,
            rules=getattr(analyst, "last_calibration_rules", []) or [])
        rules = list(getattr(analyst, "last_calibration_rules", []) or [])
        if recorded and llm_self_scoring.rules_changed(_mdr.STATE_DIR, now, rules):
            _mdr.log_telemetry("LLM_CALIBRATION", f"rules in force: {', '.join(rules) or 'none'}")
        return llm_self_scoring.today_summary(_mdr.STATE_DIR, now)
    except Exception as exc:  # noqa: BLE001
        _logger.debug("llm journal skipped: %s", exc)
        return None


def _is_trading_day(day) -> bool:
    import mobile_desktop_runner as _mdr
    return bool(_mdr.evaluate_market_calendar(day)[0])


def _attach_sector_breadth(feedback: Dict[str, Any]) -> None:
    """P9: display-only sector breadth beside the composite regime. Adds nothing when switched off."""
    import mobile_desktop_runner as _mdr
    try:
        import sector_breadth
        import sector_map
        if not sector_map.enabled():
            return
        breadth = sector_breadth.snapshot(_mdr.portfolio, now=_mdr.get_ist_now(), is_trading_day=_is_trading_day)
        score = (feedback.get("composite_regime") or {}).get("composite_score")
        # Never set an old close against today's score.
        diverged = bool(breadth.get("current")) and sector_breadth.divergence(score, breadth)
        breadth.pop("returns", None)
        feedback["sector_breadth"] = breadth
        feedback["sector_breadth_divergence"] = diverged
        dry = "--test" in sys.argv or "--dry-run" in sys.argv
        sector_breadth.log_on_change(_mdr.portfolio, breadth, diverged, _mdr.log_telemetry, write=not dry)
    except Exception as exc:  # noqa: BLE001
        feedback["sector_breadth"] = {"ok": False}
        _logger.debug("sector breadth skipped: %s", exc)


def _run_phase_render_and_dispatch(
    timestamp_str: str,
    interval_num: int,
    nifty_spot: float,
    banknifty_spot: float,
    options_legs: List[Dict[str, Any]],
    heavyweights: List[Dict[str, Any]],
    swing_assets: List[Dict[str, Any]],
    macro: Dict[str, Any],
    base_push_note: str,
    data_source_label: str,
    data_is_stale: bool,
    feedback_md: str,
    nifty_ohlc: Dict[str, Any],
    banknifty_ohlc: Dict[str, Any],
    snapshot_dict: Dict[str, Any],
    latest_forecast: Optional[Dict[str, Any]],
    latest_eval: Optional[Dict[str, Any]],
    rolling_metrics: Optional[Dict[str, Any]],
    stock_decisions: List[Dict[str, Any]],
    fwd_strikes_analysis: Optional[Dict[str, Any]],
    fwd_learning_stats: Optional[Dict[str, Any]],
    current_date_str: str,
    feedback: Dict[str, Any],
    paper_horizon_legs: List[Dict[str, Any]],
    horizon_feedback_stats: List[Dict[str, Any]],
    portfolio_greeks: Dict[str, Any],
    tech_bundle: Dict[str, Any],
    nifty_fut_val: float,
    curr_nifty_oi: float,
    n_basis: float,
    active_thresholds: Dict[str, Any],
    pre_market_audit: Optional[Dict[str, Any]],
    volatility_context: Optional[Dict[str, Any]] = None,
    macro_vix_regime: Optional[Dict[str, Any]] = None,
) -> None:
    """V-28: Assemble report (with H9 push-size retry), synthesize LLM commentary, write MD/JSON/HTML, and distribute alerts."""
    import mobile_desktop_runner as _mdr
    from forecast_engine import ForecastEngine
    # E4 (catalog, 2026-12-11): WP-C real-data distribution walk-forward at the
    # 20:45 overnight milestone over daily_market_snapshot closes/VIX. Cheap
    # (~250 rows); feeds the governance scorecard honestly (champion only if
    # >=250 OOS + CI<0 + coverage 90±3 — learning stays off until earned).
    _dist_wf = None
    if "08:45" in str(timestamp_str):
        try:
            _closes_wf, _vix_wf, _dropped_wf = _mdr.portfolio.get_daily_close_vix_series()
            _dist_wf = ForecastEngine.run_distribution_walkforward(_closes_wf, _vix_wf)
            _mdr.log_telemetry(
                "DIST_WALKFORWARD",
                f"n_rows={_dist_wf.get('n_rows')} n_oos={_dist_wf.get('n_oos')} "
                f"outcome={_dist_wf.get('outcome')} champion={_dist_wf.get('champion')} "
                f"(dropped_invalid={_dropped_wf})",
            )
        except Exception as _wf_exc:
            _logger.debug("WP-C walk-forward skipped: %s", _wf_exc)
            _dist_wf = None
    _gov_sc = ForecastEngine.build_governance_scorecard(
        dist_backtest=_dist_wf, horizon_stats=horizon_feedback_stats
    )
    _settlement_ctx = None
    try:
        from exchange_specs import is_valid_expiry as _is_exp_sm, normalize_underlying as _norm_und_sm
        _seen_sm = {}
        for _leg in (options_legs or []):
            _exp_d = str(_leg.get("expiry_date") or "")[:10]
            if _exp_d and _exp_d <= str(current_date_str)[:10]:
                _und = _norm_und_sm(_leg.get("underlying") or ("BANKNIFTY" if "BANK" in str(_leg.get("name", "")).upper() else "NIFTY"))
                if (_und, _exp_d) not in _seen_sm:
                    _seen_sm[(_und, _exp_d)] = _mdr.portfolio.get_expiry_settlement_status(_exp_d, _und)
        if _seen_sm:
            _settlement_ctx = {"underlyings": list(_seen_sm.values()), "vwap_estimates": {}}
    except (ImportError, OSError, ValueError, TypeError):
        _settlement_ctx = None
    # P5 5.2: exit ages are needed by the push line, so learning KPIs are read before assembly.
    import exit_aging as _exit_aging
    learning_kpis = _session_learning_kpis(
        timestamp_str, interval_num, nifty_spot, stock_decisions, feedback, current_date_str, data_is_stale)
    aging = _exit_aging.update(
        stock_decisions, learning_kpis.get("interim_directives"), str(current_date_str)[:10],
        write=not (data_is_stale or nifty_spot <= 0 or "--test" in sys.argv or "--dry-run" in sys.argv))
    try:
        report_md, push_alert = CanonicalReportAssembler.assemble_report(
            timestamp_str=timestamp_str,
            interval_num=interval_num,
            nifty_spot=nifty_spot,
            banknifty_spot=banknifty_spot,
            options_legs=options_legs,
            heavyweights=heavyweights,
            swing_assets=swing_assets,
            macro_indicators=macro,
            push_summary_note=base_push_note,
            data_source_label=data_source_label,
            feedback_markdown=feedback_md,
            nifty_ohlc=nifty_ohlc,
            banknifty_ohlc=banknifty_ohlc,
            derivatives_snapshot=snapshot_dict,
            forecast_data=latest_forecast,
            forecast_eval=latest_eval,
            rolling_forecast_metrics=rolling_metrics,
            stock_decisions=stock_decisions,
            forward_strikes_data=fwd_strikes_analysis,
            forward_learning_stats=fwd_learning_stats,
            realized_swings=_mdr.portfolio.get_realized_swing_trades(current_date_str),
            feedback=feedback,
            paper_horizon_legs=paper_horizon_legs,
            horizon_feedback_stats=horizon_feedback_stats,
            data_health_slos=_mdr.portfolio.compute_data_health_slos(current_date_str),
            volatility_context=volatility_context,
            governance_scorecard=_gov_sc,
            settlement_context=_settlement_ctx,
            exit_aging=aging,
        )
    except AssertionError as _ae:
        _mdr.log_telemetry("PUSH_SIZE_WARN", f"assemble_report AssertionError (push payload too large): {_ae}. Retrying with truncated note.", level="WARN")
        short_note = base_push_note[:80]
        try:
            report_md, push_alert = CanonicalReportAssembler.assemble_report(
                timestamp_str=timestamp_str,
                interval_num=interval_num,
                nifty_spot=nifty_spot,
                banknifty_spot=banknifty_spot,
                options_legs=options_legs,
                heavyweights=heavyweights,
                swing_assets=swing_assets,
                macro_indicators=macro,
                push_summary_note=short_note,
                data_source_label=data_source_label,
                feedback_markdown=feedback_md,
                nifty_ohlc=nifty_ohlc,
                banknifty_ohlc=banknifty_ohlc,
                derivatives_snapshot=snapshot_dict,
                forecast_data=latest_forecast,
                forecast_eval=latest_eval,
                rolling_forecast_metrics=rolling_metrics,
                stock_decisions=stock_decisions,
                forward_strikes_data=fwd_strikes_analysis,
                forward_learning_stats=fwd_learning_stats,
                realized_swings=_mdr.portfolio.get_realized_swing_trades(current_date_str),
                exit_aging=aging
            )
        except AssertionError as _ae2:
            _mdr.log_telemetry("PUSH_SIZE_WARN", f"Second assemble_report attempt also failed: {_ae2}. Using minimal note.", level="ERROR")
            report_md, push_alert = CanonicalReportAssembler.assemble_report(
                timestamp_str=timestamp_str,
                interval_num=interval_num,
                nifty_spot=nifty_spot,
                banknifty_spot=banknifty_spot,
                options_legs=options_legs,
                heavyweights=heavyweights,
                swing_assets=swing_assets,
                macro_indicators=macro,
                push_summary_note="OK",
                data_source_label=data_source_label,
                feedback_markdown=feedback_md,
                nifty_ohlc=nifty_ohlc,
                banknifty_ohlc=banknifty_ohlc,
                derivatives_snapshot=snapshot_dict,
                forecast_data=latest_forecast,
                forecast_eval=latest_eval,
                rolling_forecast_metrics=rolling_metrics,
                stock_decisions=stock_decisions,
                forward_strikes_data=fwd_strikes_analysis,
                forward_learning_stats=fwd_learning_stats,
                realized_swings=_mdr.portfolio.get_realized_swing_trades(current_date_str),
                exit_aging=aging
            )

    _, opt_sum = CanonicalReportAssembler.build_options_matrix_table(options_legs)
    _, swing_sum = CanonicalReportAssembler.build_swing_stcg_table(swing_assets)
    _, heavy_sum = CanonicalReportAssembler.build_heavyweights_table(heavyweights)

    n_g = CanonicalReportAssembler.format_index_gap_strings(nifty_spot, nifty_ohlc)
    n_open = n_g["open_val"]
    n_move_open_pts, n_move_open_pct = n_g["open_diff"], n_g["open_diff_pct"]
    n_change_str, n_open_str = n_g["change_str"], n_g["open_str"]

    bn_g = CanonicalReportAssembler.format_index_gap_strings(banknifty_spot, banknifty_ohlc)
    bn_open = bn_g["open_val"]
    bn_move_open_pts, bn_move_open_pct = bn_g["open_diff"], bn_g["open_diff_pct"]
    bn_change_str, bn_open_str = bn_g["change_str"], bn_g["open_str"]

    opt_net_delta = portfolio_greeks.get("net_delta", 0.0) if portfolio_greeks else 0.0
    opt_daily_theta = portfolio_greeks.get("total_theta_daily_inr", 0.0) if portfolio_greeks else 0.0
    tot_realized_net = opt_sum.get("total_realized_net", 0.0)
    # SA-03: cumulative/MTD realized ledger alongside the session figure.
    try:
        _real_summary = _mdr.portfolio.get_realized_options_summary(session_date=current_date_str)
    except Exception:
        _real_summary = {}
    options_detail_str = f"Net Δ: {opt_net_delta:+.1f} shs | Θ: +₹{opt_daily_theta:,.0f}/day | Realized: ₹{tot_realized_net:,.0f} | MTD: ₹{_real_summary.get('mtd_realized_net', 0.0):,.0f} | Cum: ₹{_real_summary.get('cumulative_realized_net', 0.0):,.0f}"

    sw_adv = sum(1 for s in swing_assets if float(s.get("current_spot", 0)) >= float(s.get("callout_price", s.get("entry_price", 0))))
    sw_dec = len(swing_assets) - sw_adv
    top_sw = "None"
    top_gain = -999.0
    for s in swing_assets:
        sp = float(s.get("current_spot", 0))
        ep = float(s.get("callout_price", s.get("entry_price", sp)))
        if ep > 0:
            g = ((sp - ep) / ep) * 100.0
            if g > top_gain:
                top_gain = g
                top_sw = f"{s.get('ticker', '')} ({g:+.1f}%)"
    swings_detail_str = f"Breadth: {sw_adv}🟢 {sw_dec}🔴 | Top: {top_sw}"

    interval_kpis = {
        "timestamp": timestamp_str,
        "interval_num": interval_num,
        "session_date": _mdr.get_ist_now().strftime("%A, %d-%B-%Y"),
        "nifty_spot": nifty_spot,
        "nifty_open": n_open,
        "nifty_change": n_change_str,
        "nifty_open_change": n_open_str,
        "nifty_open_diff_pts": n_move_open_pts,
        "nifty_open_diff_pct": n_move_open_pct,
        "banknifty_spot": banknifty_spot,
        "banknifty_open": bn_open,
        "banknifty_change": bn_change_str,
        "banknifty_open_change": bn_open_str,
        "banknifty_open_diff_pts": bn_move_open_pts,
        "banknifty_open_diff_pct": bn_move_open_pct,
        "data_source": data_source_label,
        "data_is_stale": data_is_stale,
        "push_alert": push_alert,
        "options_net": opt_sum.get("total_net", 0.0),
        "options_gross": opt_sum.get("total_gross", 0.0),
        # SA-03: session-scoped keys unchanged; cumulative/MTD are additive.
        "realized_session_net": _real_summary.get("total_realized_net", 0.0),
        "realized_mtd_net": _real_summary.get("mtd_realized_net", 0.0),
        "realized_cumulative_net": _real_summary.get("cumulative_realized_net", 0.0),
        "realized_cumulative_trades": _real_summary.get("cumulative_trade_count", 0),
        "realized_swings": _mdr.portfolio.get_realized_swing_trades(current_date_str),
        "options_tax": opt_sum.get("total_tax", 0.0),
        # Open + booked F&O for the session, as printed in the full report.
        "options_combined_gross": opt_sum.get("combined_fno_gross", 0.0),
        "options_combined_tax": opt_sum.get("combined_fno_tax", 0.0),
        "options_combined_net": opt_sum.get("combined_fno_net", 0.0),
        "realized_fno_net": opt_sum.get("total_realized_net", 0.0),
        "realized_options_trades": _mdr.portfolio.get_realized_options_trades(current_date_str),
        "options_roi": f"{opt_sum.get('net_roi_pct', 0.0):+.2f}%",
        "options_detail": options_detail_str,
        "swings_net": swing_sum.get("total_net", 0.0),
        "swings_gross": swing_sum.get("total_gross", 0.0),
        "swings_tax": swing_sum.get("total_tax", 0.0),
        "swings_capital": swing_sum.get("total_capital", 0.0),
        "swings_roi": f"{swing_sum.get('net_roi_pct', 0.0):+.2f}%",
        "swings_detail": swings_detail_str,
        "heavyweights_net": heavy_sum.get("total_net", 0.0),
        "heavyweights_gross": heavy_sum.get("total_gross", 0.0),
        "heavyweights_tax": heavy_sum.get("total_tax", 0.0),
        "heavyweights_capital": heavy_sum.get("total_capital", 0.0),
        "heavyweights_roi": f"{heavy_sum.get('net_roi_pct', 0.0):+.2f}%",
        "portfolio_total_net": round(opt_sum.get("total_net", 0.0) + swing_sum.get("total_net", 0.0) + heavy_sum.get("total_net", 0.0), 2),
        "portfolio_total_capital": round(opt_sum.get("total_margin", 0.0) + swing_sum.get("total_capital", 0.0) + heavy_sum.get("total_capital", 0.0), 2),
        "heavyweights": heavyweights,
        "options_legs": options_legs,
        "swing_assets": swing_assets,
        "inter_interval_feedback": feedback,
        # E2 (2026-12-10): WP-B volatility context as structured JSON for the
        # one-minute view / dashboard (was markdown-only).
        "volatility_context": volatility_context or {},
        "macro_vix_regime": macro_vix_regime or {},
        # E6 (catalog, 2026-12-11): chain_summary history context, surfaced
        # only at the 16:30 milestone (avoid interval noise). {} otherwise.
        "chain_history_context": (
            _mdr.portfolio.compute_chain_history_context(current_date_str)
            if "16:30" in str(timestamp_str) else {}
        ),
        "distribution_walkforward": _dist_wf or {},
        "technical_indicators": tech_bundle,
        "options_greeks": portfolio_greeks,
        "derivatives_snapshot": snapshot_dict,
        "nifty_fut": nifty_fut_val,
        "nifty_fut_oi": curr_nifty_oi,
        "nifty_basis": n_basis,
        "adaptive_thresholds": active_thresholds,
        "stock_decisions": stock_decisions,
        "forecast_data": latest_forecast,
        "forecast_evaluation": latest_eval,
        "rolling_forecast_metrics": rolling_metrics,
        "pre_market_audit": pre_market_audit,
        "paper_horizon_book": paper_horizon_legs,
        "horizon_feedback_stats": horizon_feedback_stats,
        "updated_at": _mdr.get_ist_now().strftime("%Y-%m-%d %H:%M:%S")
    }
    interval_kpis.update(learning_kpis)
    if "sector_breadth" in (feedback or {}):
        interval_kpis["sector_breadth"] = feedback["sector_breadth"]
    interval_kpis["exit_aging"] = aging
    # Load previous interval KPIs for hero delta bar (ENH-02) and the
    # SA-06 since-previous-interval line.
    # ENH-20: embed depth 1 only. The previous snapshot carries its own prev_kpis,
    # so embedding it whole nested one more generation every interval (117 deep,
    # 99% of a 27 MiB file). Every consumer reads prev_kpis[<scalar>] only.
    prev_kpis_raw = None
    try:
        with open("current_interval.json", "r", encoding="utf-8") as f:
            prev_kpis_raw = json.load(f)
    except (OSError, ValueError):
        prev_kpis_raw = None
    prev_kpis = _snapshot_for_embedding(prev_kpis_raw)
    analyst = _mdr.LLMMarketAnalyst(logger=_mdr.log_telemetry)
    _record = _llm_track_record(nifty_spot, data_is_stale)
    llm_commentary = analyst.synthesize_interval(
        report_md,
        timestamp_str,
        feedback_summary=feedback.get("summary"),
        kpis=dict(interval_kpis, prev_kpis=prev_kpis) if prev_kpis else interval_kpis,
        **({"track_record": _record} if _record else {}),
    )
    _desk_record = _llm_journal(analyst, timestamp_str, interval_num, nifty_spot, data_is_stale)
    if _desk_record:
        interval_kpis["llm_track_record"] = _desk_record
    if getattr(analyst, "last_calibration_warning", ""):
        interval_kpis["llm_calibration_warning"] = analyst.last_calibration_warning
    report_md = report_md + llm_commentary

    daily_dir = _mdr.get_or_create_daily_output_dir()
    time_tag = _mdr.get_24h_time_tag(timestamp_str)
    out_md = os.path.join(daily_dir, f"interval_{time_tag}.md")
    out_html = os.path.join(daily_dir, f"interval_{time_tag}.html")
    out_json = os.path.join(daily_dir, f"interval_{time_tag}.json")

    with open(out_md, "w", encoding="utf-8") as f:
        f.write(report_md)
    size_md = round(os.path.getsize(out_md) / 1024, 1)
    _mdr.log_telemetry("FILE_WRITTEN", f"Saved Markdown Ledger: {out_md} ({size_md} KB)")

    with open("current_interval.md", "w", encoding="utf-8") as f:
        f.write(report_md)

    _mdr.atomic_write_json(out_json, interval_kpis)
    size_json = round(os.path.getsize(out_json) / 1024, 1)
    _mdr.log_telemetry("FILE_WRITTEN", f"Saved Structured JSON: {out_json} ({size_json} KB)")

    if prev_kpis:
        interval_kpis.setdefault("prev_kpis", prev_kpis)

    # Compact JSON (ENH-20): about 6x smaller than indent=2 and the file is machine-read
    # (dashboard poll, watchdog, next interval). Pretty-print on demand: python -m json.tool
    _mdr.atomic_write_json("current_interval.json", interval_kpis, indent=None)
    try:
        _ci_bytes = os.path.getsize("current_interval.json")
        if _ci_bytes > CURRENT_INTERVAL_MAX_BYTES:
            _mdr.log_telemetry(
                "CURRENT_INTERVAL_BLOAT",
                f"current_interval.json is {_ci_bytes:,} bytes (> {CURRENT_INTERVAL_MAX_BYTES:,}); check for nested snapshots.",
                level="WARN",
            )
    except OSError:
        pass

    html_content = _mdr.convert_report_markdown_to_html(
        report_md,
        filename_hint=f"{timestamp_str} Report",
        kpis=interval_kpis,
        # ENH-19: persistent per-leg price history (prior-close baselines, entry times). Gitignored.
        leg_history_path=os.getenv("SUTRANA_LEG_HISTORY_PATH") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "leg_history.json"),
    )
    with open(out_html, "w", encoding="utf-8") as f:
        f.write(html_content)
    size_html = round(os.path.getsize(out_html) / 1024, 1)
    _mdr.log_telemetry("FILE_WRITTEN", f"Saved Cockpit HTML: {out_html} ({size_html} KB)")

    with open("current_interval.html", "w", encoding="utf-8") as f:
        f.write(html_content)

    # ENH-16 §7.1 Phase 1: shadow one-minute generation. Production artifacts
    # above are already persisted, so a failure here can never block dispatch.
    _one_minute_result = None
    if _mdr._one_minute_generate is not None:
        try:
            _one_minute_result = _mdr._one_minute_generate(daily_dir)
            if _one_minute_result.get("ok"):
                _mdr.log_telemetry(
                    "ONE_MINUTE_VIEW",
                    f"Generated {os.path.basename(str(_one_minute_result.get('html_path') or ''))} "
                    f"kind={_one_minute_result.get('kind')} actions={_one_minute_result.get('actions')} "
                    f"flags={_one_minute_result.get('flags')} coverage={_one_minute_result.get('coverage')}% "
                    f"tables={_one_minute_result.get('tables')}",
                )
            elif _one_minute_result.get("reason") and "disabled" not in str(_one_minute_result.get("reason")):
                _mdr.log_telemetry("ONE_MINUTE_SKIPPED", str(_one_minute_result.get("reason")), level="WARN")
        except Exception as _om_exc:  # never block dispatch
            _mdr.log_telemetry("ONE_MINUTE_SKIPPED", f"shadow generation failed soft: {_om_exc}", level="WARN")
            _one_minute_result = None

    try:
        _mdr.portfolio.record_decision_log(
            trading_date=current_date_str,
            timestamp=timestamp_str,
            model_versions="Black-76|GARCH(1,1)|Shadow",
            inputs_dict={"nifty_spot": nifty_spot, "banknifty_spot": banknifty_spot, "vix": macro.get("india_vix"), "learning_enabled": _gov_sc.get("overall_learning_enabled")},
            actions_list=[{"push_alert": push_alert}],
        )
    except (ValueError, TypeError, OSError) as _dle:
        _logger.debug("decision_log skipped: %s", _dle)

    _mdr._run_phase_distribute(
        timestamp_str=timestamp_str,
        interval_num=interval_num,
        nifty_spot=nifty_spot,
        banknifty_spot=banknifty_spot,
        options_legs=options_legs,
        swing_assets=swing_assets,
        heavyweights=heavyweights,
        data_source_label=data_source_label,
        current_date_str=current_date_str,
        push_alert=push_alert,
        report_md=report_md,
        html_content=html_content,
        out_md=out_md,
        out_html=out_html,
        latest_eval=latest_eval,
        latest_forecast=latest_forecast,
        rolling_metrics=rolling_metrics,
        pre_market_audit=pre_market_audit,
        tech_bundle=tech_bundle,
        stock_decisions=stock_decisions,
        one_minute=_one_minute_result,
        interval_kpis=interval_kpis,
    )


def _run_phase_derivatives_and_feedback(
    interval_num: int,
    timestamp_str: str,
    nifty_spot: float,
    banknifty_spot: float,
    mcp_data: Dict[str, Any],
    data_source_label: str,
    mcp_timestamp: str,
    options_legs: List[Dict[str, Any]],
    heavyweights: List[Dict[str, Any]],
    swing_assets: List[Dict[str, Any]],
    data_is_stale: bool = False,
) -> Dict[str, Any]:
    """V-28: Evaluate technicals, VIX regime, derivatives buildup, Greeks, and inter-interval feedback."""
    import mobile_desktop_runner as _mdr

    live_vix = mcp_data.get("india_vix") or "NO_DATA"
    macro = {
        "brent_crude": "$89.15 / bbl",
        "us_10y": "4.21%",
        "dxy": "103.95",
        "india_vix": f"{live_vix}",
        "vix_source": "LIVE_MCP" if live_vix != "NO_DATA" else "MISSING_NO_DATA",
    }

    _today_iso_df = _mdr.get_ist_now().strftime("%Y-%m-%d")
    try:
        from exchange_specs import is_cas_regime as _is_cas_df, session_times as _sess_df
        _cas_active_df = _is_cas_df(_today_iso_df)
        _sess_info_df = _sess_df(_today_iso_df)
    except ImportError:
        _cas_active_df = False
        _sess_info_df = {}
    if _cas_active_df and ("03:30" in timestamp_str or "15:30" in timestamp_str):
        _cas_w = f"{_sess_info_df.get('cas_start', '15:30')}–{_sess_info_df.get('cas_end', '15:40')}"
        base_push_note = f"Provisional Close (CAS {_cas_w} pending; official close at 04:30/08:45 PM) | SRC: {data_source_label}"
    else:
        base_push_note = f"Closing Finality Verified | SRC: {data_source_label}"
    market_radar_note = f"Source: {data_source_label} | As of: {mcp_timestamp}"

    from interval_feedback_loop import feedback_loop
    from technical_indicators import technical_engine
    from options_greeks import options_greeks_engine

    nifty_ohlc = mcp_data.get("nifty_ohlc")
    banknifty_ohlc = mcp_data.get("banknifty_ohlc")
    nifty_tech = technical_engine.evaluate_technical_direction("NIFTY 50", nifty_spot, ohlc=nifty_ohlc, feed_stale=data_is_stale)
    banknifty_tech = technical_engine.evaluate_technical_direction("NIFTY BANK", banknifty_spot, ohlc=banknifty_ohlc, feed_stale=data_is_stale)
    tech_bundle = {
        "nifty": nifty_tech,
        "nifty_50": nifty_tech,
        "banknifty": banknifty_tech,
        "bank_nifty": banknifty_tech
    }

    raw_vix = mcp_data.get("india_vix")
    live_vix_val = None
    vix_source = "MISSING_NO_DATA"
    if raw_vix not in (None, "", "N/A", "NO_DATA"):
        try:
            _v_parsed = float(str(raw_vix).strip().replace("%", ""))
            if _v_parsed > 0:
                live_vix_val = _v_parsed
                vix_source = "LIVE_MCP"
        except ValueError:
            pass
    if live_vix_val is None:
        _mdr.log_telemetry("VIX_MISSING_WARN", "Live India VIX unavailable (NO_DATA); skipping fake 15.5 fallback.", level="WARN")
    portfolio_greeks = options_greeks_engine.evaluate_portfolio_greeks(
        options_legs=options_legs,
        nifty_spot=nifty_spot,
        banknifty_spot=banknifty_spot,
        default_vix=live_vix_val if live_vix_val is not None else 0.0
    )

    from derivatives_engine import derivatives_engine
    from adaptive_thresholds_engine import adaptive_threshold_engine
    from forecast_engine import forecast_engine
    from stock_action_engine import stock_action_engine

    current_date_str = _mdr.get_ist_now().strftime("%Y-%m-%d")
    time_tag = _mdr.get_24h_time_tag(timestamp_str)

    nifty_fut_val = mcp_data.get("nifty_fut", round(nifty_spot + 35.0, 2))
    bn_fut_val = mcp_data.get("banknifty_fut", round(banknifty_spot + 110.0, 2))
    n_basis = derivatives_engine.compute_basis(nifty_fut_val, nifty_spot)
    bn_basis = derivatives_engine.compute_basis(bn_fut_val, banknifty_spot)
    n_coc = derivatives_engine.compute_cost_of_carry(nifty_fut_val, nifty_spot, dte_days=7.0)
    bn_coc = derivatives_engine.compute_cost_of_carry(bn_fut_val, banknifty_spot, dte_days=7.0)

    prior_state = feedback_loop.get_prior_interval_state()
    prev_nifty_fut = float((prior_state or {}).get("nifty_fut", nifty_fut_val))
    prev_nifty_oi = float((prior_state or {}).get("nifty_fut_oi", 0.0))
    curr_nifty_oi = float(mcp_data.get("nifty_fut_oi", prev_nifty_oi or 12500000.0))
    prev_basis = float((prior_state or {}).get("nifty_basis", n_basis))

    fut_buildup = derivatives_engine.classify_futures_buildup(
        curr_fut_price=nifty_fut_val,
        prev_fut_price=prev_nifty_fut,
        curr_oi=curr_nifty_oi,
        prev_oi=prev_nifty_oi,
        basis=n_basis,
        prev_basis=prev_basis
    )
    chain_data = mcp_data.get("option_chain", [])
    strike_oi_analysis = derivatives_engine.analyze_strike_oi_matrix(chain_data, nifty_spot, step=50.0, num_strikes=5)
    heavyweights_confluence = derivatives_engine.evaluate_heavyweights_confluence(_mdr.portfolio.get_index_heavyweights())

    deriv_bundle = {
        "strike_oi_matrix": strike_oi_analysis,
        "futures_buildup": fut_buildup,
        "heavyweights_confluence": heavyweights_confluence,
        "tech_bias": (tech_bundle.get("nifty") or {}).get("bias_badge", "NEUTRAL")
    }

    _, opt_sum_pre = CanonicalReportAssembler.build_options_matrix_table(options_legs)
    _, swing_sum_pre = CanonicalReportAssembler.build_swing_stcg_table(swing_assets)
    hist_closes = []
    try:
        hist_closes = _mdr.portfolio.get_historical_nifty_closes(limit=180)
    except Exception:
        hist_closes = []
    if len(hist_closes) < 60:
        try:
            from kite_mcp_server import fetch_bhavcopy_history_with_dates
            bhav_bars = fetch_bhavcopy_history_with_dates(index_name="Nifty 50", months=6, timeout=8)
            if bhav_bars:
                # Use bhavcopy data with dates
                bhav_hist = [bar["close"] for bar in bhav_bars if bar.get("close") is not None]
                if bhav_hist and len(bhav_hist) > len(hist_closes):
                    hist_closes = bhav_hist
                # P2: Persist Bhavcopy 6M closes to _mdr.portfolio.db for Hurst/FLD fallback
                try:
                    _mdr.portfolio.backfill_daily_market_snapshots(bhav_bars)
                except Exception as _bfe:
                    _logger.debug("bhavcopy persistence skipped: %s", _bfe)
        except (ImportError, ValueError, TypeError, OSError) as _e:
            _logger.debug("bhavcopy history seed skipped: %s", _e)
    if not hist_closes or hist_closes[-1] != nifty_spot:
        hist_closes.append(float(nifty_spot))

    feedback = feedback_loop.compute_feedback(
        curr_timestamp=timestamp_str,
        curr_nifty=nifty_spot,
        curr_bnifty=banknifty_spot,
        curr_opt_net=opt_sum_pre.get("total_net", 0.0),
        curr_swings_net=swing_sum_pre.get("total_net", 0.0),
        options_legs=options_legs,
        heavyweights=heavyweights,
        swing_assets=swing_assets,
        prior_state=prior_state,
        technical_indicators=tech_bundle,
        options_greeks=portfolio_greeks,
        derivatives_data=deriv_bundle,
        close_series=hist_closes
    )
    try:
        _realized_fno_net = float(_mdr.portfolio.get_realized_options_summary(session_date=current_date_str).get("total_realized_net", 0.0) or 0.0)
    except Exception:
        _realized_fno_net = 0.0
    self_healing = feedback_loop.evaluate_self_healing_feedback(
        prior_state=prior_state,
        feedback=feedback,
        options_legs=options_legs,
        realized_fno_net=_realized_fno_net,
    )
    macro_vix_regime: Dict[str, Any] = {}
    volatility_context: Dict[str, Any] = {}
    effective_width_scale = float(self_healing.get("width_scale", 1.15))
    try:
        _snap_rows = _mdr.portfolio.get_daily_market_snapshots(limit=252)
        _vix_hist = [float(r["india_vix"]) for r in _snap_rows if r.get("india_vix") is not None and float(r["india_vix"]) > 0]
        _iv_snaps = _mdr.portfolio.get_iv_snapshots("NIFTY", limit=10)
        with _mdr.portfolio._get_connection() as _rv_conn:
            _rv_rows = _rv_conn.execute(
                "SELECT * FROM realized_vol_daily WHERE underlying='NIFTY' ORDER BY trading_date DESC LIMIT 1"
            ).fetchone()
        volatility_context = derivatives_engine.compute_volatility_context(
            india_vix=live_vix_val,
            vix_history=_vix_hist,
            iv_snapshots=_iv_snaps,
            realized_vol_row=dict(_rv_rows) if _rv_rows else None,
            spot_price=nifty_spot,
            atm_iv_history=_mdr.portfolio.get_iv_snapshot_history("NIFTY", "W0", limit=252),
        )
    except (ValueError, TypeError, KeyError, OSError) as _vce:
        _vix_hist = []
        _logger.debug("WP-B volatility_context skipped: %s", _vce)
    if live_vix_val is not None:
        try:
            macro_vix_regime = derivatives_engine.evaluate_macro_regime(india_vix=live_vix_val, vix_history=_vix_hist)
            _vix_w_mult = float(macro_vix_regime.get("strangle_width_multiplier", 1.0))
            effective_width_scale = round(max(0.85, min(1.50, effective_width_scale * _vix_w_mult)), 3)
            _mdr.log_telemetry(
                "MACRO_VIX_REGIME",
                f"VIX {live_vix_val:.2f} -> {macro_vix_regime.get('vix_regime')} | Strangle width mult: {_vix_w_mult:.2f}x (effective scale: {effective_width_scale:.3f}x)",
                level="INFO",
            )
        except (ValueError, TypeError, KeyError) as _e:
            _logger.debug("macro VIX regime eval skipped: %s", _e)
    feedback["self_healing"] = self_healing
    _sh_changes = feedback_loop.self_healing_transitions(prior_state, self_healing, current_date_str)
    if _sh_changes:
        _mdr.log_telemetry("SELF_HEALING_FEEDBACK", " | ".join(_sh_changes))
    _attach_sector_breadth(feedback)
    feedback_md = feedback_loop.render_markdown_section(feedback)
    feedback_loop.append_journal(feedback)
    if feedback.get("has_prior"):
        _mdr.log_telemetry("FEEDBACK_LOOP", f"Inter-interval retrospective computed vs {feedback.get('prev_timestamp')}: {feedback.get('summary')}")

    return {
        "macro": macro,
        "base_push_note": base_push_note,
        "market_radar_note": market_radar_note,
        "feedback_loop": feedback_loop,
        "options_greeks_engine": options_greeks_engine,
        "derivatives_engine": derivatives_engine,
        "adaptive_threshold_engine": adaptive_threshold_engine,
        "forecast_engine": forecast_engine,
        "stock_action_engine": stock_action_engine,
        "nifty_ohlc": nifty_ohlc,
        "banknifty_ohlc": banknifty_ohlc,
        "nifty_tech": nifty_tech,
        "banknifty_tech": banknifty_tech,
        "tech_bundle": tech_bundle,
        "live_vix_val": live_vix_val,
        "vix_source": vix_source,
        "portfolio_greeks": portfolio_greeks,
        "current_date_str": current_date_str,
        "time_tag": time_tag,
        "nifty_fut_val": nifty_fut_val,
        "bn_fut_val": bn_fut_val,
        "n_basis": n_basis,
        "bn_basis": bn_basis,
        "n_coc": n_coc,
        "bn_coc": bn_coc,
        "curr_nifty_oi": curr_nifty_oi,
        "fut_buildup": fut_buildup,
        "chain_data": chain_data,
        "strike_oi_analysis": strike_oi_analysis,
        "heavyweights_confluence": heavyweights_confluence,
        "hist_closes": hist_closes,
        "feedback": feedback,
        "self_healing": self_healing,
        "effective_width_scale": effective_width_scale,
        "feedback_md": feedback_md,
        "volatility_context": volatility_context,
        "macro_vix_regime": macro_vix_regime,
    }

