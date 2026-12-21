"""SA-34 extracted seam: phase_ingest."""
import logging
from datetime import datetime, timezone, timedelta
import sys
from typing import Any, Dict, Optional
from dataclasses import dataclass
from kite_mcp_server import read_mcp_bridge_data

_logger = logging.getLogger("sutrana.runner")

# Constants matching mobile_desktop_runner.
IST_OFFSET = timezone(timedelta(hours=5, minutes=30))
DAY_INTERVAL_TOTAL = 41  # total trading day milestones per week (Mon–Fri)

# Bridge refresh lives in mobile_desktop_runner; import lazily to avoid a circular import.
def _get_refresh_mcp_bridge():
    from mobile_desktop_runner import refresh_mcp_bridge
    return refresh_mcp_bridge


class DataQuality:
    LIVE = "LIVE"
    DELAYED = "DELAYED"
    SETTLEMENT = "SETTLEMENT"
    STALE = "STALE"
    MISSING = "MISSING"


def worst_quality(*qualities):
    order = [DataQuality.LIVE, DataQuality.DELAYED, DataQuality.SETTLEMENT,
             DataQuality.STALE, DataQuality.MISSING]
    worst = DataQuality.MISSING
    for q in qualities:
        if order.index(q) < order.index(worst):
            worst = q
    return worst


@dataclass
class MarketDatum:
    """Typed market data per index with full provenance and freshness."""
    value: float
    source: str
    observed_at: str
    received_at: str
    market_session: str
    age_seconds: float
    quality: str


@dataclass
class RunContext:
    """Context passed to phase functions — no runner import needed."""
    logger: Any  # callable with .info(.msg, level=...) or .debug(.msg, level=...)
    get_ist_now: Any  # callable returning datetime in IST
    read_mcp_bridge_data: Any  # callable(age_sec) -> dict|None
    get_spot_indices_impl: Any  # callable(logger) -> dict
    evaluate_market_calendar: Any  # callable(ist_dt) -> (bool, str)
    portfolio: Any  # object with .get_options_legs(), .get_heavyweights(), .get_swing_assets()
    config: Dict[str, Any]  # env/config snapshot
    argv: Any  # sys.argv or subset


@dataclass
class IngestOutput:
    """Structured output from _run_phase_ingest(ctx, state)."""
    nifty_spot: float
    banknifty_spot: float
    mcp_data: Dict[str, Any]
    data_is_stale: bool
    data_source_label: str
    mcp_timestamp: str
    is_trading_day: bool
    session_desc: str
    options_legs: Any
    heavyweights: Any
    swing_assets: Any
    today_str: str
    overall_quality: Any  # DataQuality enum value
    nifty_datum: Any  # MarketDatum|None
    banknifty_datum: Any  # MarketDatum|None
    # Context-reference fields (populated by caller, not set inside function):
    # ctx.get_ist_now, ctx.read_mcp_bridge_data, ctx.get_spot_indices_impl,
    # ctx.evaluate_market_calendar, ctx.portfolio, ctx.logger, ctx.argv


def _run_phase_ingest(
    ctx: RunContext,
    interval_num: int,
    timestamp_str: str,
    nifty_spot: Optional[float] = None,
    banknifty_spot: Optional[float] = None,
) -> IngestOutput:
    """V-28 (Phase 1: Ingest): JIT MCP refresh, spot resolution, staleness label, and 09:20/ITM repair."""
    if nifty_spot is None or banknifty_spot is None:
        # Monday-readiness (P3 follow-up): skip the JIT refresh when the
        # scheduler pre-fetch (T-120s/T-60s) already refreshed the indices
        # section moments ago. refresh_mcp_bridge() has no internal deadline
        # (worst case ~85s of sequential sub-fetches), so an unconditional
        # in-interval call delays the milestone itself (observed 81s on
        # Sat 12-Dec). Freshness = bridge section_timestamps["indices"]
        # within 120s today; anything else still refreshes as before.
        _bridge_fresh = False
        try:
            _snap = ctx.read_mcp_bridge_data(max_age_sec=None) or {}
            _sec_ts = (_snap.get("section_timestamps") or {}).get("indices") \
                or _snap.get("timestamp", "")
            _sec_dt = datetime.fromisoformat(str(_sec_ts))
            if _sec_dt.tzinfo is None:
                _sec_dt = _sec_dt.replace(tzinfo=IST_OFFSET)
            _bridge_fresh = (
                _sec_dt.date() == ctx.get_ist_now().date()
                and 0 <= (ctx.get_ist_now() - _sec_dt).total_seconds() < 120)
        except (ValueError, TypeError, AttributeError) as _fresh_e:
            ctx.logger.debug("JIT bridge freshness probe skipped: %s", _fresh_e)
        if _bridge_fresh:
            ctx.logger.info("MCP_JIT", "Bridge indices fresh (<120s from pre-fetch); skipping JIT refresh to protect milestone timing.")
        else:
            ctx.logger.info("MCP_JIT", f"Triggering Just-in-Time (JIT) live tick ingest at interval execution time {timestamp_str}...")
            try:
                _get_refresh_mcp_bridge()()
            except (OSError, ValueError, RuntimeError) as e:
                ctx.logger.info("MCP_JIT", f"JIT refresh non-blocking warning: {e}", level="WARN")

    mcp_data = ctx.get_spot_indices_impl(logger=ctx.logger.info)
    if nifty_spot is None:
        nifty_spot = mcp_data.get("nifty_50")
    if banknifty_spot is None:
        banknifty_spot = mcp_data.get("bank_nifty")

    if nifty_spot is None or banknifty_spot is None:
        bridge_snap = ctx.read_mcp_bridge_data(max_age_sec=86400 * 30) or {}
        if nifty_spot is None:
            nifty_spot = float(bridge_snap.get("nifty_50") or 0.0)
        if banknifty_spot is None:
            banknifty_spot = float(bridge_snap.get("bank_nifty") or 0.0)

    mcp_status = str(mcp_data.get("status", "") or "")
    mcp_source_label = mcp_data.get("source", "NSE LIVE SETTLEMENT & REAL-TIME BENCHMARK TELEMETRY")
    _src_up = str(mcp_source_label).upper()
    data_is_stale = (
        mcp_status in ("GROUNDED_SETTLEMENT_BASELINE", "NO_DATA", "STALE_BRIDGE_CACHE")
        or ("STALE" in _src_up)
        or ("NO_DATA" in _src_up)
        or float(nifty_spot or 0.0) <= 0.0
        or float(banknifty_spot or 0.0) <= 0.0
    )
    mcp_timestamp = mcp_data.get("timestamp", timestamp_str)
    if data_is_stale:
        data_source_label = mcp_source_label if ("STALE" in _src_up or "NO_DATA" in _src_up) else f"{mcp_source_label} [STALE - prior close]"
        ctx.logger.info("DATA_STALENESS", f"MCP status={mcp_status!r} — data is stale or missing.", level="WARN")
    else:
        data_source_label = mcp_source_label

    ctx.logger.info("EXECUTION_START", f"Interval #{interval_num}/{DAY_INTERVAL_TOTAL} ({timestamp_str}) | Nifty: {nifty_spot:,.2f} | Bank Nifty: {banknifty_spot:,.2f}")
    is_trading_day, session_desc = ctx.evaluate_market_calendar(ctx.get_ist_now())

    options_legs = ctx.portfolio.get_options_legs()
    heavyweights = ctx.portfolio.get_heavyweights()
    swing_assets = ctx.portfolio.get_swing_assets()
    today_str = ctx.get_ist_now().strftime("%Y-%m-%d")
    has_fresh_today_legs = any(str(leg.get("entered_at", ""))[:10] == today_str for leg in options_legs)

    if "--rebalance-options" in ctx.argv:
        ctx.logger.info("OPTIONS_CALIBRATION", f"Manual forced rebalance: re-centering all options around live spot (Nifty: ₹{nifty_spot:,.2f}, Bank Nifty: ₹{banknifty_spot:,.2f})...")
        options_legs = ctx.portfolio.rebalance_or_roll_strangle(nifty_spot, banknifty_spot)
    elif is_trading_day:
        _cal_ist = ctx.get_ist_now()
        _cal_hhmm = _cal_ist.hour * 60 + _cal_ist.minute
        if (9 * 60 + 20) <= _cal_hhmm <= (9 * 60 + 35) and not has_fresh_today_legs and "--test" not in ctx.argv:
            ctx.logger.info("OPTIONS_CALIBRATION", f"Post-open calibration (≥09:20 IST): centering options strangle around live spot (Nifty: ₹{nifty_spot:,.2f}, Bank Nifty: ₹{banknifty_spot:,.2f})...")
            options_legs = ctx.portfolio.rebalance_or_roll_strangle(nifty_spot, banknifty_spot)
        else:
            for und_key, und_spot in (("NIFTY", nifty_spot), ("BANKNIFTY", banknifty_spot)):
                for _ot in ("CE", "PE"):
                    _itm = any(
                        (l.get("underlying") == "NIFTY" if und_key == "NIFTY" else "BANK" in l.get("underlying", ""))
                        and l.get("option_type") == _ot and l.get("strike_price", 0) > 0
                        and ((_ot == "CE" and und_spot >= float(l["strike_price"])) or (_ot == "PE" and und_spot <= float(l["strike_price"])))
                        for l in options_legs
                    )
                    if _itm:
                        _ok, _ = ctx.portfolio.can_roll_wing(und_key, _ot, hard_stop_breached=True)
                        if _ok:
                            ctx.logger.info("OPTIONS_CALIBRATION", f"{und_key} {_ot} ITM repair: rolling ONLY {und_key} {_ot} around spot ₹{und_spot:,.2f}...")
                            options_legs = ctx.portfolio.rebalance_or_roll_strangle(nifty_spot, banknifty_spot, underlying=und_key, option_types=[_ot])

    return {
        "nifty_spot": nifty_spot,
        "banknifty_spot": banknifty_spot,
        "mcp_data": mcp_data,
        "data_is_stale": data_is_stale,
        "data_source_label": data_source_label,
        "mcp_timestamp": mcp_timestamp,
        "is_trading_day": is_trading_day,
        "session_desc": session_desc,
        "options_legs": options_legs,
        "heavyweights": heavyweights,
        "swing_assets": swing_assets,
        "today_str": today_str,
    }
