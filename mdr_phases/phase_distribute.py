"""SA-34 extracted seam: phase_distribute."""
import os
import sys
from typing import Any, Dict, List, Optional


def _run_phase_distribute(
    timestamp_str: str,
    interval_num: int,
    nifty_spot: float,
    banknifty_spot: float,
    options_legs: List[Dict[str, Any]],
    swing_assets: List[Dict[str, Any]],
    heavyweights: List[Dict[str, Any]],
    data_source_label: str,
    current_date_str: str,
    push_alert: str,
    report_md: str,
    html_content: str,
    out_md: str,
    out_html: str,
    latest_eval: Optional[Dict[str, Any]],
    latest_forecast: Optional[Dict[str, Any]],
    rolling_metrics: Optional[Dict[str, Any]],
    pre_market_audit: Optional[Dict[str, Any]],
    tech_bundle: Optional[Dict[str, Any]],
    stock_decisions: Optional[List[Dict[str, Any]]],
    one_minute: Optional[Dict[str, Any]] = None,
    interval_kpis: Optional[Dict[str, Any]] = None,
    volatility_context: Optional[Dict[str, Any]] = None,
    macro_vix_regime: Optional[Dict[str, Any]] = None,
):
    """V-28 (Phase 5: Distribute): Native push, V-40 deduplicated event alerts, and milestone email."""
    import mobile_desktop_runner as _mdr

    # P5 5.2: "PENDING:" means only already-pushed exits remain, so the device stays quiet.
    import exit_aging as _exit_aging
    aging = (interval_kpis or {}).get("exit_aging") or {}
    day = str(current_date_str)[:10]
    exits_pushed = {t for t, i in aging.items() if not i.get("due")}
    if str(push_alert).startswith("PENDING:"):
        _mdr.log_telemetry("PUSH_SUPPRESSED", push_alert)
    else:
        delivered = _mdr.dispatch_native_alert(push_alert)
        _mdr.log_telemetry("PUSH_ALERT", push_alert)
        if delivered is not False and aging and "--test" not in sys.argv and "--dry-run" not in sys.argv:
            exits_pushed.update(_exit_aging.mark_pushed(push_alert, aging, day))
    try:
        _ev_alerts = _mdr.evaluate_event_alerts(
            nifty_spot=nifty_spot,
            banknifty_spot=banknifty_spot,
            options_legs=options_legs,
            swing_assets=swing_assets,
            heavyweights=heavyweights,
            data_source_label=data_source_label,
            today_iso=current_date_str,
            volatility_context=volatility_context
            or (interval_kpis or {}).get("volatility_context"),
            macro_vix_regime=macro_vix_regime
            or (interval_kpis or {}).get("macro_vix_regime"),
        )
        for _ev in _ev_alerts:
            _mdr.log_telemetry("EVENT_ALERT", f"[{_ev['severity']}] {_ev['title']} — {_ev['detail']}", level="WARN")
            # The stop-floor event repeats an exit already pushed today; it stays in the email.
            if _ev.get("type") == "stop_hit" and str(_ev.get("key", "")).split(":", 1)[-1].upper() in exits_pushed:
                continue
            _mdr.dispatch_native_alert(f"[{_ev['severity']}] {_ev['title']}", title="SUTRANA EVENT")
    except (OSError, ValueError, TypeError, KeyError) as _ev_exc:
        _mdr.log_telemetry("EVENT_ALERT", f"Event alert evaluation skipped: {_ev_exc}", level="WARN")

    force_test_flag = any(arg in sys.argv for arg in ("--test", "--dry-run", "--force-now", "--email", "--send-email"))
    no_email_flag = "--no-email" in sys.argv
    email_every = os.getenv("EMAIL_EVERY_INTERVAL", "false").lower() in ("true", "1", "yes")
    if not no_email_flag and (force_test_flag or email_every or _mdr.is_email_milestone(timestamp_str)):
        prefix = "[DIAGNOSTIC TEST] " if force_test_flag and not _mdr.is_email_milestone(timestamp_str) else ""
        # Regression guard (9638413): kpis must come from the parameter, never an
        # undefined name; and any subject-build failure must fall back, not abort.
        # Protocol (2026-12-11): subject must carry the same ACTION headline as
        # the push alert — previously distribute never passed action_headline,
        # so subjects always read NO ACTION even when the push said ACTION.
        _act_headline = None
        _pa = str(push_alert or "").strip()
        if _pa.upper().startswith(("ACTION:", "CRITICAL:", "PENDING:")):
            _act_headline = _pa.split("|", 1)[0].strip()
        try:
            sub = _mdr.build_email_subject(
                timestamp_str=timestamp_str,
                nifty_spot=nifty_spot,
                interval_num=interval_num,
                prefix=prefix,
                latest_eval=latest_eval,
                latest_forecast=latest_forecast,
                rolling_metrics=rolling_metrics,
                pre_market_audit=pre_market_audit,
                tech_bundle=tech_bundle,
                stock_decisions=stock_decisions,
                action_headline=_act_headline,
                data_degraded=_mdr._is_degraded_source(data_source_label),
                kpis=interval_kpis,
            )
        except Exception as _sub_exc:
            _mdr.log_telemetry("EMAIL_SUBJECT_FALLBACK", f"build_email_subject failed ({_sub_exc}); retrying without KPIs.", level="WARN")
            sub = _mdr.build_email_subject(
                timestamp_str=timestamp_str,
                nifty_spot=nifty_spot,
                interval_num=interval_num,
                prefix=prefix,
                latest_eval=latest_eval,
                latest_forecast=latest_forecast,
                rolling_metrics=rolling_metrics,
                pre_market_audit=pre_market_audit,
                tech_bundle=tech_bundle,
                stock_decisions=stock_decisions,
                data_degraded=_mdr._is_degraded_source(data_source_label),
            )
        _mdr.log_telemetry("EMAIL_DISPATCH", f"Subject: {sub}")
        # ENH-16 §7.1 Phase 3/5: attach one-minute view only when attach/primary
        # flags are on AND the shadow result confirms an attachable file.
        _om_attach_path = None
        _om_primary = False
        try:
            _om_attach_on = bool(_mdr._one_minute_attach_enabled and _mdr._one_minute_attach_enabled())
            _om_primary_on = bool(_mdr._one_minute_primary_enabled and _mdr._one_minute_primary_enabled())
        except Exception:
            _om_attach_on = _om_primary_on = False
        if one_minute and one_minute.get("ok") and one_minute.get("html_path"):
            if _om_primary_on:
                _om_attach_path = one_minute["html_path"]
                _om_primary = True
            elif _om_attach_on and one_minute.get("attach"):
                _om_attach_path = one_minute["html_path"]
        _mdr.send_milestone_report(
            sub, report_md, html_content,
            attachments=[out_md, out_html],
            event_alerts=_ev_alerts,
            one_minute_attachment=_om_attach_path,
            one_minute_primary=_om_primary,
        )

    # ENH-16 WP-F (B2 wiring, 2026-12-10): weekly trade review digest on Friday's
    # final milestone. Fail-soft: any failure here never affects the milestone email.
    try:
        _is_friday_close = (_mdr.get_ist_now().weekday() == 4 and "08:45" in str(timestamp_str))
        if _is_friday_close and not no_email_flag:
            import html as _html_escape
            _ledger = _mdr.portfolio.get_closed_trade_ledger(book="ALL")
            _rm = _mdr.portfolio.compute_trade_review_metrics(_ledger)
            _dlog_count = len(_mdr.portfolio.get_decision_logs(limit=500) or [])
            _digest_notes = [f"Decision log entries replayable this week: {_dlog_count}"]
            _digest_md = _mdr.CanonicalReportAssembler.build_weekly_digest(
                _ledger, _rm, rule_adherence_notes=_digest_notes,
            )
            _digest_html = f"<html><body><pre>{_html_escape.escape(_digest_md)}</pre></body></html>"
            _mdr.send_milestone_report(
                f"SuTrAna Weekly Review — {current_date_str} "
                f"(Net ₹{_rm.get('total_net_pnl_inr', 0.0):+,.0f}, {int(_rm.get('n_trades', 0))} trades)",
                _digest_md, _digest_html, attachments=[],
            )
            _mdr.log_telemetry("WP_F_WEEKLY_DIGEST", f"Sent weekly digest: trades={_rm.get('n_trades')} net={_rm.get('total_net_pnl_inr')}")
    except Exception as _wd_exc:
        _mdr.log_telemetry("WP_F_WEEKLY_DIGEST_SKIP", f"weekly digest skipped: {_wd_exc}", level="WARN")
