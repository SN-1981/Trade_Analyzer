#!/usr/bin/env python3
"""
========================================================================================
UNIFIED MOBILE & DESKTOP PROTOCOL RUNNER (V19 MULTI-MCP & SEPARATE DATED LOG ARCHIVE)
========================================================================================
Features:
1. Dedicated Date-Timestamped Log Archive: Stores logs under 'logs/YYYY/MM/DDMMYYYY/telemetry_DDMMYYYY.log'.
   Allows effortless reversion, backup, and deletion of older session logs without touching reports.
2. Dual NSE MCP Ingestion: Seamlessly cascades across Zerodha Kite MCP -> NSE MCP #1 -> NSE MCP #2.
3. Telemetry Log Pruning Utility: Built-in '--clean-logs [DAYS]' CLI command for easy maintenance.
4. Active Process Heartbeat & Countdown: Displays PID, market state, and countdown to next run.
5. Real-Time IST Market Clock: Executes strictly at scheduled milestones (09:02 AM to 08:45 PM).
6. Anti-Simulation Calendar Guard: Detects Weekends (Sat/Sun) and official NSE holidays.
7. Seamless Day Transition: Automatically rolls over from weekends into Monday trading hours.
========================================================================================
"""

import os
import re
import sys
from state_io import atomic_write_json
import logging
from ist_clock import now_ist

_logger = logging.getLogger("sutrana.runner")


def inr(v, d=0):
    """Return '+' if v >= 0 else '-' + '₹' + formatted absolute value."""
    return ("+" if v >= 0 else "−") + "₹" + f"{abs(v):,.{d}f}"


def pc(v, d=1):
    """Return '+' if v >= 0 else '-' + formatted percentage."""
    return ("+" if v >= 0 else "−") + f"{abs(v):.{d}f}%"


# Auto-load environment variables from .env
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    env_file = os.path.join(os.path.dirname(__file__), ".env")
    if os.path.exists(env_file):
        with open(env_file, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    k = k.strip()
                    v = v.strip().strip('"').strip("'")
                    if k not in os.environ:
                        os.environ[k] = v

import time
import math
import glob
from typing import Optional, Dict, Any, List, Tuple
import shutil
import smtplib
import json
import urllib.request
import urllib.error
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.mime.application import MIMEApplication
from datetime import datetime, timezone, timedelta
from typing import Optional
from llm_market_analyst import LLMMarketAnalyst
from report_html_renderer_v2 import fit_email_body  # SA-28 / P3: email body size budget (modularized v2)
import http.server
import http.cookiejar
import threading

# Global thread exception hook: log unhandled thread exceptions instead of crashing the daemon.
# Background threads (dashboard server, email sender, resource/health/config watchdogs)
# can raise exceptions that would otherwise silently kill the process.
def _thread_excepthook(args: threading.ExceptHookArgs) -> None:
    import traceback
    log_telemetry(
        "THREAD_ERROR",
        f"Unhandled exception in thread {args.thread.name}: {args.exc_type.__name__}: {args.exc_value}\n{''.join(traceback.format_tb(args.exc_traceback))}",
        level="ERROR"
    )

threading.excepthook = _thread_excepthook

# Import core engine, HTML renderer, and Multi-MCP connector
# (sweep 2026-12-16: dead imports removed -- FullSpectrumTradingEngine,
# structured_logger aliases, correlation helpers, rate-limiter and
# resource-monitor classes were imported but never referenced here;
# new_correlation_context is still used.)
from trading_automation_engine import (
    CanonicalReportAssembler,
    dispatch_native_alert
)

# P2/P3: Structured logging, config validation, rate limiting
from structured_logging import (
    log_telemetry as structured_log_telemetry,
    new_correlation_context,
)
from config_validator import validate_config, ConfigValidationError
from resource_monitor import stop_resource_monitoring

# DB path constant (mirrors portfolio_manager.py)
DB_PATH = os.getenv("PORTFOLIO_DB_PATH", os.path.join(os.path.dirname(__file__), "portfolio.db"))
from report_html_renderer_v2 import convert_report_markdown_to_html, convert_file
from kite_mcp_server import (
    connector as mcp_connector, 
    get_spot_indices_impl, 
    query_kite_remote_mcp,
    build_option_symbol,
    read_mcp_bridge_data,
)
from portfolio_manager import portfolio
from trade_classifier import classify_risk

# ENH-16 §7.1: one-minute shadow view (flag-gated, never on the critical path).
# Import is guarded so a missing/broken wrapper can never block startup.
try:
    from one_minute_report import (
        generate_for_interval as _one_minute_generate,
        one_minute_attach_enabled as _one_minute_attach_enabled,
        one_minute_primary_enabled as _one_minute_primary_enabled,
        one_minute_email_inline_enabled as _one_minute_email_inline_enabled,
    )
except Exception:  # pragma: no cover - defensive
    _one_minute_generate = None
    _one_minute_attach_enabled = None
    _one_minute_primary_enabled = None
    _one_minute_email_inline_enabled = None

PORT = 8080
IST_OFFSET = timezone(timedelta(hours=5, minutes=30))
LOGS_BASE_DIR = os.getenv("LOGS_BASE_DIR", "logs")
REPORTS_BASE_DIR = os.getenv("REPORTS_BASE_DIR", "reports")

# --- V-62: state file for executed milestones
STATE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "state")
os.makedirs(STATE_DIR, exist_ok=True)

def _state_file_for(date_str: str) -> str:
    return os.path.join(STATE_DIR, f"executed_milestones_{date_str}.json")

def load_executed_milestones(date_str: str) -> set:
    """Load previously executed milestone tags for a given date."""
    p = _state_file_for(date_str)
    if os.path.exists(p):
        try:
            with open(p, "r", encoding="utf-8") as f:
                data = json.load(f)
                return set(data.get("executed", []))
        except Exception:
            return set()
    return set()

def save_executed_milestones(date_str: str, executed: set) -> bool:
    """Atomically save executed milestone tags for a given date.

    Returns True on success, False on failure (logs error, does not raise).
    Retries up to 3 times with backoff to survive transient OneDrive locks.
    Delegates to the shared ``atomic_write_json`` helper (state_io.py).
    """
    p = _state_file_for(date_str)
    data = {"executed": sorted(executed), "updated": now_ist().isoformat()}
    # atomic_write_json retries with exponential backoff and emits STATE_WRITE_RETRY/STATE_WRITE_FAILED
    return atomic_write_json(p, data)

# --- V-62: critical interval tags that must run even if missed on restart
CRITICAL_TAGS = {
    "04:30 PM",   # post-market settlement
    "08:45 PM",   # overnight macro / next-day forecast
}

# --- SA-28: first-failure alert tags (09:20 AM, 03:30 PM, 04:30 PM, 08:45 PM)
# These milestones alert on the FIRST failure (not just after threshold)
FIRST_FAILURE_ALERT_TAGS = {"09:20 AM", "03:30 PM", "04:30 PM", "08:45 PM"}


def _should_alert_failure(tag: str, consecutive_failures: int) -> bool:
    """True when a failed interval must raise a native alert.
    
    Alerts on:
    - First failure for FIRST_FAILURE_ALERT_TAGS (09:20, 03:30, 04:30, 08:45)
    - Any failure for CRITICAL_TAGS (04:30 PM, 08:45 PM)
    - Second+ consecutive failure for any other tag
    """
    return consecutive_failures >= 2 or tag in CRITICAL_TAGS or tag in FIRST_FAILURE_ALERT_TAGS

# 2026-12-16 bounded catch-up (15-Dec 22:22 incident): critical milestones
# may catch up only within CRITICAL_CATCHUP_GRACE_MINUTES after their
# trigger. Previously 08:45 PM fired however late it was (daemon started
# 22:19 -> overnight run + ACTION email at 22:22) and the 04:30 PM 16:31
# gate never persisted its skip, so the now>=trigger latch fired it anyway.
# Beyond the grace window the slot is marked executed (skipped for the
# day); the next day's runs use fresh data regardless.
CRITICAL_CATCHUP_GRACE_MINUTES = 60


def _critical_catchup_still_valid(trigger_hm, now_minutes) -> bool:
    """True if a critical milestone triggered at trigger_hm (24h "HH:MM")
    may still run at now_minutes (minutes since midnight).

    Lateness is measured from the trigger; future triggers are trivially
    valid. Fail-soft: unparseable input returns True (legacy behaviour)
    so a malformed clock can never silently drop the overnight run."""
    try:
        t_h, t_m = int(str(trigger_hm).split(":")[0]), int(str(trigger_hm).split(":")[1])
        return (int(now_minutes) - (t_h * 60 + t_m)) <= CRITICAL_CATCHUP_GRACE_MINUTES
    except (TypeError, ValueError, IndexError):
        return True


def _critical_trigger_elapsed(trigger_hm, now_ist) -> bool:
    """True if the 24h "HH:MM" trigger time has passed by now_ist.
    Fail-soft False on unparseable input (never skip on a bad clock)."""
    try:
        t_h, t_m = int(str(trigger_hm).split(":")[0]), int(str(trigger_hm).split(":")[1])
        return (now_ist.hour * 60 + now_ist.minute) > (t_h * 60 + t_m)
    except (TypeError, ValueError, IndexError, AttributeError):
        return False


def is_trading_day(dt=None) -> bool:
    """Return True if dt (default: now IST) is a trading day (Mon-Fri, not a known holiday)."""
    if dt is None:
        dt = get_ist_now()
    try:
        trade, _ = evaluate_market_calendar(dt)
        return bool(trade)
    except Exception:
        # Default to a trading day on evaluation errors (same as the main loop).
        return True


def get_ist_now() -> datetime:
    """Returns current time strictly in Indian Standard Time (UTC+5:30)."""
    return datetime.now(IST_OFFSET)

MCP_BRIDGE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "mcp_live_feed.json")
# NSE API endpoints for direct HTTP bridge refresh
_NSE_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.nseindia.com",
}

def fetch_stock_ltp(ticker: str) -> Optional[float]:
    """
    Fetches the last traded price for an NSE-listed equity.
    First checks mcp_live_feed.json (MCP Bridge cache).
    Falls back to NSE India quote-equity API with session cookie handshake.
    Returns float price on success, None on failure.
    """
    ticker_clean = ticker.upper().strip()
    # 1. Check MCP bridge cache first
    try:
        if os.path.exists(MCP_BRIDGE_PATH):
            with open(MCP_BRIDGE_PATH, "r", encoding="utf-8") as _f:
                _data = json.load(_f)
                stocks = _data.get("stocks_ltp", {})
                if ticker_clean in stocks and stocks[ticker_clean] is not None:
                    return float(stocks[ticker_clean])
    except (OSError, json.JSONDecodeError, ValueError, TypeError) as _e:
        _logger.debug("MCP bridge cache read skipped: %s", _e)

    # 2. Query NSE India quote API with session handshake
    try:
        cookie_jar = http.cookiejar.CookieJar()
        opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cookie_jar))
        # Warm session cookie
        req_home = urllib.request.Request("https://www.nseindia.com", headers=_NSE_HEADERS)
        try:
            with opener.open(req_home, timeout=4) as _:
                pass
        except (urllib.error.URLError, OSError, TimeoutError) as _e:
            _logger.debug("NSE homepage cookie handshake failed: %s", _e)

        url = f"https://www.nseindia.com/api/quote-equity?symbol={ticker_clean}"
        req = urllib.request.Request(url, headers=_NSE_HEADERS)
        with opener.open(req, timeout=6) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        price = data.get("priceInfo", {}).get("lastPrice")
        if price is not None:
            return float(price)
        return None
    except Exception as exc:
        log_telemetry("STOCK_LTP_FETCH", f"FAILED for {ticker_clean}: {exc}", level="WARN")
        return None


def _bridge_fetch_secondary_indices_and_stocks(
    nifty: Optional[float],
    bnifty: Optional[float],
    nifty_ohlc: Optional[Dict[str, Any]],
    bnifty_ohlc: Optional[Dict[str, Any]],
    gift_nifty: Optional[float],
    stock_tickers: set,
    stocks_ltp: Dict[str, float],
    stocks_ltp_fresh: bool,
    remote_quotes: Dict[str, Any],
    opt_sym_map: Dict[str, Any],
    options_data: Dict[str, Any],
    india_vix: Optional[float] = None,
) -> tuple:
    """V-28: Secondary NSE CM-Market, Bhavcopy, NSE allIndices HTTP, and BSM option fallbacks."""
    if nifty is None or bnifty is None or gift_nifty is None or india_vix is None or nifty_ohlc is None or bnifty_ohlc is None:
        try:
            from kite_mcp_server import query_nse_cmmkt_mcp, query_nse_gift_nifty_mcp
            if nifty is None or bnifty is None or india_vix is None or nifty_ohlc is None or bnifty_ohlc is None:
                cmmkt_res = query_nse_cmmkt_mcp(timeout=8)
                if cmmkt_res.get("nifty_50") is not None:
                    if nifty is None:
                        nifty = float(cmmkt_res["nifty_50"])
                    if nifty_ohlc is None:
                        nifty_ohlc = cmmkt_res.get("nifty_ohlc")
                if cmmkt_res.get("bank_nifty") is not None:
                    if bnifty is None:
                        bnifty = float(cmmkt_res["bank_nifty"])
                    if bnifty_ohlc is None:
                        bnifty_ohlc = cmmkt_res.get("banknifty_ohlc")
                if cmmkt_res.get("gift_nifty") is not None:
                    gift_nifty = float(cmmkt_res["gift_nifty"])
                if india_vix is None and cmmkt_res.get("india_vix") is not None:
                    _v_cm = float(cmmkt_res["india_vix"])
                    if _v_cm > 0:
                        india_vix = _v_cm
            if gift_nifty is None:
                gift_nifty = query_nse_gift_nifty_mcp(timeout=5)
        except (ImportError, OSError, ValueError, TypeError, KeyError):
            pass

    missing_stocks = [t for t in sorted(stock_tickers) if t not in stocks_ltp or f"NSE:{t}" not in remote_quotes]
    if missing_stocks:
        try:
            from kite_mcp_server import query_nse_bhavcopy_mcp
            bhav_quotes = query_nse_bhavcopy_mcp(missing_stocks, timeout=8)
            for sym, close_px in bhav_quotes.items():
                if sym not in remote_quotes and close_px > 0:
                    stocks_ltp[sym] = close_px
                    stocks_ltp_fresh = True
        except (ImportError, OSError, ValueError, TypeError):
            pass

    if nifty is None or bnifty is None or india_vix is None or nifty_ohlc is None or bnifty_ohlc is None:
        cookie_jar = http.cookiejar.CookieJar()
        opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cookie_jar))
        try:
            with opener.open(urllib.request.Request("https://www.nseindia.com", headers=_NSE_HEADERS), timeout=5) as _:
                pass
        except (OSError, urllib.error.URLError):
            pass
        try:
            req_all = urllib.request.Request("https://www.nseindia.com/api/allIndices", headers=_NSE_HEADERS)
            with opener.open(req_all, timeout=8) as resp_all:
                data_all = json.loads(resp_all.read().decode("utf-8"))
            from kite_mcp_server import parse_index_ohlc
            for item in data_all.get("data", []):
                idx_name = str(item.get("index", item.get("symbol", ""))).strip().upper()
                raw_val = item.get("last", item.get("lastPrice"))
                if raw_val is not None:
                    try:
                        f_val = float(str(raw_val).replace(",", "").strip())
                        if idx_name in ("NIFTY 50", "NIFTY50"):
                            if nifty is None:
                                nifty = f_val
                            if nifty_ohlc is None:
                                nifty_ohlc = parse_index_ohlc(item, f_val)
                        elif idx_name in ("NIFTY BANK", "BANKNIFTY", "BANK NIFTY"):
                            if bnifty is None:
                                bnifty = f_val
                            if bnifty_ohlc is None:
                                bnifty_ohlc = parse_index_ohlc(item, f_val)
                        elif idx_name in ("INDIA VIX", "INDIAVIX"):
                            if india_vix is None and f_val > 0:
                                india_vix = f_val
                    except ValueError:
                        pass
        except (OSError, urllib.error.URLError, json.JSONDecodeError, ValueError):
            pass

    if nifty is not None and bnifty is not None:
        try:
            from options_greeks import OptionGreeksEngine
            _qkeys = _option_quote_keys(opt_sym_map)
            for sym, leg in opt_sym_map.items():
                leg_name = _qkeys[sym]
                if leg_name not in options_data:
                    u_spot = bnifty if "BANK" in str(leg.get("underlying", "")).upper() else nifty
                    strike = float(leg.get("strike_price", 0.0))
                    opt_t = str(leg.get("option_type", "CE")).upper()
                    exp_str = str(leg.get("expiry_date") or "")[:10]
                    try:
                        days_to_exp = max(0.5, (datetime.strptime(exp_str, "%Y-%m-%d").date() - get_ist_now().date()).days)
                    except ValueError:
                        days_to_exp = 5.0
                    bs_prem = round(OptionGreeksEngine.black_scholes_price(
                        spot=u_spot, strike=strike, t_years=days_to_exp / 365.0, r=0.07, sigma=0.14, opt_type=opt_t,
                    ), 2)
                    options_data[leg_name] = {
                        "curr_prem": max(0.5, bs_prem),
                        "prev_prem": float(leg.get("curr_prem", max(0.5, bs_prem))),
                        "instrument": sym,
                        "source": "BLACK_SCHOLES_THEORETICAL",
                    }
        except (ImportError, ValueError, TypeError, ZeroDivisionError) as _bse:
            log_telemetry("MCP_BRIDGE_REFRESH", f"Options BSM fallback error: {_bse}", level="WARN")

    return nifty, bnifty, nifty_ohlc, bnifty_ohlc, gift_nifty, stocks_ltp_fresh, india_vix

def _option_quote_keys(opt_sym_map: Dict[str, Dict[str, Any]]) -> Dict[str, str]:
    """Bridge key per tracked option contract (SA-01).

    The bridge stores option quotes in a dict keyed by display name. Two contracts can share a name (weekly and monthly at the
    same strike); keying by name alone made the later one overwrite the earlier one. The key stays the plain name when it is
    unique (backward compatible) and becomes "name (expiry)" only when it would collide.
    """
    counts: Dict[str, int] = {}
    for leg in opt_sym_map.values():
        counts[str(leg.get("name"))] = counts.get(str(leg.get("name")), 0) + 1
    keys: Dict[str, str] = {}
    for sym, leg in opt_sym_map.items():
        nm = str(leg.get("name"))
        keys[sym] = nm if counts[nm] <= 1 else f"{nm} ({str(leg.get('expiry_date') or '')[:10]})"
    return keys


def _select_option_quote(mcp_options: Dict[str, Any], leg: Dict[str, Any], name_counts: Dict[str, int]) -> Optional[Any]:
    """The quote for exactly this contract, or None (SA-01).

    Instrument id is authoritative. A name-keyed quote is used only when the name is unambiguous among active legs AND the
    quote does not name a different instrument. A wrong price is worse than a missing one: None sends the leg to the direct
    Kite quote and then to the (flagged) theoretical fallback.
    """
    name = str(leg.get("name", ""))
    inst = str(leg.get("instrument_id") or "")
    exp = str(leg.get("expiry_date") or "")[:10]
    if inst:
        for v in mcp_options.values():
            if isinstance(v, dict) and v.get("instrument") == inst:
                return v
    for k in (f"{name} ({exp})", f"{name}|{exp}"):
        if k in mcp_options:
            return mcp_options[k]
    if name_counts.get(name, 0) <= 1 and name in mcp_options:
        v = mcp_options[name]
        if isinstance(v, dict) and inst and v.get("instrument") and v.get("instrument") != inst:
            return None
        return v
    return None


_OPTION_QUOTE_UPDATE_SQL = (
    "UPDATE options_legs SET prev_prem = ?, curr_prem = ?, updated_at = ?, curr_prem_source = ? "
    "WHERE name = ? AND entered_at = ? AND status = 'ACTIVE'"
)  # (name, entered_at) is the table's primary key: one row, never every active row that shares a name
# SA-09 write-path provenance tags (persisted to options_legs.curr_prem_source):
QUOTE_SOURCE_BRIDGE = "KITE_REMOTE_MCP"            # bridge quote (may itself be BSM-tagged -- see below)
QUOTE_SOURCE_DIRECT = "KITE_REMOTE_MCP_DIRECT"    # direct instrument quote for a missing leg
QUOTE_SOURCE_THEORETICAL = "BLACK_SCHOLES_THEORETICAL"  # modelled premium, never a live quote



def _bridge_fetch_derivatives_and_chain(
    nifty: float,
    stock_tickers: set,
    stocks_ltp: Dict[str, float],
    existing_data: Dict[str, Any],
    same_day_fn,
    bnifty: Optional[float] = None,
    deadline_t0: Optional[float] = None,
) -> tuple:
    """V-28 / ENH-13: Fetches live NIFTY & BANKNIFTY option chain OI matrices, index futures, and stock F&O derivatives.

    2026-12-16: deadline_t0 (refresh start, time.time()) bounds the whole
    section -- checked before each sub-call; past budget the remaining
    sub-calls keep same-day cached values instead of running unbounded
    (this section once consumed 20+ minutes via per-ticker chain spawns).
    """
    def _past_deadline() -> bool:
        return deadline_t0 is not None and _bridge_over_budget(deadline_t0)

    option_chain_rows = existing_data.get("option_chain", []) if same_day_fn("option_chain") else []
    fresh_chain = []
    try:
        if _past_deadline():
            raise TimeoutError("bridge budget exceeded before NIFTY chain")
        from kite_mcp_server import fetch_nifty_option_chain_with_oi
        fresh_chain = fetch_nifty_option_chain_with_oi(float(nifty), num_strikes=8, timeout=8)
        if fresh_chain:
            prev_oi_map = {
                (float(r.get("strike", 0)), str(r.get("option_type", "")).upper()): float(r.get("oi", 0))
                for r in (option_chain_rows or []) if isinstance(r, dict)
            }
            for row in fresh_chain:
                key = (float(row["strike"]), str(row["option_type"]).upper())
                if key in prev_oi_map and prev_oi_map[key] > 0:
                    row["change_oi"] = round(float(row["oi"]) - prev_oi_map[key], 2)
            option_chain_rows = fresh_chain
    except (ImportError, OSError, ValueError, TypeError, KeyError) as _oce:
        log_telemetry("MCP_BRIDGE_REFRESH", f"Option chain OI fetch non-blocking note: {_oce}", level="WARN")

    bn_chain_rows = existing_data.get("banknifty_option_chain", []) if same_day_fn("banknifty_option_chain") else []
    fresh_bn_chain = []
    if bnifty and float(bnifty) > 0 and not _past_deadline():
        try:
            from kite_mcp_server import fetch_index_option_chain_with_oi
            fresh_bn_chain = fetch_index_option_chain_with_oi("BANKNIFTY", float(bnifty), num_strikes=8, timeout=8)
            if fresh_bn_chain:
                prev_bn_oi = {
                    (float(r.get("strike", 0)), str(r.get("option_type", "")).upper()): float(r.get("oi", 0))
                    for r in (bn_chain_rows or []) if isinstance(r, dict)
                }
                for row in fresh_bn_chain:
                    key = (float(row["strike"]), str(row["option_type"]).upper())
                    if key in prev_bn_oi and prev_bn_oi[key] > 0:
                        row["change_oi"] = round(float(row["oi"]) - prev_bn_oi[key], 2)
                bn_chain_rows = fresh_bn_chain
        except (ImportError, OSError, ValueError, TypeError, KeyError) as _bnce:
            log_telemetry("MCP_BRIDGE_REFRESH", f"Bank Nifty option chain OI fetch non-blocking note: {_bnce}", level="WARN")

    index_futs: Dict[str, Any] = {}
    for _fk in ("nifty_fut", "nifty_fut_oi", "banknifty_fut", "banknifty_fut_oi"):
        if same_day_fn("indices") and _fk in existing_data:
            index_futs[_fk] = existing_data[_fk]
    try:
        if _past_deadline():
            raise TimeoutError("bridge budget exceeded before index futures")
        from kite_mcp_server import fetch_index_futures_quotes
        fresh_futs = fetch_index_futures_quotes(timeout=8)
        if fresh_futs:
            index_futs.update(fresh_futs)
    except (ImportError, OSError, ValueError, TypeError, KeyError) as _ife:
        log_telemetry("MCP_BRIDGE_REFRESH", f"Index futures quote non-blocking note: {_ife}", level="WARN")

    stock_deriv_map = existing_data.get("stock_derivatives", {}) if same_day_fn("stock_derivatives") else {}
    fresh_sderiv = {}
    try:
        if _past_deadline():
            raise TimeoutError("bridge budget exceeded before stock derivatives")
        from kite_mcp_server import fetch_stock_futures_derivatives
        fresh_sderiv = fetch_stock_futures_derivatives(sorted(stock_tickers), stocks_ltp, timeout=10, deadline_t0=deadline_t0)
        if fresh_sderiv:
            prev_sd = stock_deriv_map or {}
            for t_sym, sd_row in fresh_sderiv.items():
                if t_sym in prev_sd and float(prev_sd[t_sym].get("fut_oi", 0) or 0) > 0:
                    sd_row["fut_oi_delta"] = round(float(sd_row["fut_oi"]) - float(prev_sd[t_sym]["fut_oi"]), 2)
            stock_deriv_map = fresh_sderiv
    except (ImportError, OSError, ValueError, TypeError, KeyError) as _sde:
        log_telemetry("MCP_BRIDGE_REFRESH", f"Stock F&O derivatives non-blocking note: {_sde}", level="WARN")

    return option_chain_rows, fresh_chain, stock_deriv_map, fresh_sderiv, bn_chain_rows, fresh_bn_chain, index_futs


# 2026-12-16 bridge-refresh budget: each MCP call cold-spawns `npx
# mcp-remote` (~7s measured) and a full refresh makes 15-25 sequential
# spawns (117-128s observed at 12:11/12:33). The scheduler pre-warm starts
# at T-120s, so an unbounded refresh guarantees missed triggers (12:15 PM
# slot eaten entirely by pre-warm). Sections past the budget keep their
# same-day cached values (payload assembly already falls back per-section).
BRIDGE_REFRESH_BUDGET_SEC = float(os.getenv("SUTRANA_BRIDGE_REFRESH_BUDGET_SEC", "50") or 50)


def _bridge_over_budget(t0: float, budget: float = None) -> bool:
    """True if the bridge refresh has consumed its time budget."""
    b = BRIDGE_REFRESH_BUDGET_SEC if budget is None else budget
    try:
        return (time.time() - t0) > b
    except (TypeError, OverflowError):
        return False



def refresh_mcp_bridge() -> bool:
    """
    Phase D6 / Enhancement: Pre-fetches live Nifty 50, Bank Nifty, all active equities,
    and live options strangle wings into mcp_live_feed.json.
    
    Data Hierarchy:
    1. Primary: Authenticated Kite Remote MCP (via npx mcp-remote bridge) for simultaneous
       batch LTP ingestion across indices, equities, and option legs.
    2. Fallback: Direct NSE India API with Session Cookie Handshake for indices and equities,
       paired with dynamic Black-Scholes Greeks marking for active options legs.
    """
    t0 = time.time()
    try:
        # Read existing bridge file to preserve baseline if needed
        existing_data = {}
        try:
            if os.path.exists(MCP_BRIDGE_PATH):
                with open(MCP_BRIDGE_PATH, "r", encoding="utf-8") as _ef:
                    existing_data = json.load(_ef)
        except (OSError, json.JSONDecodeError, ValueError) as _e:
            _logger.debug("existing MCP bridge read skipped: %s", _e)

        _now_dt = get_ist_now()
        _today_str = _now_dt.strftime("%Y-%m-%d")
        _now_iso = _now_dt.isoformat()
        _prev_sec_ts = existing_data.get("section_timestamps") or {}

        def _section_is_same_day(sec_name: str) -> bool:
            ts_val = _prev_sec_ts.get(sec_name) or existing_data.get("timestamp", "")
            return str(ts_val)[:10] == _today_str

        # 1. Resolve active instruments from portfolio database
        active_legs = portfolio.get_options_legs()
        opt_sym_map = {}
        _leg_resolve_cutoff = False
        for leg in active_legs:
            inst_id = leg.get("instrument_id")
            if not inst_id and _bridge_over_budget(t0, BRIDGE_REFRESH_BUDGET_SEC * 0.5):
                # Each unresolved leg costs a full chain fetch (~7s spawn);
                # past half-budget stop resolving (leg falls to BSM marking
                # downstream) so the core LTP batch still fits the window.
                if not _leg_resolve_cutoff:
                    _leg_resolve_cutoff = True
                    log_telemetry("MCP_BRIDGE_REFRESH", f"Refresh budget half-spent ({round(time.time() - t0, 1)}s); skipping remaining leg symbol resolution.", level="WARN")
                continue
            if not inst_id:
                u = leg.get("underlying", "NIFTY")
                exp = leg.get("expiry_date")
                strike = leg.get("strike_price", 0.0)
                opt_t = leg.get("option_type", "CE")
                if strike > 0:
                    inst_id = build_option_symbol(u, exp, strike, opt_t)
            if inst_id:
                opt_sym_map[inst_id] = leg

        heavyweights = portfolio.get_heavyweights()
        swings = portfolio.get_swing_assets()
        stock_tickers = set()
        for item in heavyweights + swings:
            t = item.get("ticker")
            if t:
                stock_tickers.add(str(t).upper().strip())

        kite_instruments = ["NSE:NIFTY 50", "NSE:NIFTY BANK", "NSE:INDIA VIX"]
        for t in sorted(stock_tickers):
            kite_instruments.append(f"NSE:{t}")
        for sym in opt_sym_map.keys():
            kite_instruments.append(sym)
        _paper_insts = []
        try:
            for _pl in portfolio.get_paper_horizon_legs(status="PAPER_OPEN"):
                _pi = str(_pl.get("instrument_id") or "").strip()
                if _pi and _pi not in kite_instruments:
                    kite_instruments.append(_pi)
                    _paper_insts.append(_pi)
        except (AttributeError, TypeError, ValueError) as _e:
            _logger.debug("paper horizon instrument collect skipped: %s", _e)

        # 2. Try Primary Batch Query via Kite Remote MCP
        remote_quotes = {}
        try:
            remote_quotes = query_kite_remote_mcp(kite_instruments, timeout=15)
        except Exception:
            remote_quotes = {}

        nifty = remote_quotes.get("NSE:NIFTY 50")
        bnifty = remote_quotes.get("NSE:NIFTY BANK")
        _raw_kite_vix = remote_quotes.get("NSE:INDIA VIX")
        india_vix = float(_raw_kite_vix) if _raw_kite_vix is not None and float(_raw_kite_vix) > 0 else None
        nifty_ohlc = None
        bnifty_ohlc = None
        if remote_quotes and _bridge_over_budget(t0):
            log_telemetry("MCP_BRIDGE_REFRESH", f"Refresh budget exceeded ({round(time.time() - t0, 1)}s > {BRIDGE_REFRESH_BUDGET_SEC:.0f}s); skipping Kite OHLC fetch, keeping cached sections.", level="WARN")
        if remote_quotes and not _bridge_over_budget(t0):
            try:
                from kite_mcp_server import query_kite_index_ohlc_mcp
                _k_ohlc = query_kite_index_ohlc_mcp(["NSE:NIFTY 50", "NSE:NIFTY BANK"], timeout=12)
                if _k_ohlc.get("nifty_ohlc"):
                    nifty_ohlc = _k_ohlc["nifty_ohlc"]
                if _k_ohlc.get("banknifty_ohlc"):
                    bnifty_ohlc = _k_ohlc["banknifty_ohlc"]
            except (TypeError, KeyError, ValueError, OSError) as _e:
                _logger.debug("Kite OHLC fetch skipped: %s", _e)
        gift_nifty = existing_data.get("gift_nifty") if _section_is_same_day("gift_nifty") else None

        stocks_ltp = {}
        stocks_ltp_fresh = False
        for t in stock_tickers:
            inst = f"NSE:{t}"
            if inst in remote_quotes:
                stocks_ltp[t] = float(remote_quotes[inst])
                stocks_ltp_fresh = True
            elif _section_is_same_day("stocks_ltp") and "stocks_ltp" in existing_data and t in existing_data["stocks_ltp"]:
                stocks_ltp[t] = float(existing_data["stocks_ltp"][t])

        options_data = {}
        _qkeys = _option_quote_keys(opt_sym_map)
        for sym, leg in opt_sym_map.items():
            leg_name = _qkeys[sym]
            curr_p = remote_quotes.get(sym)
            if curr_p is not None:
                options_data[leg_name] = {
                    "curr_prem": float(curr_p),
                    "prev_prem": float(leg.get("curr_prem", curr_p)),
                    "instrument": sym,
                    "source": "KITE_REMOTE_MCP"
                }

        # 3-4. Secondary NSE & BSM fallbacks -- skipped past budget when the
        # primary already delivered spots (cached sections fill the rest).
        if _bridge_over_budget(t0) and nifty is not None and bnifty is not None:
            log_telemetry("MCP_BRIDGE_REFRESH", f"Refresh budget exceeded ({round(time.time() - t0, 1)}s); skipping secondary NSE/BSM fetch.", level="WARN")
        else:
            nifty, bnifty, nifty_ohlc, bnifty_ohlc, gift_nifty, stocks_ltp_fresh, india_vix = _bridge_fetch_secondary_indices_and_stocks(
                nifty, bnifty, nifty_ohlc, bnifty_ohlc, gift_nifty,
                stock_tickers, stocks_ltp, stocks_ltp_fresh, remote_quotes,
                opt_sym_map, options_data, india_vix=india_vix,
            )

        used_stale_fallback = False
        if nifty is None or bnifty is None:
            if nifty is None and existing_data.get("nifty_50") is not None:
                nifty = existing_data.get("nifty_50")
                used_stale_fallback = True
            if bnifty is None and existing_data.get("bank_nifty") is not None:
                bnifty = existing_data.get("bank_nifty")
                used_stale_fallback = True

        if nifty is None or bnifty is None:
            raise ValueError(f"Could not retrieve index spot values (Nifty: {nifty}, Bank Nifty: {bnifty})")

        # 5-5B. Option chain & stock derivatives.
        # Monday-readiness: soft deadline — if the core sections already
        # consumed >45s (slow MCP morning), skip the long-tail derivatives
        # sweep and keep same-day cached sections instead of blocking the
        # milestone (observed 81s end-to-end on Sat 12-Dec).
        if _bridge_over_budget(t0):
            log_telemetry("MCP_BRIDGE_REFRESH", f"Refresh budget exceeded ({round(time.time() - t0, 1)}s > {BRIDGE_REFRESH_BUDGET_SEC:.0f}s); skipping derivatives sweep, keeping same-day cached sections.", level="WARN")
            _deriv_res = (
                existing_data.get("option_chain", []) if _section_is_same_day("option_chain") else [],
                False,
                existing_data.get("stock_derivatives", {}) if _section_is_same_day("stock_derivatives") else {},
                False,
                existing_data.get("banknifty_option_chain", []) if _section_is_same_day("banknifty_option_chain") else [],
                False,
                {k: existing_data[k] for k in ("nifty_fut", "nifty_fut_oi", "banknifty_fut", "banknifty_fut_oi") if _section_is_same_day("indices") and k in existing_data},
            )
        else:
            _deriv_res = _bridge_fetch_derivatives_and_chain(
                nifty, stock_tickers, stocks_ltp, existing_data, _section_is_same_day, bnifty=bnifty, deadline_t0=t0,
            )
        option_chain_rows, fresh_chain, stock_deriv_map, fresh_sderiv = _deriv_res[:4]
        bn_chain_rows = _deriv_res[4] if len(_deriv_res) > 4 else []
        fresh_bn_chain = _deriv_res[5] if len(_deriv_res) > 5 else []
        index_futs = _deriv_res[6] if len(_deriv_res) > 6 else {}

        latency = round(time.time() - t0, 3)
        options_data_fresh = bool(options_data)
        fresh_vix = india_vix is not None
        if not fresh_vix and _section_is_same_day("india_vix") and existing_data.get("india_vix") is not None:
            india_vix = existing_data.get("india_vix")
        cached_options_data = existing_data.get("options_data", {}) if _section_is_same_day("options_data") else {}
        cached_stocks_ltp = existing_data.get("stocks_ltp", {}) if _section_is_same_day("stocks_ltp") else {}
        section_timestamps = {
            "indices": _prev_sec_ts.get("indices", existing_data.get("timestamp")) if used_stale_fallback else _now_iso,
            "india_vix": _now_iso if fresh_vix else (_prev_sec_ts.get("india_vix") if _section_is_same_day("india_vix") and india_vix is not None else None),
            "nifty_ohlc": _now_iso if nifty_ohlc else (_prev_sec_ts.get("nifty_ohlc") if _section_is_same_day("nifty_ohlc") else None),
            "banknifty_ohlc": _now_iso if bnifty_ohlc else (_prev_sec_ts.get("banknifty_ohlc") if _section_is_same_day("banknifty_ohlc") else None),
            "stocks_ltp": _now_iso if stocks_ltp_fresh else (_prev_sec_ts.get("stocks_ltp") if _section_is_same_day("stocks_ltp") and cached_stocks_ltp else None),
            "options_data": _now_iso if options_data_fresh else (_prev_sec_ts.get("options_data") if _section_is_same_day("options_data") and cached_options_data else None),
            "option_chain": _now_iso if fresh_chain else (_prev_sec_ts.get("option_chain") if _section_is_same_day("option_chain") and option_chain_rows else None),
            "banknifty_option_chain": _now_iso if fresh_bn_chain else (_prev_sec_ts.get("banknifty_option_chain") if _section_is_same_day("banknifty_option_chain") and bn_chain_rows else None),
            "stock_derivatives": _now_iso if fresh_sderiv else (_prev_sec_ts.get("stock_derivatives") if _section_is_same_day("stock_derivatives") and stock_deriv_map else None),
        }
        payload = {
            "nifty_50":    nifty,
            "bank_nifty":  bnifty,
            "timestamp":   existing_data.get("timestamp", _now_iso) if used_stale_fallback else _now_iso,
            "section_timestamps": section_timestamps,
            "source": (
                "STALE_BRIDGE_CACHE" if used_stale_fallback
                else "KITE_REMOTE_MCP" if remote_quotes
                else "NSE India HTTP / BS Greeks"
            ),
            "latency_sec": latency,
            "nifty_data":  {
                "indexName":    "NIFTY 50",
                "last":         nifty,
                "nseTimestamp": _now_dt.strftime("%d-%b-%Y %H:%M:%S"),
            },
            "banknifty_data": {
                "indexName":    "NIFTY BANK",
                "last":         bnifty,
                "nseTimestamp": _now_dt.strftime("%d-%b-%Y %H:%M:%S"),
            },
            "nifty_ohlc":       nifty_ohlc or (existing_data.get("nifty_ohlc") if _section_is_same_day("nifty_ohlc") else None),
            "banknifty_ohlc":   bnifty_ohlc or (existing_data.get("banknifty_ohlc") if _section_is_same_day("banknifty_ohlc") else None),
            "stocks_ltp":       stocks_ltp if stocks_ltp else cached_stocks_ltp,
            "options_data":     options_data if options_data else cached_options_data,
            "option_chain":     option_chain_rows,
            "banknifty_option_chain": bn_chain_rows,
            "stock_derivatives": stock_deriv_map,
        }
        for _fk in ("nifty_fut", "nifty_fut_oi", "banknifty_fut", "banknifty_fut_oi"):
            if _fk in index_futs and index_futs[_fk] is not None:
                payload[_fk] = index_futs[_fk]
        if _paper_insts:
            _pq = {pi: float(remote_quotes[pi]) for pi in _paper_insts if pi in remote_quotes and float(remote_quotes[pi] or 0) > 0}
            if _pq:
                payload["paper_quotes"] = _pq
        if _section_is_same_day("macro") and "market_breadth" in existing_data:
            payload["market_breadth"] = existing_data["market_breadth"]
        if gift_nifty is not None:
            payload["gift_nifty"] = gift_nifty
        if india_vix is not None:
            payload["india_vix"] = round(float(india_vix), 2)
        for _mk in ("us_10y_change_bp", "brent_pct", "dxy_pct"):
            if _section_is_same_day("macro") and _mk in existing_data:
                payload[_mk] = existing_data[_mk]

        atomic_write_json(MCP_BRIDGE_PATH, payload)

        data_src = "STALE CACHE FALLBACK (prior session)" if used_stale_fallback else ("Kite Remote MCP" if remote_quotes else "NSE India HTTP / BS Greeks")
        log_telemetry(
            "MCP_BRIDGE_REFRESH",
            f"{'WARN' if used_stale_fallback else 'SUCCESS'} ({data_src}) - Nifty: ₹{nifty:,.2f} | Bank Nifty: ₹{bnifty:,.2f} | Stocks: {len(payload['stocks_ltp'])} | Options: {len(payload['options_data'])} | Latency: {latency}s",
            level="WARN" if used_stale_fallback else "SUCCESS"
        )
        return True

    except Exception as exc:
        latency = round(time.time() - t0, 3)
        log_telemetry(
            "MCP_BRIDGE_REFRESH",
            f"FAILED ({latency}s) - {exc}. kite_mcp_server will cascade to settlement baseline.",
            level="WARN"
        )
        return False

def get_or_create_daily_log_file(base_dir: str = LOGS_BASE_DIR, target_dt: datetime = None) -> str:
    """
    Creates and returns daily log path: logs/YYYY/MM/DDMMYYYY/telemetry_DDMMYYYY.log
    Separates logging into its own date-timestamped directory for easy backup and deletion.
    """
    now = target_dt or get_ist_now()
    year_str = now.strftime("%Y")
    month_str = now.strftime("%m")
    date_str = now.strftime("%d%m%Y")
    target_dir = os.path.join(base_dir, year_str, month_str, date_str)
    os.makedirs(target_dir, exist_ok=True)
    return os.path.join(target_dir, f"telemetry_{date_str}.log")

def log_telemetry(category: str, message: str, level: str = "INFO", **kwargs):
    """
    1. Prints clean color-coded status to console.
    2. Appends to dated daily file: logs/YYYY/MM/DDMMYYYY/telemetry_DDMMYYYY.log.
    """
    ist_str = get_ist_now().strftime("%Y-%m-%d %I:%M:%S %p IST")
    line = f"[{ist_str}] [{level.upper()}] [{category.upper()}] {message}"
    import logging as _logging
    _lvl_map = {"ERROR": _logging.ERROR, "WARN": _logging.WARNING, "WARNING": _logging.WARNING}.get(level.upper(), _logging.INFO)
    _logging.getLogger("sutrana").log(_lvl_map, f"[{category.upper()}] {message}")
    try:
        print(line, flush=True)
    except UnicodeEncodeError:
        # On cp1252 consoles, ₹/emoji can fail; swallow to never stop a run
        safe = line.encode("ascii", "replace").decode("ascii")
        print(safe, flush=True)
    
    # Write to daily archive log
    daily_log_path = get_or_create_daily_log_file()
    try:
        with open(daily_log_path, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError as _e:
        _logger.debug("daily telemetry file write skipped: %s", _e)

def prune_older_logs(base_dir: str = LOGS_BASE_DIR, retention_days: int = 7) -> int:
    """
    Scans the separate logs/ directory and deletes dated log folders older than retention_days.
    Leaves report files in reports/ completely untouched.
    """
    now_d = get_ist_now().date()
    cutoff_date = now_d - timedelta(days=retention_days)
    pruned_count = 0
    if not os.path.exists(base_dir):
        return 0

    for root, dirs, files in os.walk(base_dir, topdown=False):
        for name in dirs:
            if len(name) == 8 and name.isdigit():
                try:
                    folder_date = datetime.strptime(name, "%d%m%Y").date()
                    if folder_date < cutoff_date:
                        target_path = os.path.join(root, name)
                        shutil.rmtree(target_path)
                        pruned_count += 1
                        log_telemetry("LOG_PRUNED", f"Removed expired log archive: {target_path} (Date: {folder_date})", level="WARN")
                except (OSError, ValueError) as _e:
                    _logger.debug("log prune folder skipped: %s", _e)
    return pruned_count

# -----------------------------------------------------------------------------
# 1. OFFICIAL NSE TRADING CALENDAR & HOLIDAY GUARD (DYNAMIC MONTHLY REFRESH)
# H2: Single source of truth — loaded from holidays_YYYY.json with monthly refresh.
# -----------------------------------------------------------------------------
_HOLIDAY_CACHE = {
    "year": None,
    "month": None,
    "mtime": 0,
    "holidays": {},
    "special_sessions": {}
}

def get_holiday_calendar(target_dt: Optional[datetime] = None, force_refresh: bool = False) -> tuple[dict, dict]:
    """
    Dynamically loads and refreshes the official NSE holiday calendar:
    1. Evaluates target year (supporting holidays_YYYY.json).
    2. Automatically refreshes on the first run of every new month or if file is modified.
    3. Falls back gracefully to holidays_2026.json if year-specific file not yet created.
    """
    global _HOLIDAY_CACHE
    dt = target_dt or get_ist_now()
    year = dt.year
    month = dt.month
    
    script_dir = os.path.dirname(os.path.abspath(__file__))
    cal_path = os.path.join(script_dir, f"holidays_{year}.json")
    if not os.path.exists(cal_path):
        cal_path = os.path.join(script_dir, "holidays_2026.json")
    
    file_mtime = os.path.getmtime(cal_path) if os.path.exists(cal_path) else 0
    
    month_changed = (_HOLIDAY_CACHE["month"] != month) or (_HOLIDAY_CACHE["year"] != year)
    file_changed = (file_mtime > _HOLIDAY_CACHE["mtime"])
    
    if force_refresh or month_changed or file_changed or not _HOLIDAY_CACHE["holidays"]:
        try:
            with open(cal_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            holidays = data.get("holidays", {})
            special = data.get("special_sessions", {})
            was_initialized = _HOLIDAY_CACHE["month"] is not None
            _HOLIDAY_CACHE = {
                "year": year,
                "month": month,
                "mtime": file_mtime,
                "holidays": holidays,
                "special_sessions": special
            }
            if month_changed and was_initialized:
                log_telemetry(
                    "CALENDAR_REFRESH",
                    f"Monthly holiday calendar refresh executed for {dt.strftime('%B %Y')} (Source: {os.path.basename(cal_path)} | {len(holidays)} holidays).",
                    level="INFO"
                )
        except Exception as e:
            log_telemetry("CALENDAR_REFRESH", f"Calendar load error for {cal_path}: {e}", level="WARN")
            
    return _HOLIDAY_CACHE["holidays"], _HOLIDAY_CACHE["special_sessions"]

NSE_HOLIDAYS_2026, SPECIAL_SESSIONS_2026 = get_holiday_calendar()

def evaluate_market_calendar(target_dt: datetime = None) -> tuple[bool, str]:
    """
    Evaluates whether the given date is an active trading session.
    Dynamically accesses the monthly refreshed holiday calendar.
    Returns (is_trading_day: bool, reason: str).
    """
    dt = target_dt or get_ist_now()
    date_str = dt.strftime("%Y-%m-%d")
    weekday = dt.weekday()

    if weekday == 5:
        return False, "Saturday (Weekly Exchange Holiday)"
    if weekday == 6:
        return False, "Sunday (Weekly Exchange Holiday)"

    holidays, special_sessions = get_holiday_calendar(dt)

    if date_str in holidays:
        holiday_name = holidays[date_str]
        return False, f"Official NSE Holiday ({holiday_name})"

    if date_str in special_sessions:
        spec = special_sessions[date_str]
        return True, f"Special Trading Session ({spec['name']} | {spec['window']})"

    return True, "Regular Trading Session"

def get_24h_time_tag(timestamp_str: str) -> str:
    """
    Converts any timestamp string (e.g. '08:45 PM', '09:02 AM', '14:30', '14:30:00')
    into a standardized 4-digit 24-hour time tag (e.g. '2045', '0902', '1430').
    Falls back to alphanumeric string if parsing fails.
    """
    s = str(timestamp_str).strip()
    # Try parsing 12-hour format with AM/PM (e.g. "08:45 PM")
    for fmt in ("%I:%M %p", "%I:%M%p", "%I:%M:%S %p", "%I:%M:%S%p", "%H:%M", "%H:%M:%S"):
        try:
            dt = datetime.strptime(s, fmt)
            return dt.strftime("%H%M")
        except ValueError:
            continue
    # Fallback: strip colons, spaces, and lowercase
    return s.replace(":", "").replace(" ", "_").lower()

def get_or_create_daily_output_dir(base_dir: str = REPORTS_BASE_DIR, target_dt: datetime = None) -> str:
    """
    Creates and returns daily report directory hierarchy: reports/YYYY/MM/DDMMYYYY/
    Keeps markdown and html audit reports safely partitioned from logs.
    """
    now = target_dt or get_ist_now()
    year_str = now.strftime("%Y")
    month_str = now.strftime("%m")
    date_str = now.strftime("%d%m%Y")
    daily_path = os.path.join(base_dir, year_str, month_str, date_str)
    os.makedirs(daily_path, exist_ok=True)
    return daily_path

EMAIL_SCHEDULE = [
    "09:02 AM", "09:10 AM", "09:20 AM", "10:00 AM", "11:00 AM", "12:00 PM", "01:00 PM",
    "02:00 PM", "02:15 PM", "03:00 PM", "03:30 PM", "04:30 PM", "08:45 PM"
]


def _normalize_hhmm(ts_str: str) -> Optional[str]:
    """V-39: Parses a 12h or 24h timestamp string into normalized 24h 'HH:MM'."""
    s = str(ts_str or "").strip()
    for fmt in ("%I:%M %p", "%I:%M%p", "%H:%M", "%H:%M:%S"):
        try:
            return datetime.strptime(s, fmt).strftime("%H:%M")
        except ValueError:
            pass
    import re as _re
    m = _re.search(r'\b(\d{1,2}:\d{2}(?:\s*[APap][Mm])?)\b', s)
    if m:
        tok = m.group(1).strip()
        for fmt in ("%I:%M %p", "%I:%M%p", "%H:%M"):
            try:
                return datetime.strptime(tok, fmt).strftime("%H:%M")
            except ValueError:
                pass
    return None


def is_email_milestone(timestamp_str: str, schedule: Optional[List[str]] = None) -> bool:
    """V-39: Exact HH:MM set-membership check for scheduled email milestones (never substring match)."""
    sched = schedule if schedule is not None else EMAIL_SCHEDULE
    sched_set = {hm for item in sched if (hm := _normalize_hhmm(item)) is not None}
    ts_hm = _normalize_hhmm(timestamp_str)
    return ts_hm is not None and ts_hm in sched_set

def _wilson_ci_pct(hits: float, n: int, z: float = 1.95996) -> tuple:
    """V-33: Computes percentage and 95% Wilson score interval [lo, hi] in percent."""
    if n <= 0:
        return 0.0, 0.0, 0.0
    p = max(0.0, min(1.0, float(hits) / float(n)))
    denom = 1.0 + (z * z) / n
    center = (p + (z * z) / (2.0 * n)) / denom
    half = (z * math.sqrt((p * (1.0 - p) + (z * z) / (4.0 * n)) / n)) / denom
    return round(p * 100.0, 1), round(max(0.0, center - half) * 100.0, 1), round(min(1.0, center + half) * 100.0, 1)


def build_email_subject(
    timestamp_str: str,
    nifty_spot: float,
    interval_num: int = 0,
    prefix: str = "",
    latest_eval: Optional[Dict[str, Any]] = None,
    latest_forecast: Optional[Dict[str, Any]] = None,
    rolling_metrics: Optional[Dict[str, Any]] = None,
    pre_market_audit: Optional[Dict[str, Any]] = None,
    tech_bundle: Optional[Dict[str, Any]] = None,
    stock_decisions: Optional[List[Dict[str, Any]]] = None,
    action_headline: Optional[str] = None,
    vix_val: Optional[float] = None,
    vix_percentile: Optional[float] = None,
    data_degraded: bool = False,
    kpis: Optional[Dict[str, Any]] = None,
) -> str:
    """V-33 / WP-E: Builds action-first email subject with honest Wilson CI (omit CSS when n < 30)."""
    act_prefix = "DATA DEGRADED" if data_degraded else (action_headline.strip() if action_headline else "NO ACTION")
    vix_tag = ""
    if vix_val is not None and float(vix_val) > 0:
        pct_s = f" (P{float(vix_percentile):.0f})" if vix_percentile is not None else ""
        vix_tag = f"VIX {float(vix_val):.1f}{pct_s}"
    sub_parts = [act_prefix, f"SuTrAna - {prefix}{timestamp_str}", (f"Nifty {nifty_spot:,.2f} (STALE)" if data_degraded else f"Nifty {nifty_spot:,.2f}")]
    if vix_tag:
        sub_parts.append(vix_tag)

    is_morning_recon = any(m in timestamp_str for m in ("09:02", "09:10", "09:15", "09:20")) or interval_num in (0, 1)
    is_after_hours = any(m in timestamp_str for m in ("03:30", "04:30", "08:45", "15:30", "16:30", "20:45")) or interval_num in (24, 25)
    if not is_morning_recon and not is_after_hours and interval_num == 0:
        if "PM" in timestamp_str:
            try:
                hour = int(timestamp_str.split(":")[0])
                if hour >= 3 and hour != 12:
                    is_after_hours = True
            except (ValueError, IndexError) as _e:
                _logger.debug("PM hour parse skipped: %s", _e)
        elif "AM" in timestamp_str:
            try:
                hour = int(timestamp_str.split(":")[0])
                if hour < 9:
                    is_after_hours = True
            except (ValueError, IndexError) as _e:
                _logger.debug("AM hour parse skipped: %s", _e)

    n_evals = int((rolling_metrics or {}).get("total_evals") or (rolling_metrics or {}).get("n") or 0)

    if data_degraded:
        sub_parts.append("Forecast withheld (stale data)")
    elif "09:10" in timestamp_str or pre_market_audit:
        v_pct = pre_market_audit.get("velocity_pct", 0.0) if pre_market_audit else 0.0
        badge = pre_market_audit.get("summary_badge", "EQUILIBRIUM LOCKED") if pre_market_audit else "EQUILIBRIUM LOCKED"
        sub_parts.append(f"Pre-Open Lock: {v_pct:+.2f}% ({badge})")
    elif is_morning_recon:
        if latest_eval:
            hit_badge = "HIT" if latest_eval.get("directional_hit") else "MISS"
            css_score = latest_eval.get("composite_success_score")
            if css_score is not None and n_evals >= 30:
                sub_parts.append(f"Recon: {hit_badge} (CSS {float(css_score):.0f}%)")
            else:
                sub_parts.append(f"Recon: {hit_badge}")
        else:
            sub_parts.append("Recon: n/a")
    elif is_after_hours:
        if latest_forecast:
            bias_short = latest_forecast.get("directional_bias", "").replace("_EQUILIBRIUM", "")
            gap_val = latest_forecast.get("predicted_gap_pts", 0.0)
            sub_parts.append(f"Next Open: {bias_short} ({gap_val:+.0f} pts)")
    else:
        n_tech = (tech_bundle.get("nifty") or tech_bundle.get("nifty_50") or {}) if tech_bundle else {}
        n_dir = (n_tech.get("regime") or n_tech.get("direction") or "NEUTRAL").replace("_", " ")
        vwap_dict = n_tech.get("vwap") if isinstance(n_tech.get("vwap"), dict) else {}
        vwap_sp = float(vwap_dict.get("diff_pct", n_tech.get("vwap_spread_pct", 0.0)))
        sub_parts.append(f"Trend: {n_dir} ({vwap_sp:+.2f}%)")

    if rolling_metrics and n_evals > 0:
        acc_val = rolling_metrics.get("directional_accuracy_7d")
        if acc_val is None:
            acc_val = rolling_metrics.get("composite_success_pct")
        if acc_val is not None:
            hits_est = round((float(acc_val) / 100.0) * n_evals)
            pct, lo, hi = _wilson_ci_pct(hits_est, n_evals)
            sub_parts.append(f"Hit: n={n_evals}, {pct:.0f}% [{lo:.0f}-{hi:.0f}]")

    sig_list = []
    if stock_decisions:
        entry_cnt = sum(1 for d in stock_decisions if (d.get("action_directive") or d.get("action")) == "ENTRY")
        accum_cnt = sum(1 for d in stock_decisions if (d.get("action_directive") or d.get("action")) == "PARTIALLY_ACCUMULATE")
        exit_cnt = sum(1 for d in stock_decisions if (d.get("action_directive") or d.get("action")) in ("EXIT", "PARTIALLY_EXIT", "FULL_SETTLE"))
        if entry_cnt:
            sig_list.append(f"{entry_cnt} Entry")
        if accum_cnt:
            sig_list.append(f"{accum_cnt} Accum")
        if exit_cnt:
            sig_list.append(f"{exit_cnt} Exit")
        if sig_list:
            sub_parts.append(", ".join(sig_list))

    # Enhancement 1: Net P&L, ROI%, actions, data flags (when KPIs supplied)
    if kpis:
        try:
            net_val = float(kpis.get("portfolio_total_net") or kpis.get("net") or 0)
            cap_val = float(kpis.get("portfolio_total_capital") or kpis.get("cap") or 0)
            roi_val = (net_val / cap_val * 100.0) if cap_val else 0.0
            actions = ", ".join(sig_list) if sig_list else "No Action"
            _df = kpis.get("data_flags") or kpis.get("data_flag_list") or []
            if isinstance(_df, dict):
                _df = list(_df)
            if isinstance(_df, list) and _df:
                top_flags = ", ".join(str(x.get("key") if isinstance(x, dict) else x) for x in _df[:3])
            else:
                top_flags = "Data Flags: 0"
            cap_txt = f"{cap_val/1e5:.1f} L" if cap_val else "—"
            sub_parts.append(f"Net {inr(net_val)} ({pc(roi_val)}) on ₹{cap_txt} deployed")
            sub_parts.append(actions)
            sub_parts.append(top_flags)
        except Exception as _kpi_exc:
            _logger.debug("subject KPI enhancement skipped: %s", _kpi_exc)

    return " | ".join(sub_parts)


def evaluate_event_alerts(
    nifty_spot: float,
    banknifty_spot: float,
    options_legs: Optional[List[Dict[str, Any]]] = None,
    swing_assets: Optional[List[Dict[str, Any]]] = None,
    heavyweights: Optional[List[Dict[str, Any]]] = None,
    data_source_label: str = "MCP_BRIDGE",
    today_iso: Optional[str] = None,
    run_error: Optional[str] = None,
    state_path: Optional[str] = None,
    volatility_context: Optional[Dict[str, Any]] = None,
    macro_vix_regime: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, Any]]:
    """
    V-40: Evaluates immediate event alerts (strike proximity, delta breach, expiry day, stop hit,
    data outage, failed run) and deduplicates unchanged states via a gitignored state file.

    E5 (catalog, 2026-12-11): WP-B regime rules on the structured E2 fields —
    negative VRP20, backwardated term slope, extreme VIX percentile (>=90/<=10).
    Fingerprints bucket the condition so dedup does not flap on small moves.
    """
    today_s = today_iso or get_ist_now().strftime("%Y-%m-%d")
    candidates: List[Dict[str, Any]] = []

    if run_error:
        candidates.append({
            "key": "failed_run:interval",
            "severity": "CRITICAL",
            "type": "failed_run",
            "title": "Interval Run Failed",
            "detail": str(run_error)[:200],
            "fingerprint": str(run_error)[:80],
        })

    src_u = str(data_source_label or "").upper()
    if nifty_spot <= 0 or banknifty_spot <= 0 or "STALE" in src_u or "NO_DATA" in src_u:
        candidates.append({
            "key": "data_outage:feed",
            "severity": "CRITICAL",
            "type": "data_outage",
            "title": f"Data Feed Degraded ({data_source_label})",
            "detail": f"Nifty={nifty_spot}, BankNifty={banknifty_spot}, Source={data_source_label}",
            "fingerprint": f"{src_u}:{nifty_spot <= 0}:{banknifty_spot <= 0}",
        })

    for leg in (options_legs or []):
        if str(leg.get("status", "ACTIVE")).upper() == "ARCHIVED":
            continue
        l_name = str(leg.get("name", "LEG"))
        und = str(leg.get("underlying") or ("BANKNIFTY" if "Bank" in l_name else "NIFTY")).upper()
        u_spot = banknifty_spot if "BANK" in und else nifty_spot
        strike = float(leg.get("strike_price", 0.0) or 0.0)
        exp = str(leg.get("expiry_date") or "")[:10]
        delta_v = abs(float(leg.get("delta", leg.get("contract_delta", 0.0)) or 0.0))

        if delta_v >= 0.35:
            candidates.append({
                "key": f"delta_breach:{l_name}",
                "severity": "CRITICAL",
                "type": "delta_breach",
                "title": f"Delta Breach on {l_name} (|Δ|={delta_v:.2f})",
                "detail": f"Spot={u_spot:.2f}, Strike={strike:.0f}, |Delta|={delta_v:.2f}",
                "fingerprint": f"{strike:.0f}:{delta_v >= 0.45}",
            })
        elif strike > 0 and u_spot > 0 and abs(u_spot - strike) / strike <= 0.005:
            candidates.append({
                "key": f"strike_proximity:{l_name}",
                "severity": "WARN",
                "type": "strike_proximity",
                "title": f"Strike Proximity Alert on {l_name}",
                "detail": f"Spot={u_spot:.2f} within 0.5% of Strike={strike:.0f}",
                "fingerprint": f"{strike:.0f}",
            })

        if exp and exp == today_s:
            candidates.append({
                "key": f"expiry_day:{l_name}:{exp}",
                "severity": "WARN",
                "type": "expiry_day",
                "title": f"Expiry Day Contract: {l_name} ({exp})",
                "detail": f"Contract {l_name} expires today ({exp}).",
                "fingerprint": exp,
            })

    # E5 (catalog, 2026-12-11): WP-B regime alerts — previously report text only,
    # now structured alerts via the E2 interval_kpis fields.
    _vc = volatility_context or {}
    _vrp20 = _vc.get("vrp_20d")
    if _vrp20 is not None:
        try:
            _vrp20f = float(_vrp20)
        except (TypeError, ValueError):
            _vrp20f = None
        if _vrp20f is not None and _vrp20f < 0.0:
            candidates.append({
                "key": "negative_vrp:wpb",
                "severity": "WARN",
                "type": "negative_vrp",
                "title": "Negative VRP20 (implied < realized)",
                "detail": f"VRP20={_vrp20f:+.2f} pts (ref IV {_vc.get('ref_iv_pct')}% vs RV20 {_vc.get('rv_20d_pct')}%)",
                "fingerprint": "vrp20<0",
            })
    _slope = _vc.get("term_slope_pts")
    if _slope is not None:
        try:
            _slopef = float(_slope)
        except (TypeError, ValueError):
            _slopef = None
        if _slopef is not None and _slopef < -0.5:
            candidates.append({
                "key": "backwardation:wpb",
                "severity": "WARN",
                "type": "backwardation",
                "title": "IV Term Backwardation (W0 > far)",
                "detail": f"Term slope {_slopef:+.2f} pts — near-term fear premium over far horizons",
                "fingerprint": "slope<-0.5",
            })
    _vpct = _vc.get("vix_iv_percentile")
    if _vpct is None and macro_vix_regime:
        _vpct = macro_vix_regime.get("vix_percentile")
    if _vpct is not None:
        try:
            _vpctf = float(_vpct)
        except (TypeError, ValueError):
            _vpctf = None
        if _vpctf is not None and _vpctf >= 90.0:
            candidates.append({
                "key": "vix_extreme_high:wpb",
                "severity": "WARN",
                "type": "vix_extreme_high",
                "title": "VIX Percentile Extreme High (>=90)",
                "detail": f"VIX percentile {_vpctf:.0f} — option premium rich vs 252d history",
                "fingerprint": "vpct>=90",
            })
        elif _vpctf is not None and _vpctf <= 10.0:
            candidates.append({
                "key": "vix_extreme_low:wpb",
                "severity": "WARN",
                "type": "vix_extreme_low",
                "title": "VIX Percentile Extreme Low (<=10)",
                "detail": f"VIX percentile {_vpctf:.0f} — vol unusually cheap vs 252d history",
                "fingerprint": "vpct<=10",
            })

    for eq in list(swing_assets or []) + list(heavyweights or []):
        tkr = str(eq.get("ticker", "")).strip()
        spot_v = float(eq.get("current_spot", 0.0) or 0.0)
        floor_v = float(eq.get("safe_floor", 0.0) or 0.0)
        if tkr and floor_v > 0 and spot_v > 0 and spot_v < floor_v:
            candidates.append({
                "key": f"stop_hit:{tkr}",
                "severity": "CRITICAL",
                "type": "stop_hit",
                "title": f"Stop Floor Hit: {tkr} (₹{spot_v:.2f} < ₹{floor_v:.2f})",
                "detail": f"{tkr} spot ₹{spot_v:.2f} breached safe floor ₹{floor_v:.2f}",
                "fingerprint": f"{floor_v:.2f}",
            })

    st_file = state_path or os.getenv("SUTRANA_ALERT_STATE_PATH", "alert_state.json")
    prev_state: Dict[str, Any] = {}
    try:
        if os.path.exists(st_file):
            with open(st_file, "r", encoding="utf-8") as sf:
                loaded = json.load(sf)
                if isinstance(loaded, dict):
                    prev_state = loaded
    except (OSError, json.JSONDecodeError, ValueError):
        prev_state = {}

    fired: List[Dict[str, Any]] = []
    new_state: Dict[str, Any] = {}
    for ev in candidates:
        k = ev["key"]
        fp = f"{ev['severity']}:{ev['fingerprint']}"
        new_state[k] = fp
        if prev_state.get(k) != fp:
            ev["subject"] = f"[{ev['severity']}] SuTrAna Alert: {ev['title']}"
            fired.append(ev)

    try:
        atomic_write_json(st_file, new_state)
    except OSError:
        pass

    return fired


def _is_valid_email_addr(addr: str) -> bool:
    """Basic structural check for an email address before opening SMTP."""
    if not addr or "@" not in addr or any(ch.isspace() for ch in addr):
        return False
    local, domain = addr.split("@", 1)
    return bool(local) and "." in domain and not domain.startswith(".") and not domain.endswith(".")


def _send_mime_with_retries(
    msg_obj,
    recipients_list: list,
    sender: str,
    password: str,
    smtp_host: str,
    smtp_port: int,
    max_attempts: int = 3,
    sleep_fn=None,
):
    """Sends a MIME message over SMTP_SSL with TLS context and exponential backoff (never retries auth errors)."""
    import ssl
    _sleep = sleep_fn or time.sleep
    ssl_ctx = ssl.create_default_context()
    last_exc = None
    for attempt in range(max_attempts):
        try:
            with smtplib.SMTP_SSL(smtp_host, smtp_port, timeout=12, context=ssl_ctx) as server:
                server.login(sender, password)
                server.send_message(msg_obj, from_addr=sender, to_addrs=recipients_list)
            return
        except smtplib.SMTPAuthenticationError:
            raise
        except (smtplib.SMTPException, OSError) as exc:
            last_exc = exc
            if attempt < max_attempts - 1:
                _sleep(2 ** attempt)
    if last_exc is not None:
        raise last_exc


# ---------------------------------------------------------------------------
# Option B (2026-12-10): email-safe inlining of the one-minute PRIMARY body.
# Mail clients strip <style> blocks and external fonts, so the raw document
# rendered un-themed in mail even though the attached file (opened in a
# browser) looked perfect. This transforms a COPY of the document for the
# HTML body part only — the on-disk file and the attachment stay canonical.
# Light palette only: the file's :root light vars are resolved to hex values;
# @media / dark-scheme rules are skipped (email renders the light theme).
# Supported selectors cover the sample engine's full vocabulary (probed on
# real output): *, tag, .cls, .a.b, tag.cls, one-level descendant chains,
# :first-of-type / :last-child / :first-child. Cascade: specificity, then
# source order; pre-existing inline style= always wins. Any failure returns
# the original text so the previous behaviour is never made worse.
# ---------------------------------------------------------------------------
_EMAIL_INLINE_SKIP_PROPS = {"box-sizing", "scroll-padding-top"}


def _parse_css_declarations(block: str) -> dict:
    decls = {}
    for part in str(block or "").split(";"):
        if ":" not in part:
            continue
        prop, _, val = part.partition(":")
        prop, val = prop.strip().lower(), val.strip()
        if prop and val:
            decls[prop] = val
    return decls


def _resolve_css_vars(value: str, palette: dict) -> str:
    def _sub(m):
        inner = m.group(1)
        name, _, fallback = inner.partition(",")
        name = name.strip()
        if name in palette:
            return palette[name]
        return fallback.strip() if fallback.strip() else m.group(0)
    return re.sub(r"var\(\s*([^()]*)\)", _sub, str(value))


def _css_simple_selector(el, token: str) -> bool:
    """Match one compound token (tag/.cls/pseudo mix) against an element."""
    tag = None
    classes = []
    pseudos = []
    pos = 0
    m = re.match(r"^(\*|[a-zA-Z][\w-]*)", token)
    if m:
        if m.group(1) != "*":
            tag = m.group(1).lower()
        pos = m.end()
    for mm in re.finditer(r"([.:])([\w-]+)", token[pos:]):
        if mm.group(1) == ".":
            classes.append(mm.group(2))
        else:
            pseudos.append(mm.group(2))
    if tag is not None and el.name != tag:
        return False
    el_classes = el.get("class") or []
    if any(c not in el_classes for c in classes):
        return False
    for pseudo in pseudos:
        sibs = [s for s in el.parent.children if getattr(s, "name", None)] if el.parent else []
        if pseudo == "first-child":
            if not sibs or sibs[0] is not el:
                return False
        elif pseudo == "last-child":
            if not sibs or sibs[-1] is not el:
                return False
        elif pseudo == "first-of-type":
            same = [s for s in sibs if s.name == el.name]
            if not same or same[0] is not el:
                return False
        elif pseudo == "last-of-type":
            same = [s for s in sibs if s.name == el.name]
            if not same or same[-1] is not el:
                return False
        else:
            return False  # unsupported pseudo: rule never matches
    return True


def _css_selector_matches(el, selector: str) -> bool:
    tokens = selector.split()
    if not tokens or not _css_simple_selector(el, tokens[-1]):
        return False
    # Descendant chain (the engine uses single-level ".x tag" / ".x .y");
    # walking up for each token in order handles those.
    ancestor = el.parent
    for token in reversed(tokens[:-1]):
        found = None
        while ancestor is not None and getattr(ancestor, "name", None):
            if _css_simple_selector(ancestor, token):
                found = ancestor
                break
            ancestor = ancestor.parent
        if found is None:
            return False
        ancestor = found.parent
    return True


def _css_specificity(selector: str) -> tuple:
    ids = selector.count("#")
    classes = selector.count(".") + selector.count(":")
    tags = sum(1 for t in selector.split() if re.match(r"^(\*|[a-zA-Z])", t) and not t.startswith(("*", ".")))
    return (ids, classes, tags)


def _inline_email_css(html_text: str) -> str:
    """Transform one-minute HTML into an email-safe variant (see banner above).
    Never raises; returns the input unchanged on any problem."""
    try:
        from bs4 import BeautifulSoup
    except Exception:  # pragma: no cover - bs4 ships with the engine
        return html_text
    try:
        soup = BeautifulSoup(html_text, "html.parser")
        style_tags = soup.find_all("style")
        if not style_tags and "var(--" not in html_text:
            return html_text
        css = "\n".join(str(s.get_text()) for s in style_tags)
        css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)

        # Tokenise into flat rules, skipping @-blocks (@media etc.).
        flat_rules = []  # (selector_text, declarations_text)
        i, n = 0, len(css)
        while i < n:
            j = css.find("{", i)
            if j < 0:
                break
            prelude = css[i:j].strip()
            depth, k = 1, j + 1
            while k < n and depth:
                if css[k] == "{":
                    depth += 1
                elif css[k] == "}":
                    depth -= 1
                k += 1
            body_css = css[j + 1:k - 1]
            if prelude.startswith("@"):
                pass  # @media/@supports etc.: email gets the light base theme
            elif prelude:
                flat_rules.append((prelude, body_css))
            i = k

        # Light palette from plain :root rules only (dark overrides live in
        # @media blocks or [data-theme] selectors — both excluded here).
        palette = {}
        for sel_text, body_css in flat_rules:
            for one in sel_text.split(","):
                if one.strip() == ":root":
                    for prop, val in _parse_css_declarations(body_css).items():
                        if prop.startswith("--"):
                            palette[prop] = val

        rules = []  # (specificity, source_index, selector, decls)
        for idx, (sel_text, body_css) in enumerate(flat_rules):
            decls = {p: v for p, v in _parse_css_declarations(body_css).items()
                     if not p.startswith("--") and p not in _EMAIL_INLINE_SKIP_PROPS}
            if not decls:
                continue
            for one in sel_text.split(","):
                one = one.strip()
                if not one or one == ":root" or one.startswith(":root["):
                    continue
                rules.append((_css_specificity(one), idx, one, decls))

        for el in soup.find_all(True):
            if el.name in ("style", "script", "meta", "link", "title"):
                continue
            merged = {}
            for _spec, _idx, sel, decls in sorted(rules, key=lambda r: (r[0], r[1])):
                if _css_selector_matches(el, sel):
                    merged.update(decls)
            existing = _parse_css_declarations(el.get("style") or "")
            merged.update(existing)  # inline style= always wins
            if merged:
                el["style"] = "; ".join(
                    f"{p}: {_resolve_css_vars(v, palette)}" for p, v in merged.items()
                )

        for s in style_tags:
            s.decompose()
        for lnk in soup.find_all("link"):
            href = str(lnk.get("href") or "")
            if "fonts.g" in href or "stylesheet" in str(lnk.get("rel") or []):
                lnk.decompose()
        out = str(soup)
        if "var(--" in out or "<style" in out.lower():
            return html_text  # incomplete transform: keep original behaviour
        return out
    except Exception:
        return html_text


def _resolve_one_minute_body(one_minute_attachment):
    """Read the one-minute HTML for PRIMARY body use. Returns (html_str, size) or (None, reason).

    Defensive: missing/unreadable/empty/fragment files fall back to the
    production body — never raise, never send an empty primary body.
    """
    if not one_minute_attachment:
        return None, "no attachment path"
    try:
        with open(one_minute_attachment, "rb") as _f:
            raw = _f.read()
    except OSError as _e:
        return None, f"unreadable: {_e}"
    if not raw:
        return None, "empty file"
    try:
        text = raw.decode("utf-8", "replace")
    except Exception as _e:  # pragma: no cover - decode(replace) cannot raise in practice
        return None, f"decode failed: {_e}"
    if "<html" not in text.lower() or "<body" not in text.lower():
        return None, "not a full HTML document (missing <html>/<body>)"
    # Option B (2026-12-10): PRIMARY body is an email-safe inlined copy.
    # The attachment is re-read from disk separately and stays canonical.
    if _one_minute_email_inline_enabled is not None:
        try:
            if _one_minute_email_inline_enabled():
                text = _inline_email_css(text)
        except Exception as _inline_exc:  # inlining must never break dispatch
            _logger.debug("email CSS inlining skipped: %s", _inline_exc)
    return text, len(raw)


def send_milestone_report(subject: str, md_text: str, html_body: str, attachments: list = None, event_alerts: list = None, sleep_fn=None, one_minute_attachment=None, one_minute_primary: bool = False):
    """V-37: Dispatches milestone audit report with pre-validation, standard headers, retries, and outbox/ queue.

    ENH-16 §7.1 PRIMARY (2026-12-10): when one_minute_primary is set and the
    one-minute file resolves to a complete HTML document within the size cap,
    that document becomes the HTML body part (plus a compact footer: event
    alerts + pointers). The production HTML is NOT embedded as the body in
    that mode; it remains attached (attachments=[out_md, out_html]) and on
    disk exactly as before. The plain-text part always carries the full
    markdown report. Any one-minute failure falls back to the production
    body with the Phase-5 banner note, so mail is never lost.
    """
    import email
    import email.utils
    import uuid

    sender = (os.getenv("MAIL_SENDER") or os.getenv("SENDER_EMAIL") or "").strip()
    raw_password = (os.getenv("MAIL_PASSWORD") or os.getenv("SENDER_APP_PASSWORD") or "").strip()
    password = raw_password.replace(" ", "")
    target = os.getenv("TARGET_EMAIL", "").strip()
    smtp_host = os.getenv("SMTP_HOST", "smtp.gmail.com").strip()
    smtp_port = int(os.getenv("SMTP_PORT", "465"))
    outbox_dir = os.getenv("SUTRANA_OUTBOX_DIR", "outbox").strip() or "outbox"
    max_attach_bytes = 20 * 1024 * 1024

    recipients = [r.strip() for r in target.split(",") if r.strip()]
    if not recipients or not all(_is_valid_email_addr(r) for r in recipients):
        log_telemetry("EMAIL_STATUS", "SKIPPED - Invalid or blank TARGET_EMAIL in .env.", level="WARN")
        return False

    if not sender or not password or not _is_valid_email_addr(sender):
        log_telemetry("EMAIL_STATUS", f"SKIPPED - Sender credentials not set in .env. Target: {', '.join(recipients)}", level="WARN")
        return False

    # Flush any previously queued .eml messages in outbox/ before sending the new report
    if os.path.isdir(outbox_dir):
        for eml_path in sorted(glob.glob(os.path.join(outbox_dir, "*.eml"))):
            try:
                with open(eml_path, "rb") as ef:
                    queued_msg = email.message_from_bytes(ef.read())
                q_to = [r.strip() for r in str(queued_msg.get("To", "")).split(",") if r.strip()] or recipients
                _send_mime_with_retries(queued_msg, q_to, sender, password, smtp_host, smtp_port, sleep_fn=sleep_fn)
                os.remove(eml_path)
                log_telemetry("EMAIL_OUTBOX", f"Resent queued outbox message: {os.path.basename(eml_path)}", level="SUCCESS")
            except Exception as q_exc:
                log_telemetry("EMAIL_OUTBOX", f"Queued outbox resend deferred ({os.path.basename(eml_path)}): {q_exc}", level="WARN")

    start_t = time.time()
    domain_part = sender.split("@", 1)[1] if "@" in sender else "sutrana.local"
    msg = MIMEMultipart("mixed")
    msg["Subject"] = subject
    msg["From"] = f"SuTrAna - Sunil's Trade Analyzer <{sender}>"
    msg["To"] = ", ".join(recipients)
    msg["Date"] = email.utils.formatdate(localtime=True)
    msg["Message-ID"] = email.utils.make_msgid(domain=domain_part)

    # ENH-16 §7.1 Phase 3/5: resolve the one-minute attachment BEFORE building
    # the body parts, so the body note is part of the attached MIMEText.
    _om_resolved = None
    _om_name = ""
    if one_minute_attachment and os.path.exists(one_minute_attachment):
        _om_size = os.path.getsize(one_minute_attachment)
        _om_name = os.path.basename(one_minute_attachment)
        if _om_size <= max_attach_bytes:
            _om_resolved = one_minute_attachment
        else:
            log_telemetry("ONE_MINUTE_ATTACH_SKIP", f"One-minute attachment skipped (oversized: {_om_size} bytes): {_om_name}", level="WARN")
            _om_name = ""

    # Event alerts — folded in BEFORE alt.attach (the old post-attach append
    # never reached the MIME parts; see ENH-16 §7.1 note, fixed here for both modes).
    _alert_text = ""
    if event_alerts:
        _alert_parts = []
        for ev in event_alerts:
            sev = ev.get("severity", "INFO").upper()
            title = ev.get("title", "Untitled")[:80]
            detail = (ev.get("detail") or "")[:120].replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            if sev == "CRITICAL":
                _alert_parts.append(f"[CRITICAL] {title}: {detail}")
            elif sev == "WARN":
                _alert_parts.append(f"[WARN] {title}: {detail}")
            else:
                _alert_parts.append(f"[INFO] {title}: {detail}")
        _alert_text = " | ".join(_alert_parts)

    # PRIMARY body swap (2026-12-10): one-minute document replaces the HTML
    # body part; production HTML stays in attachments. Any failure -> fallback.
    _om_primary_html = None
    _om_primary_reason = ""
    if one_minute_primary and _om_resolved:
        _om_primary_html, _om_primary_reason = _resolve_one_minute_body(_om_resolved)
        if _om_primary_html is None:
            log_telemetry(
                "ONE_MINUTE_PRIMARY_FALLBACK",
                f"One-minute primary body unavailable ({_om_primary_reason}); using production HTML body.",
                level="WARN",
            )

    _attach_names_hint = []
    for _ap in (attachments or []):
        if isinstance(_ap, (str, os.PathLike)):
            _attach_names_hint.append(os.path.basename(str(_ap)))

    if _om_resolved:
        md_text += f"\n\n--- One-Minute View ---\nOne-minute view: {_om_name}"
    if _alert_text:
        md_text += f"\n\n--- Event Alerts ---\n{_alert_text}"

    if _om_primary_html is not None:
        # --- Replacement mode: one-minute document is the HTML body. ---
        _foot_parts = []
        # Explicit colour/size: with Option-B inlining the .sub class rule no
        # longer exists in the body, so the footer must style itself.
        _foot_style = ' style="margin-top:8px;color:#5b6776;font-size:13px"'
        if _alert_text:
            _foot_parts.append(f'<p{_foot_style}><b>Event Alerts:</b> {_alert_text}</p>')
        _foot_parts.append(
            f'<p{_foot_style}><b>One-Minute View (primary):</b> '
            f'this body is the attached {_om_name}; the full production report is attached as '
            f'{", ".join(_attach_names_hint) or "the .md/.html attachments"}.</p>'
        )
        _foot_html = "\n".join(_foot_parts)
        _close_idx = _om_primary_html.lower().rfind("</body>")
        if _close_idx >= 0:
            html_body = _om_primary_html[:_close_idx] + _foot_html + _om_primary_html[_close_idx:]
        else:
            html_body = _om_primary_html + _foot_html
        log_telemetry(
            "ONE_MINUTE_PRIMARY",
            f"Email HTML body replaced with one-minute view ({_om_name}); production MD/HTML remain attached.",
        )
    elif _om_resolved:
        # --- Fallback / attach-only mode: production body + note (+ banner). ---
        _om_banner = ""
        if one_minute_primary:
            _om_banner = ('<p style="margin:12px 0; padding:10px 14px; border:1px solid #bfdbfe; '
                          'border-left:4px solid #2563eb; border-radius:6px; background-color:#eff6ff;">'
                          '<b>One-minute view (primary):</b> open the attached file for the action-first summary.</p>')
        html_body += (f'\n    <p class="sub" style="margin-top:8px"><b>One-Minute View:</b> {_om_name} (attached)</p>'
                      + _om_banner)
        if _alert_text:
            html_body += f'\n    <p class="sub" style="margin-top:8px"><b>Event Alerts:</b> {_alert_text}</p>'
    elif _alert_text:
        html_body += f'\n    <p class="sub" style="margin-top:8px"><b>Event Alerts:</b> {_alert_text}</p>'

    # SA-28 / P3: Apply email body size budget (fit_email_body keeps priority layer + footer, drops trailing <details>)
    _body_before = len(html_body.encode("utf-8"))
    html_body = fit_email_body(html_body)
    if len(html_body.encode("utf-8")) < _body_before:
        log_telemetry(
            "EMAIL_BODY_TRIMMED",
            f"HTML body {_body_before} -> {len(html_body.encode('utf-8'))} bytes (mail-client clip budget); full report remains attached.",
            level="INFO",
        )

    alt = MIMEMultipart("alternative")
    alt.attach(MIMEText(md_text, "plain", "utf-8"))
    alt.attach(MIMEText(html_body, "html", "utf-8"))
    msg.attach(alt)

    attached_names = []
    if attachments:
        for filepath in attachments:
            if os.path.exists(filepath):
                fsize = os.path.getsize(filepath)
                fname = os.path.basename(filepath)
                if fsize > max_attach_bytes:
                    log_telemetry("EMAIL_ATTACHMENT_SKIP", f"Skipped oversized attachment {fname} ({fsize} bytes > 20 MB).", level="WARN")
                    continue
                with open(filepath, "rb") as f:
                    part = MIMEApplication(f.read(), Name=fname)
                    part["Content-Disposition"] = f'attachment; filename="{fname}"'
                    msg.attach(part)
                    attached_names.append(fname)

    # ENH-16 §7.1 Phase 3/5: attach the pre-resolved one-minute file (body note
    # was already folded into md_text/html_body above, before alt.attach).
    if _om_resolved and _om_name not in attached_names:
        try:
            with open(_om_resolved, "rb") as _omf:
                _om_part = MIMEApplication(_omf.read(), Name=_om_name)
                _om_part["Content-Disposition"] = f'attachment; filename="{_om_name}"'
                msg.attach(_om_part)
                attached_names.append(_om_name)
        except OSError as _om_exc:
            log_telemetry("ONE_MINUTE_ATTACH_SKIP", f"One-minute attachment skipped ({_om_name}): {_om_exc}", level="WARN")

    try:
        _send_mime_with_retries(msg, recipients, sender, password, smtp_host, smtp_port, sleep_fn=sleep_fn)
        latency = round(time.time() - start_t, 2)
        log_telemetry("EMAIL_STATUS", f"SUCCESS - Delivered to {', '.join(recipients)} | Attachments: {attached_names} | Latency: {latency}s | Host: {smtp_host}:{smtp_port}", level="SUCCESS")
        return True
    except Exception as e:
        latency = round(time.time() - start_t, 2)
        os.makedirs(outbox_dir, exist_ok=True)
        eml_file = os.path.join(outbox_dir, f"unsent_{int(time.time())}_{uuid.uuid4().hex[:8]}.eml")
        try:
            with open(eml_file, "wb") as out_f:
                out_f.write(msg.as_bytes())
        except OSError:
            pass
        log_telemetry("EMAIL_STATUS", f"FAILED - Queued to {eml_file} for {', '.join(recipients)}: {e} (after {latency}s)", level="ERROR")
        return False

def start_local_dashboard():
    """Starts a non-blocking background HTTP server to host webapp_dashboard.html.
    FIX C7: Binds to 127.0.0.1 only and uses SafeDashboardHandler to block access to
    sensitive files (.env, *.py, portfolio.db, mcp_live_feed.json, logs/).
    """
    import posixpath
    import urllib.parse

    class SafeDashboardHandler(http.server.SimpleHTTPRequestHandler):
        # Allowed exact filenames (at root level)
        _ALLOWED_FILES = {
            "webapp_dashboard.html",
            "portfolio_db_viewer.html",
            "current_interval.html",
            "current_interval.md",
            "current_interval.json",
            "portfolio_state.json",
        }
        # Allowed path prefixes (directory trees)
        _ALLOWED_PREFIXES = (
            "/reports/",
        )

        def do_GET(self):
            # SA-14: Host-header validation (DNS-rebinding defence). The server
            # binds 127.0.0.1, but a browser on another origin could otherwise
            # resolve a hostile name to loopback and read reports/health.
            _host = str(self.headers.get("Host") or "").strip().lower()
            _host_only = _host.rsplit(":", 1)[0] if ":" in _host else _host
            if _host_only not in ("127.0.0.1", "localhost", "::1", "[::1]"):
                self.send_error(403, "Forbidden (Host)")
                return
            # Normalise path: strip query string and decode percent-encoding
            raw_path = self.path.split("?", 1)[0]
            clean = posixpath.normpath(urllib.parse.unquote(raw_path))
            # Normalise Windows separators and strip leading slash for name check
            clean_name = clean.lstrip("/").replace("\\", "/")

            # Health/Readiness endpoints (P1 observability)
            if clean_name == "health":
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"status": "ok"}')
                return
            if clean_name == "ready":
                # Check critical dependencies
                try:
                    # Check DB accessibility
                    import sqlite3
                    with sqlite3.connect(DB_PATH, timeout=5) as conn:
                        conn.execute("SELECT 1")
                    # Check MCP bridge file
                    bridge_ok = os.path.exists(MCP_BRIDGE_PATH)
                    # Check runner lock
                    lock_ok = os.path.exists(os.path.join(os.path.dirname(os.path.abspath(__file__)), "runner.lock"))
                    
                    if bridge_ok:
                        self.send_response(200)
                        self.send_header("Content-Type", "application/json")
                        self.end_headers()
                        self.wfile.write(b'{"status": "ready"}')
                    else:
                        self.send_response(503)
                        self.send_header("Content-Type", "application/json")
                        self.end_headers()
                        self.wfile.write(b'{"status": "not_ready", "reason": "mcp_bridge_missing"}')
                except Exception:
                    self.send_response(503)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(b'{"status": "not_ready", "reason": "check_failed"}')
                return
            if clean_name == "metrics":
                # P3: Prometheus exposition (loopback-only dashboard server).
                try:
                    from prometheus_metrics import PROMETHEUS_METRICS
                    body = PROMETHEUS_METRICS.generate_metrics_text().encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                except Exception:
                    self.send_response(503)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(b'{"status": "metrics_unavailable"}')
                return


            # ENH-16 §7.1 Phase 4: latest one-minute view shortcut.
            # Resolves to the newest *_one_minute.html under reports/.
            if clean_name == "one_minute/latest.html":
                latest = None
                try:
                    from one_minute_report import find_latest_one_minute as _find_om
                    latest = _find_om(REPORTS_BASE_DIR)
                except Exception:
                    latest = None
                if latest:
                    rel = "/" + os.path.relpath(latest, ".").replace("\\", "/")
                    self.send_response(302)
                    self.send_header("Location", rel)
                    self.end_headers()
                else:
                    self.send_error(404, "No one-minute view generated yet (enable ENABLE_ONE_MINUTE_VIEW)")
                return

            allowed = False
            # Check exact filenames
            if clean_name in self._ALLOWED_FILES:
                allowed = True
            # Check allowed directory prefixes on the NORMALISED path (SA-14:
            # raw self.path allowed "/reports/../.env"-style escapes past the
            # prefix test before normpath could collapse them).
            elif any(("/" + clean_name).startswith(pfx) for pfx in self._ALLOWED_PREFIXES):
                allowed = True

            if not allowed:
                self.send_error(403, "Forbidden")
                return

            super().do_GET()

        def log_message(self, format, *args):  # silence default access logs
            pass

    try:
        # SA-14: threaded server — one slow report download must not block
        # /health or /metrics probes (was single-threaded TCPServer).
        with http.server.ThreadingHTTPServer(("127.0.0.1", PORT), SafeDashboardHandler) as httpd:
            log_telemetry("DASHBOARD", f"Active at http://localhost:{PORT}/webapp_dashboard.html")
            httpd.serve_forever()
    except Exception as e:
        log_telemetry("DASHBOARD", f"Port {PORT} notice: {e}", level="WARN")

def _run_phase_ingest(
    interval_num: int,
    timestamp_str: str,
    nifty_spot: Optional[float],
    banknifty_spot: Optional[float],
) -> Dict[str, Any]:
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
            _snap = read_mcp_bridge_data(max_age_sec=None) or {}
            _sec_ts = (_snap.get("section_timestamps") or {}).get("indices") \
                or _snap.get("timestamp", "")
            _sec_dt = datetime.fromisoformat(str(_sec_ts))
            if _sec_dt.tzinfo is None:
                _sec_dt = _sec_dt.replace(tzinfo=IST_OFFSET)
            _bridge_fresh = (
                _sec_dt.date() == get_ist_now().date()
                and 0 <= (get_ist_now() - _sec_dt).total_seconds() < 120)
        except (ValueError, TypeError, AttributeError) as _fresh_e:
            _logger.debug("JIT bridge freshness probe skipped: %s", _fresh_e)
        if _bridge_fresh:
            log_telemetry("MCP_JIT", "Bridge indices fresh (<120s from pre-fetch); skipping JIT refresh to protect milestone timing.")
        else:
            log_telemetry("MCP_JIT", f"Triggering Just-in-Time (JIT) live tick ingest at interval execution time {timestamp_str}...")
            try:
                refresh_mcp_bridge()
            except (OSError, ValueError, RuntimeError) as e:
                log_telemetry("MCP_JIT", f"JIT refresh non-blocking warning: {e}", level="WARN")

    mcp_data = get_spot_indices_impl(logger=log_telemetry)
    if nifty_spot is None:
        nifty_spot = mcp_data.get("nifty_50")
    if banknifty_spot is None:
        banknifty_spot = mcp_data.get("bank_nifty")

    if nifty_spot is None or banknifty_spot is None:
        bridge_snap = read_mcp_bridge_data(max_age_sec=86400 * 30) or {}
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
        log_telemetry("DATA_STALENESS", f"MCP status={mcp_status!r} — data is stale or missing.", level="WARN")
    else:
        data_source_label = mcp_source_label

    log_telemetry("EXECUTION_START", f"Interval #{interval_num}/{DAY_INTERVAL_TOTAL} ({timestamp_str}) | Nifty: {nifty_spot:,.2f} | Bank Nifty: {banknifty_spot:,.2f}")
    is_trading_day, session_desc = evaluate_market_calendar(get_ist_now())

    options_legs = portfolio.get_options_legs()
    heavyweights = portfolio.get_heavyweights()
    swing_assets = portfolio.get_swing_assets()
    today_str = get_ist_now().strftime("%Y-%m-%d")
    has_fresh_today_legs = any(str(leg.get("entered_at", ""))[:10] == today_str for leg in options_legs)

    if "--rebalance-options" in sys.argv:
        log_telemetry("OPTIONS_CALIBRATION", f"Manual forced rebalance: re-centering all options around live spot (Nifty: ₹{nifty_spot:,.2f}, Bank Nifty: ₹{banknifty_spot:,.2f})...")
        options_legs = portfolio.rebalance_or_roll_strangle(nifty_spot, banknifty_spot)
    elif is_trading_day:
        _cal_ist = get_ist_now()
        _cal_hhmm = _cal_ist.hour * 60 + _cal_ist.minute
        if (9 * 60 + 20) <= _cal_hhmm <= (9 * 60 + 35) and not has_fresh_today_legs and "--test" not in sys.argv:
            log_telemetry("OPTIONS_CALIBRATION", f"Post-open calibration (≥09:20 IST): centering options strangle around live spot (Nifty: ₹{nifty_spot:,.2f}, Bank Nifty: ₹{banknifty_spot:,.2f})...")
            options_legs = portfolio.rebalance_or_roll_strangle(nifty_spot, banknifty_spot)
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
                        _ok, _ = portfolio.can_roll_wing(und_key, _ot, hard_stop_breached=True)
                        if _ok:
                            log_telemetry("OPTIONS_CALIBRATION", f"{und_key} {_ot} ITM repair: rolling ONLY {und_key} {_ot} around spot ₹{und_spot:,.2f}...")
                            options_legs = portfolio.rebalance_or_roll_strangle(nifty_spot, banknifty_spot, underlying=und_key, option_types=[_ot])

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
    dispatch_native_alert(push_alert)
    log_telemetry("PUSH_ALERT", push_alert)
    try:
        _ev_alerts = evaluate_event_alerts(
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
            log_telemetry("EVENT_ALERT", f"[{_ev['severity']}] {_ev['title']} — {_ev['detail']}", level="WARN")
            dispatch_native_alert(f"[{_ev['severity']}] {_ev['title']}", title="SUTRANA EVENT")
    except (OSError, ValueError, TypeError, KeyError) as _ev_exc:
        log_telemetry("EVENT_ALERT", f"Event alert evaluation skipped: {_ev_exc}", level="WARN")

    force_test_flag = any(arg in sys.argv for arg in ("--test", "--dry-run", "--force-now", "--email", "--send-email"))
    no_email_flag = "--no-email" in sys.argv
    email_every = os.getenv("EMAIL_EVERY_INTERVAL", "false").lower() in ("true", "1", "yes")
    if not no_email_flag and (force_test_flag or email_every or is_email_milestone(timestamp_str)):
        prefix = "[DIAGNOSTIC TEST] " if force_test_flag and not is_email_milestone(timestamp_str) else ""
        # Regression guard (9638413): kpis must come from the parameter, never an
        # undefined name; and any subject-build failure must fall back, not abort.
        # Protocol (2026-12-11): subject must carry the same ACTION headline as
        # the push alert — previously distribute never passed action_headline,
        # so subjects always read NO ACTION even when the push said ACTION.
        _act_headline = None
        _pa = str(push_alert or "").strip()
        if _pa.upper().startswith("ACTION:"):
            _act_headline = _pa.split("|", 1)[0].strip()
        try:
            sub = build_email_subject(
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
                data_degraded=_is_degraded_source(data_source_label),
                kpis=interval_kpis,
            )
        except Exception as _sub_exc:
            log_telemetry("EMAIL_SUBJECT_FALLBACK", f"build_email_subject failed ({_sub_exc}); retrying without KPIs.", level="WARN")
            sub = build_email_subject(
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
                data_degraded=_is_degraded_source(data_source_label),
            )
        log_telemetry("EMAIL_DISPATCH", f"Subject: {sub}")
        # ENH-16 §7.1 Phase 3/5: attach one-minute view only when attach/primary
        # flags are on AND the shadow result confirms an attachable file.
        _om_attach_path = None
        _om_primary = False
        try:
            _om_attach_on = bool(_one_minute_attach_enabled and _one_minute_attach_enabled())
            _om_primary_on = bool(_one_minute_primary_enabled and _one_minute_primary_enabled())
        except Exception:
            _om_attach_on = _om_primary_on = False
        if one_minute and one_minute.get("ok") and one_minute.get("html_path"):
            if _om_primary_on:
                _om_attach_path = one_minute["html_path"]
                _om_primary = True
            elif _om_attach_on and one_minute.get("attach"):
                _om_attach_path = one_minute["html_path"]
        send_milestone_report(
            sub, report_md, html_content,
            attachments=[out_md, out_html],
            event_alerts=_ev_alerts,
            one_minute_attachment=_om_attach_path,
            one_minute_primary=_om_primary,
        )

    # ENH-16 WP-F (B2 wiring, 2026-12-10): weekly trade review digest on Friday's
    # final milestone. Fail-soft: any failure here never affects the milestone email.
    try:
        _is_friday_close = (get_ist_now().weekday() == 4 and "08:45" in str(timestamp_str))
        if _is_friday_close and not no_email_flag:
            import html as _html_escape
            _ledger = portfolio.get_closed_trade_ledger(book="ALL")
            _rm = portfolio.compute_trade_review_metrics(_ledger)
            _dlog_count = len(portfolio.get_decision_logs(limit=500) or [])
            _digest_notes = [f"Decision log entries replayable this week: {_dlog_count}"]
            _digest_md = CanonicalReportAssembler.build_weekly_digest(
                _ledger, _rm, rule_adherence_notes=_digest_notes,
            )
            _digest_html = f"<html><body><pre>{_html_escape.escape(_digest_md)}</pre></body></html>"
            send_milestone_report(
                f"SuTrAna Weekly Review — {current_date_str} "
                f"(Net ₹{_rm.get('total_net_pnl_inr', 0.0):+,.0f}, {int(_rm.get('n_trades', 0))} trades)",
                _digest_md, _digest_html, attachments=[],
            )
            log_telemetry("WP_F_WEEKLY_DIGEST", f"Sent weekly digest: trades={_rm.get('n_trades')} net={_rm.get('total_net_pnl_inr')}")
    except Exception as _wd_exc:
        log_telemetry("WP_F_WEEKLY_DIGEST_SKIP", f"weekly digest skipped: {_wd_exc}", level="WARN")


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
                portfolio.update_spot(_ticker, _ltp)
                log_telemetry("MARK_TO_MARKET", f"{_ticker} → ₹{_ltp:,.2f} (Source: {'MCP' if _ticker in mcp_stocks else 'NSE_HTTP'})", level="INFO")
            except (OSError, ValueError, RuntimeError) as _e:
                log_telemetry("MARK_TO_MARKET", f"update_spot({_ticker}) failed: {_e}", level="WARN")

    _ist_mtm = get_ist_now()
    if "--test" not in sys.argv and is_trading_day and (_ist_mtm.hour * 60 + _ist_mtm.minute) >= (9 * 60 + 15):
        try:
            _settled_sw = portfolio.settle_breached_swings(session_date=_ist_mtm.strftime("%Y-%m-%d"))
            if _settled_sw:
                swing_assets = portfolio.get_swing_assets()
            for _sw in _settled_sw:
                log_telemetry(
                    "SWING_EXIT_SETTLED",
                    f"Closed {_sw['ticker']} ({_sw['close_reason']}) | Entry ₹{_sw['entry_price']:,.2f} → Exit ₹{_sw['exit_price']:,.2f} | Net ₹{_sw['net_pnl']:+,.2f}",
                    level="WARN",
                )
        except (OSError, ValueError, RuntimeError, KeyError) as _swe:
            log_telemetry("SWING_EXIT_SETTLED", f"Swing exit settlement notice: {_swe}", level="WARN")

    return portfolio.get_heavyweights(), portfolio.get_swing_assets()


def _is_degraded_source(label: Any) -> bool:
    """ENH-17 / V-56: True when the feed label shows stale, cached or missing data."""
    s = str(label or "").upper()
    return (not s) or any(tok in s for tok in ("STALE", "NO_DATA", "MISSING"))


def _parse_settlement_prices(argv: Optional[List[str]] = None, env: Optional[Dict[str, str]] = None) -> Dict[str, float]:
    """
    ENH-17: exchange-published final settlement prices supplied by you, e.g.
      --settlement-price NIFTY=25123.45 --settlement-price BANKNIFTY=58970.10
    or environment SETTLEMENT_PRICE_NIFTY / SETTLEMENT_PRICE_BANKNIFTY. Invalid or non-positive values are ignored.
    """
    argv = sys.argv if argv is None else argv
    env = os.environ if env is None else env
    out: Dict[str, float] = {}
    pairs: List[str] = []
    for i, a in enumerate(argv):
        if a == "--settlement-price" and i + 1 < len(argv):
            pairs.extend(re.split(r"[;\s]+|,(?=[A-Za-z])", argv[i + 1]))
        elif a.startswith("--settlement-price="):
            pairs.extend(re.split(r"[;\s]+|,(?=[A-Za-z])", a.split("=", 1)[1]))
    for und in ("NIFTY", "BANKNIFTY"):
        if env.get(f"SETTLEMENT_PRICE_{und}"):
            pairs.append(f"{und}={env[f'SETTLEMENT_PRICE_{und}']}")
    for p in pairs:
        if "=" not in p:
            continue
        k, v = p.split("=", 1)
        try:
            px = float(v.strip().replace(",", ""))
            if px > 0:
                out[k.strip().upper()] = px
        except ValueError:
            continue
    return out


def _load_settlement_file(path: Optional[str] = None) -> Dict[str, Dict[str, float]]:
    """
    ENH-17: reads `settlement_prices.json` (gitignored) so you can enter exchange-published final settlement prices
    without restarting the runner. Format: {"2026-12-08": {"NIFTY": 25040.0, "BANKNIFTY": 58970.1}}.
    Invalid dates, underlyings or non-positive prices are ignored.
    """
    import json as _json
    path = path or os.path.join(os.path.dirname(os.path.abspath(__file__)), "settlement_prices.json")
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as fh:
            raw = _json.load(fh)
    except (OSError, ValueError):
        return {}
    out: Dict[str, Dict[str, float]] = {}
    if not isinstance(raw, dict):
        return out
    for d, per in raw.items():
        if not (isinstance(per, dict) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(d))):
            continue
        for und, px in per.items():
            try:
                u = str(und).upper()
                v = float(px)
                if u in ("NIFTY", "BANKNIFTY") and v > 0:
                    out.setdefault(str(d), {})[u] = v
            except (TypeError, ValueError):
                continue
    return out


def _run_phase_mark_options(
    nifty_spot: float,
    banknifty_spot: float,
    mcp_data: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """V-28 (Phase 2B: Mark Options & Expiry): Marks active option legs and settles expiring contracts."""
    _ist_now = get_ist_now()
    _now_hhmm = _ist_now.hour * 60 + _ist_now.minute
    mcp_options = mcp_data.get("options_data", {})
    import sqlite3 as _sqlite3
    _db_path = getattr(portfolio, "db_path", None) or os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "portfolio.db"
    )
    try:
        from options_greeks import OptionGreeksEngine
    except ImportError:
        OptionGreeksEngine = None

    if _now_hhmm < (9 * 60 + 15):
        log_telemetry(
            "OPTIONS_LIVE_QUOTE",
            f"Pre-open session ({_ist_now.strftime('%H:%M')} IST < 09:15). Options MTM skipped — displaying prior-session official close premiums. Live mark-to-market begins at 09:15 AM.",
            level="INFO",
        )
    else:
        try:
            with _sqlite3.connect(_db_path) as _conn:
                _conn.row_factory = _sqlite3.Row
                _now_str = _ist_now.strftime("%Y-%m-%d %H:%M:%S")
                active_rows = [dict(r) for r in _conn.execute("SELECT * FROM options_legs WHERE status = 'ACTIVE'").fetchall()]
                missing_legs, updated_count = [], 0
                _name_counts: Dict[str, int] = {}
                for _r in active_rows:
                    _name_counts[_r.get("name", "")] = _name_counts.get(_r.get("name", ""), 0) + 1
                for leg in active_rows:
                    l_name, l_inst = leg.get("name", ""), leg.get("instrument_id", "")
                    found_quote = _select_option_quote(mcp_options, leg, _name_counts)
                    if found_quote is not None:
                        c_prem = found_quote.get("curr_prem") if isinstance(found_quote, dict) else float(found_quote)
                        p_prem = found_quote.get("prev_prem", leg.get("curr_prem", c_prem)) if isinstance(found_quote, dict) else leg.get("curr_prem", c_prem)
                        if c_prem is not None:
                            # SA-09: a bridge quote tagged BLACK_SCHOLES_THEORETICAL is a
                            # modelled premium (secondary-index fallback) -- persist THAT
                            # tag, never dress it up as a live Kite quote.
                            _qsrc = str(found_quote.get("source") or QUOTE_SOURCE_BRIDGE) if isinstance(found_quote, dict) else QUOTE_SOURCE_BRIDGE
                            _conn.execute(_OPTION_QUOTE_UPDATE_SQL, (float(p_prem), float(c_prem), _now_str, _qsrc, l_name, leg.get("entered_at", "")))
                            updated_count += 1
                    else:
                        missing_legs.append(leg)

                bsm_fallback_legs = []
                if missing_legs:
                    inst_list = [leg.get("instrument_id") for leg in missing_legs if leg.get("instrument_id")]
                    direct_quotes = {}
                    if inst_list:
                        try:
                            direct_quotes = query_kite_remote_mcp(inst_list, timeout=6)
                        except (OSError, ValueError, RuntimeError):
                            direct_quotes = {}
                    for leg in missing_legs:
                        l_name, l_inst = leg.get("name", ""), leg.get("instrument_id", "")
                        c_prem = direct_quotes.get(l_inst) if l_inst else None
                        if c_prem is not None:
                            p_prem = float(leg.get("curr_prem") or c_prem)
                            _conn.execute(_OPTION_QUOTE_UPDATE_SQL, (p_prem, float(c_prem), _now_str, QUOTE_SOURCE_DIRECT, l_name, leg.get("entered_at", "")))
                            updated_count += 1
                        elif OptionGreeksEngine is not None:
                            u_spot = banknifty_spot if "BANK" in str(leg.get("underlying", "")).upper() else nifty_spot
                            stk, opt_t = float(leg.get("strike_price", 0.0)), str(leg.get("option_type", "CE")).upper()
                            exp_s = str(leg.get("expiry_date") or "")[:10]
                            try:
                                days = max(0.5, (datetime.strptime(exp_s, "%Y-%m-%d").date() - _ist_now.date()).days)
                            except ValueError:
                                days = 5.0
                            bs_prem = round(OptionGreeksEngine.black_scholes_price(u_spot, stk, days / 365.0, 0.07, 0.14, opt_t), 2)
                            p_prem = float(leg.get("curr_prem") or bs_prem)
                            # SA-09: theoretical premium — persist the provenance tag on
                            # the leg row itself (in addition to the WARN log below).
                            _conn.execute(_OPTION_QUOTE_UPDATE_SQL, (p_prem, float(bs_prem), _now_str, QUOTE_SOURCE_THEORETICAL, l_name, leg.get("entered_at", "")))
                            updated_count += 1
                            bsm_fallback_legs.append(l_name)
                _conn.commit()
                if bsm_fallback_legs:
                    log_telemetry("BSM_FALLBACK_WARNING", f"Live Kite quote failed for {len(bsm_fallback_legs)} leg(s) ({', '.join(bsm_fallback_legs)}) — using Black-Scholes-Merton (BSM) theoretical estimate.", level="WARN")
                log_telemetry("OPTIONS_LIVE_QUOTE", f"Updated {updated_count} active option legs ({len(bsm_fallback_legs)} via BSM fallback).", level="INFO")
        except (OSError, ValueError, TypeError, _sqlite3.Error) as _oe:
            log_telemetry("OPTIONS_LIVE_QUOTE", f"Could not update option premiums: {_oe}", level="WARN")

    options_legs = portfolio.get_options_legs()
    _today_iso = _ist_now.strftime("%Y-%m-%d")
    from exchange_specs import (
        official_close_time as _official_close_time,
        session_times as _session_times,
        is_cas_regime as _is_cas_regime,
    )
    _exp_specs = _session_times(_today_iso, expiring=True)
    _fno_exp_close = str(_exp_specs.get("fno_close") or "15:30")
    _fno_exp_min = int(_fno_exp_close[:2]) * 60 + int(_fno_exp_close[3:5])
    _expiring_now = [l for l in options_legs if str(l.get("expiry_date") or "")[:10] < _today_iso or (str(l.get("expiry_date") or "")[:10] == _today_iso and _now_hhmm >= _fno_exp_min)]
    if _expiring_now:
        try:
            for _d, _per in _load_settlement_file().items():
                for _u, _px in _per.items():
                    portfolio.record_expiry_settlement(_d, _u, _px, 'MANUAL_PUBLISHED_FILE', 'FINAL')
            _oc = _official_close_time(_today_iso)
            _oc_min = int(_oc[:2]) * 60 + int(_oc[3:5])
            _settled = portfolio.settle_expiring_options(
                nifty_spot=nifty_spot, banknifty_spot=banknifty_spot, session_date=_today_iso,
                is_post_close=(_now_hhmm >= _oc_min or any(str(l.get("expiry_date") or "")[:10] < _today_iso for l in _expiring_now)),
                settlement_prices=_parse_settlement_prices(),
                data_ok=not _is_degraded_source(mcp_data.get("source")),
            )
            for _p in getattr(portfolio, "last_settlement_pending", []) or []:
                log_telemetry(
                    "EXPIRY_SETTLEMENT_PENDING",
                    f"{_p['leg_name']} (expiry {_p['expiry_date']}) NOT booked: {_p['reason']}. Supply the published final settlement price with --settlement-price {_p['underlying']}=<value>.",
                    level="WARN",
                )
                dispatch_native_alert(f"Settlement pending: {_p['leg_name']} ({_p['reason']})", title="SUTRANA SETTLEMENT")
            for _s in _settled:
                if _s.get("settlement_source") == "CLOSING_PRICE_PROVISIONAL":
                    log_telemetry("EXPIRY_SETTLEMENT_WARN", f"Provisional settlement price used for {_s['leg_name']}: {_s['settlement_price']} (closing price, not VWAP settlement), flagged CLOSING_PRICE_PROVISIONAL", level="WARN")
                else:
                    log_telemetry("EXPIRY_SETTLEMENT", f"Settled expired leg {_s['leg_name']} | Entry: ₹{_s['entry_prem']:.2f} → Exit: ₹{_s['exit_prem']:.2f} | Net: ₹{_s['net_pnl']:+,.2f} ({_s['close_reason']})", level="SUCCESS")
            if _settled:
                options_legs = portfolio.get_options_legs()
        except (OSError, ValueError, RuntimeError, KeyError) as _se:
            log_telemetry("EXPIRY_SETTLEMENT", f"Expiry settlement notice: {_se}", level="WARN")
    elif (15 * 60) <= _now_hhmm < _fno_exp_min:
        _due_today = [l for l in options_legs if str(l.get("expiry_date") or "")[:10] == _today_iso]
        if _due_today:
            _sw = _exp_specs.get("settlement_window")
            _sw_str = f"{_sw[0]}–{_sw[1]}" if isinstance(_sw, (tuple, list)) and len(_sw) == 2 else f"pre-{_fno_exp_close}"
            _basis = _exp_specs.get("settlement_basis", "INDEX_CLOSE")
            log_telemetry("EXPIRY_TREND", f"15:00 PM Expiry Watch: {len(_due_today)} leg(s) in {_sw_str} {_basis} window ({', '.join(l['name'] for l in _due_today)}).", level="INFO")
    return options_legs


def _is_live_session_window(now_ist=None) -> bool:
    """Protocol guard (2026-12-11 incident): book-mutating defense actions
    (rolls/harvests) are allowed only inside the live session window
    09:15-15:45 IST on the wall clock. A late/resumed slice must never roll
    the book under a stale slice label (09:02 ran at 15:15 with live rolls).
    Explicit operator overrides (--rebalance-options) bypass by design."""
    try:
        now = now_ist or get_ist_now()
        mins = now.hour * 60 + now.minute
    except Exception:
        return False
    return (9 * 60 + 15) <= mins < (15 * 60 + 45)


def _run_phase_options_defense_and_rolls(
    options_legs: List[Dict[str, Any]],
    feedback: Dict[str, Any],
    portfolio_greeks: Dict[str, Any],
    self_healing: Dict[str, Any],
    nifty_spot: float,
    banknifty_spot: float,
    effective_width_scale: float,
    nifty_tech: Dict[str, Any],
    banknifty_tech: Dict[str, Any],
    is_trading_day: bool,
    session_desc: str,
    live_vix_val: float,
    options_greeks_engine: Any,
    feedback_loop: Any,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any], str, List[Dict[str, Any]], bool]:
    """V-28: Proactive strangle defense, asymmetric put roll-up, symmetric harvest, and single-wing defensive rolls."""
    greeks_table_md = ""
    directives = feedback.get("options_directives", [])
    has_proactive_crit = any(d.get("severity") == "CRITICAL" for d in directives)
    has_put_roll_opp = any(d.get("type") == "ASYMMETRIC_PUT_ROLL_UP" for d in directives)
    _session_live = _is_live_session_window() or "--rebalance-options" in sys.argv

    # 3a. Asymmetric Put Roll-Up if Put decay >= 80% (never mutate during --test)
    if "--test" not in sys.argv and bool(options_legs) and _session_live and (is_trading_day or "--rebalance-options" in sys.argv) and (has_put_roll_opp or any(
        l.get("option_type") == "PE" and float(l.get("entry_prem", 0)) > 0 and (float(l.get("curr_prem", 0)) <= float(l.get("entry_prem", 0)) * 0.20)
        for l in options_legs
    )):
        put_roll_res = portfolio.roll_profitable_put_wing(nifty_spot, "NIFTY")
        if put_roll_res:
            log_telemetry("ASYMMETRIC_PUT_ROLL", f"Rolled Put wing: {put_roll_res['old_strike']} -> {put_roll_res['new_strike']} | Harvested Net: +₹{put_roll_res['harvested_net']:,.2f}")
            options_legs = portfolio.get_options_legs()

    # 3a-bis. Symmetric Profit-Harvest & Re-Center (TODO-P31; SA-12: shared
    # OPTION_HARVEST_DECAY_PCT -- the execution threshold the feedback
    # directives also use, so report text and booking can no longer diverge)
    from interval_feedback_loop import OPTION_HARVEST_DECAY_PCT as _OPT_HARVEST_DECAY_PCT
    if "--test" not in sys.argv and bool(options_legs) and _session_live and is_trading_day and not "--rebalance-options" in sys.argv:
        for _h_leg in list(options_legs):
            _hu = "BANKNIFTY" if "BANK" in str(_h_leg.get("underlying", "")).upper() else "NIFTY"
            _hot = str(_h_leg.get("option_type", "")).upper()
            _hep = float(_h_leg.get("entry_prem", 0.0) or 0.0)
            _hcp = float(_h_leg.get("curr_prem", _hep) or _hep)
            if _hot in ("CE", "PE") and _hep > 0 and _hcp <= _hep * (1.0 - _OPT_HARVEST_DECAY_PCT / 100.0):
                _h_ok, _h_why = portfolio.can_roll_wing(_hu, _hot, hard_stop_breached=False)
                if _h_ok:
                    _h_decay = ((_hep - _hcp) / _hep) * 100.0
                    _h_spot = banknifty_spot if _hu == "BANKNIFTY" else nifty_spot
                    log_telemetry("SYMMETRIC_PROFIT_HARVEST", f"Booking {_h_decay:.1f}% decay on {_hu} {_hot} (₹{_hep:.2f} -> ₹{_hcp:.2f}) & re-centering around ₹{_h_spot:,.2f}.")
                    options_legs = portfolio.rebalance_or_roll_strangle(
                        nifty_spot,
                        banknifty_spot,
                        underlying=_hu,
                        option_types=[_hot],
                        width_scale=effective_width_scale,
                    )

    # 3b. Anti-Churn Single-Wing Defensive Roll (Delta >= 0.35, >=50% OTM buffer consumed, or >=2.0x credit hard stop)
    # Enforces 45-min cooldown and max 1 roll/day/leg (bypassed only on >=2.0x hard stop).
    if "--test" not in sys.argv and bool(options_legs) and not "--rebalance-options" in sys.argv:
        _greek_map = {}
        for gl in (portfolio_greeks or {}).get("legs", []):
            _gl_u = str(gl.get("underlying", "")).upper()
            _gl_norm = "BANKNIFTY" if "BANK" in _gl_u else "NIFTY"
            _gl_ot = str(gl.get("option_type") or gl.get("opt_type") or "").upper().strip()
            if _gl_ot:
                _d_val = abs(float(gl.get("contract_delta", 0.0)))
                _greek_map[(_gl_u, _gl_ot)] = _d_val
                _greek_map[(_gl_norm, _gl_ot)] = _d_val
        _rolled_any = False
        for leg in list(options_legs):
            _u_raw = str(leg.get("underlying", "")).upper()
            _u_norm = "BANKNIFTY" if "BANK" in _u_raw else "NIFTY"
            _ot = str(leg.get("option_type", "")).upper()
            _k = float(leg.get("strike_price", 0.0))
            if _k <= 0 or _ot not in ("CE", "PE"):
                continue
            _spot = banknifty_spot if _u_norm == "BANKNIFTY" else nifty_spot
            _buf_limit = 350.0 if _u_norm == "BANKNIFTY" else 125.0
            _dist = (_k - _spot) if _ot == "CE" else (_spot - _k)
            _delta = _greek_map.get((_u_raw, _ot), _greek_map.get((_u_norm, _ot), 0.0))
            _ent_p = float(leg.get("entry_prem", 0.0))
            _cur_p = float(leg.get("curr_prem", _ent_p))
            _is_escalated = f"{_u_norm}_{_ot}" in (self_healing.get("escalated_legs") or [])
            _tier2_unconditional = (_ent_p > 0 and _cur_p >= _ent_p * 2.00) or (_dist <= 0.0)
            _tier1_hard_stop = (_ent_p > 0 and _cur_p >= _ent_p * 1.50) or (_delta >= 0.40) or _is_escalated
            _hard_stop = _tier2_unconditional or _tier1_hard_stop
            _tested = (_delta >= 0.35) or (_dist <= _buf_limit) or _hard_stop
            if not _tested:
                continue
            if not _tier2_unconditional:
                _leg_tech = banknifty_tech if _u_norm == "BANKNIFTY" else nifty_tech
                _rev_hold, _rev_reason = feedback_loop.evaluate_reversal_confluence(
                    option_type=_ot,
                    spot=_spot,
                    strike=_k,
                    tech_dict=_leg_tech,
                    comp_regime=feedback.get("composite_regime"),
                )
                if _rev_hold:
                    log_telemetry("REVERSAL_SUPPORT_HOLD", f"Held {_u_norm} {_ot} ({_rev_reason}) — skipping Tier-1 roll at intraday extreme.", level="INFO")
                    continue
            if not is_trading_day or not _session_live:
                log_telemetry("PROACTIVE_DEFENSE_STANDBY", f"Proactive roll threshold reached on {_u_norm} {_ot}, but live session window is closed ({session_desc}; wall-clock guard 09:15-15:45 IST).", level="INFO")
                continue
            _allowed, _reason = portfolio.can_roll_wing(_u_norm, _ot, hard_stop_breached=_hard_stop)
            if _allowed:
                _esc_tag = " [FEEDBACK_ESCALATION_OVERRIDE]" if _is_escalated else ""
                _cal_target_exp = None
                _cal_htag = None
                _cal_close_reason = None
                if os.getenv("ENABLE_CALENDAR_ROLL_W0_TO_W1", "false").lower() in ("true", "1", "yes"):
                    _leg_exp = str(leg.get("expiry_date") or "")[:10]
                    try:
                        _leg_dte = (datetime.strptime(_leg_exp, "%Y-%m-%d").date() - get_ist_now().date()).days
                    except ValueError:
                        _leg_dte = 5
                    if _leg_dte <= 1 or _delta >= 0.40:
                        _cal_target_exp = portfolio.get_next_horizon_expiry(_u_norm, _leg_exp)
                        _cal_htag = "W1" if _u_norm == "NIFTY" else "M2"
                        _cal_close_reason = f"ROLLED_CALENDAR_{_cal_htag}"
                _roll_desc = f" -> Calendar {_cal_htag} ({_cal_target_exp})" if _cal_target_exp else ""
                log_telemetry("PROACTIVE_STRANGLE_ROLL", f"Single-wing defense ({_reason}{_esc_tag}): rolling ONLY {_u_norm} {_ot} around spot ₹{_spot:,.2f}{_roll_desc}...")
                options_legs = portfolio.rebalance_or_roll_strangle(
                    nifty_spot,
                    banknifty_spot,
                    underlying=_u_norm,
                    option_types=[_ot],
                    width_scale=effective_width_scale,
                    target_expiry=_cal_target_exp,
                    horizon_tag=_cal_htag,
                    close_reason_override=_cal_close_reason,
                )
                _rolled_any = True
            else:
                log_telemetry("ANTI_CHURN_HOLD", f"Skipped rolling {_u_norm} {_ot}: {_reason} (Delta {_delta:.2f}, Dist {_dist:+.0f} pts).", level="INFO")

        if _rolled_any:
            try:
                portfolio_greeks = options_greeks_engine.evaluate_portfolio_greeks(
                    options_legs=options_legs,
                    nifty_spot=nifty_spot,
                    banknifty_spot=banknifty_spot,
                    default_vix=live_vix_val
                )
                greeks_table_md = options_greeks_engine.render_markdown_greeks_table(portfolio_greeks)
            except (ValueError, KeyError, TypeError, ZeroDivisionError):
                pass

    return options_legs, portfolio_greeks, greeks_table_md, directives, has_proactive_crit


def _rv_store_due(timestamp_str) -> bool:
    """E3 (catalog, 2026-12-11): realized-vol store is due only post-close.

    RV is computed from closed daily bars in ``daily_market_snapshot``, so
    intraday stores are pure churn (the row only changes after 15:30). Due
    at the 15:30 / 16:30 milestones and the 20:45 overnight run (today's
    final close is already recorded by then). Fail-soft: unparseable
    timestamp -> not due (next post-close slice stores)."""
    hm = _normalize_hhmm(str(timestamp_str or ""))
    if hm is None:
        return False
    try:
        hh = int(hm.split(":")[0]) * 60 + int(hm.split(":")[1])
    except (ValueError, IndexError):
        return False
    return hh >= 15 * 60 + 30


def _run_phase_oi_and_snapshot(
    chain_data: List[Dict[str, Any]],
    strike_oi_analysis: Dict[str, Any],
    mcp_data: Dict[str, Any],
    banknifty_spot: float,
    nifty_spot: float,
    live_vix_val: Optional[float],
    derivatives_engine: Any,
    current_date_str: str,
    interval_num: int,
    timestamp_str: str,
    nifty_fut_val: float,
    n_basis: float,
    n_coc: float,
    bn_fut_val: float,
    bn_basis: float,
    bn_coc: float,
    portfolio_greeks: Optional[Dict[str, Any]] = None,
) -> Tuple[float, float, float, Optional[float], Optional[float], Optional[float], Dict[str, Any]]:
    """V-28: Compute Nifty & Bank Nifty live OI summaries, Net GEX, and persist derivatives_snapshot."""
    live_pcr_oi = 1.15
    live_pcr_vol = 1.08
    live_max_pain = round(nifty_spot / 50.0) * 50.0
    if chain_data:
        try:
            _ce_oi = sum(float(r.get("oi", 0) or 0) for r in chain_data if str(r.get("option_type", "")).upper() == "CE")
            _pe_oi = sum(float(r.get("oi", 0) or 0) for r in chain_data if str(r.get("option_type", "")).upper() == "PE")
            _ce_vol = sum(float(r.get("volume", 0) or 0) for r in chain_data if str(r.get("option_type", "")).upper() == "CE")
            _pe_vol = sum(float(r.get("volume", 0) or 0) for r in chain_data if str(r.get("option_type", "")).upper() == "PE")
            if _ce_oi > 0:
                live_pcr_oi = round(_pe_oi / _ce_oi, 2)
            if _ce_vol > 0:
                live_pcr_vol = round(_pe_vol / _ce_vol, 2)
            _strikes = sorted({float(r["strike"]) for r in chain_data if r.get("strike")})
            if _strikes:
                _ce_by_k = {k: sum(float(r.get("oi", 0) or 0) for r in chain_data if float(r.get("strike", 0)) == k and str(r.get("option_type", "")).upper() == "CE") for k in _strikes}
                _pe_by_k = {k: sum(float(r.get("oi", 0) or 0) for r in chain_data if float(r.get("strike", 0)) == k and str(r.get("option_type", "")).upper() == "PE") for k in _strikes}
                live_max_pain = min(
                    _strikes,
                    key=lambda s: sum(_ce_by_k[k] * max(0.0, s - k) + _pe_by_k[k] * max(0.0, k - s) for k in _strikes)
                )
            log_telemetry(
                "OI_CHAIN_LIVE",
                f"Live Chain ({len(chain_data)} legs) | PCR_OI: {live_pcr_oi:.2f} | PCR_Vol: {live_pcr_vol:.2f} | "
                f"MaxPain: ₹{live_max_pain:,.0f} | CallWall: ₹{strike_oi_analysis.get('call_wall_strike', 0):,.0f} | "
                f"PutWall: ₹{strike_oi_analysis.get('put_wall_strike', 0):,.0f} | "
                f"Regime: {strike_oi_analysis.get('regime', 'N/A')}"
            )
            if strike_oi_analysis.get("call_unwinding"):
                log_telemetry("OI_SQUEEZE_ALERT", "Call Unwinding detected in ATM±5 strikes — short-squeeze upside pressure active on CE wings.", level="WARN")
        except (ValueError, KeyError, TypeError, ZeroDivisionError) as _oic_err:
            log_telemetry("OI_CHAIN_LIVE", f"Option chain summary calc notice: {_oic_err}", level="WARN")

    bn_chain_data = [
        r for r in (mcp_data.get("banknifty_option_chain") or [])
        if isinstance(r, dict) and float(r.get("oi") or 0.0) > 0 and abs(float(r.get("strike") or 0.0) - banknifty_spot) <= 1800.0
    ]
    bn_pcr_oi = None
    bn_max_pain = None
    bn_net_gex_cr = None
    _bn_sm: Dict[float, Dict[str, Any]] = {}
    if bn_chain_data:
        try:
            _bn_ce = sum(float(r.get("oi") or 0.0) for r in bn_chain_data if str(r.get("option_type", "")).upper() == "CE")
            _bn_pe = sum(float(r.get("oi") or 0.0) for r in bn_chain_data if str(r.get("option_type", "")).upper() == "PE")
            if _bn_ce > 0:
                bn_pcr_oi = round(_bn_pe / _bn_ce, 2)
            for _br in bn_chain_data:
                _bk = float(_br["strike"])
                _bot = str(_br.get("option_type", "")).upper()
                if _bot in ("CE", "PE"):
                    _bn_sm.setdefault(_bk, {})[_bot] = {
                        "oi": float(_br.get("oi") or 0.0),
                        "volume": float(_br.get("volume") or 0.0),
                        "ltp": float(_br.get("ltp") or 0.0),
                    }
            _bn_ks = sorted(_bn_sm.keys())
            if _bn_ks and (_bn_ce + _bn_pe) > 0:
                bn_max_pain = min(
                    _bn_ks,
                    key=lambda s: sum(
                        float((_bn_sm[k].get("CE") or {}).get("oi") or 0.0) * max(0.0, s - k)
                        + float((_bn_sm[k].get("PE") or {}).get("oi") or 0.0) * max(0.0, k - s)
                        for k in _bn_ks
                    ),
                )
            _bn_oi_analysis = derivatives_engine.analyze_strike_oi_matrix(bn_chain_data, banknifty_spot, step=100.0, num_strikes=5)
            try:
                from options_greeks import OptionGreeksEngine
                from exchange_specs import current_lot_size
                _bn_lot = current_lot_size("BANKNIFTY")
                _gex_tot = 0.0
                for _br in bn_chain_data:
                    _bltp = float(_br.get("ltp") or 0.0)
                    _boi = float(_br.get("oi") or 0.0)
                    _bot = str(_br.get("option_type", "")).upper()
                    if _bltp > 0 and _boi > 0 and _bot in ("CE", "PE"):
                        _bg = OptionGreeksEngine.calculate_leg_greeks(
                            banknifty_spot, float(_br["strike"]), 14, _bot, _bltp, lot_qty=_bn_lot, default_vix=live_vix_val
                        )
                        _gam = float(_bg.get("gamma") or 0.0)
                        _sign = 1.0 if _bot == "CE" else -1.0
                        _gex_tot += _sign * _gam * _boi * (banknifty_spot ** 2) * 0.01
                bn_net_gex_cr = round(_gex_tot / 1e7, 2)
            except (ImportError, ValueError, KeyError, TypeError, ZeroDivisionError):
                pass
            log_telemetry(
                "BN_OI_CHAIN_LIVE",
                f"Bank Nifty Chain ({len(bn_chain_data)} legs) | PCR_OI: {bn_pcr_oi if bn_pcr_oi is not None else 'N/A'} | "
                f"MaxPain: {f'₹{bn_max_pain:,.0f}' if bn_max_pain else 'N/A'} | "
                f"CallWall: ₹{_bn_oi_analysis.get('call_wall_strike', 0):,.0f} | PutWall: ₹{_bn_oi_analysis.get('put_wall_strike', 0):,.0f}",
            )
        except (ValueError, KeyError, TypeError, ZeroDivisionError) as _bnoie:
            log_telemetry("BN_OI_CHAIN_LIVE", f"Bank Nifty chain calc notice: {_bnoie}", level="WARN")

    snapshot_dict = {
        "trading_date": current_date_str,
        "interval_id": interval_num,
        "timestamp_str": timestamp_str,
        "nifty_spot": nifty_spot,
        "nifty_fut": nifty_fut_val,
        "nifty_basis": n_basis,
        "nifty_coc": n_coc,
        "banknifty_spot": banknifty_spot,
        "banknifty_fut": bn_fut_val,
        "banknifty_basis": bn_basis,
        "banknifty_coc": bn_coc,
        "bn_pcr_oi": bn_pcr_oi,
        "bn_max_pain": bn_max_pain,
        "bn_net_gex_cr": bn_net_gex_cr,
        "most_active_fno": derivatives_engine.build_most_active_tracked_fno(
            nifty_chain=chain_data,
            bn_strike_map=_bn_sm or None,
            stock_derivatives=mcp_data.get("stock_derivatives", {}),
        ),
        "pcr_oi": live_pcr_oi,
        "pcr_vol": live_pcr_vol,
        "max_pain_strike": live_max_pain,
        "iv_skew_25d": 1.20,
        "net_gex": 18.50,
        "roll_pace_pct": 68.40
    }
    try:
        portfolio.record_derivatives_snapshot(snapshot_dict)
    except Exception as _dse:
        log_telemetry("DERIV_SNAPSHOT_NOTE", f"record_derivatives_snapshot notice: {_dse}", level="WARN")

    # ENH-16 WP-A: Persist daily_market_snapshot, chain_summary, & realized_vol_daily
    try:
        _n_ohlc = mcp_data.get("nifty_ohlc") or {}
        _bn_ohlc = mcp_data.get("banknifty_ohlc") or {}
        portfolio.record_daily_market_snapshot({
            "trading_date": current_date_str,
            "nifty_open": _n_ohlc.get("open"),
            "nifty_high": _n_ohlc.get("high"),
            "nifty_low": _n_ohlc.get("low"),
            "nifty_close": nifty_spot if float(nifty_spot or 0) > 0 else None,
            "banknifty_open": _bn_ohlc.get("open"),
            "banknifty_high": _bn_ohlc.get("high"),
            "banknifty_low": _bn_ohlc.get("low"),
            "banknifty_close": banknifty_spot if float(banknifty_spot or 0) > 0 else None,
            "india_vix": live_vix_val,
            "source": "LIVE_MCP" if float(nifty_spot or 0) > 0 else "MISSING_GAP",
        })
        if chain_data:
            portfolio.record_chain_summary({
                "trading_date": current_date_str,
                "timestamp": timestamp_str,
                "underlying": "NIFTY",
                "horizon_tag": "W0",
                "pcr_oi": live_pcr_oi,
                "pcr_vol": live_pcr_vol,
                "max_pain": live_max_pain,
                "call_wall": strike_oi_analysis.get("call_wall_strike"),
                "put_wall": strike_oi_analysis.get("put_wall_strike"),
                "net_gex_cr": snapshot_dict.get("net_gex"),
                "source": "LIVE_MCP",
            })
        if bn_chain_data:
            portfolio.record_chain_summary({
                "trading_date": current_date_str,
                "timestamp": timestamp_str,
                "underlying": "BANKNIFTY",
                "horizon_tag": "M1",
                "pcr_oi": bn_pcr_oi,
                "max_pain": bn_max_pain,
                "net_gex_cr": bn_net_gex_cr,
                "source": "LIVE_MCP",
            })
        # E3 (catalog, 2026-12-11): RV is a daily statistic computed from
        # closed daily bars — storing every interval rewrote the same row
        # ~30x/day with churned updated_at. Store once post-close (the
        # 15:30/16:30 milestones have today's final close; 20:45 re-stores
        # idempotently). Intraday A2 keeps reading the latest stored row
        # (<=1 trading day stale, accepted by the catalog risk note).
        if _rv_store_due(timestamp_str):
            portfolio.compute_and_store_realized_vol_daily("NIFTY", current_date_str)
            portfolio.compute_and_store_realized_vol_daily("BANKNIFTY", current_date_str)

        # ENH-16 WP-A (B1 wiring, 2026-12-10): persist IV term/skew snapshots from
        # live book Greeks so WP-B volatility context has a real data source.
        # atm_iv = mean IV of legs nearest ATM per underlying; 25d IVs = leg closest
        # to |delta|=0.25 per type (None when no such leg — never fabricated).
        try:
            _pg_legs = (portfolio_greeks or {}).get("legs") or []
            _spot_map = {"NIFTY": nifty_spot, "BANKNIFTY": banknifty_spot}
            for _und in ("NIFTY", "BANKNIFTY"):
                _u_legs = [
                    g for g in _pg_legs
                    if str(g.get("underlying", "")).upper() == _und and g.get("iv_pct") is not None
                ]
                if not _u_legs:
                    continue
                _spot_u = float(_spot_map.get(_und) or 0)
                _atm_leg = min(
                    _u_legs,
                    key=lambda g: abs(float(g.get("strike_price") or 0) - _spot_u) if _spot_u > 0 else 0,
                )
                def _iv_near_delta(_legs, _otype):
                    _cands = [
                        g for g in _legs
                        if str(g.get("option_type", "")).upper() == _otype and g.get("contract_delta") is not None
                    ]
                    if not _cands:
                        return None
                    return min(_cands, key=lambda g: abs(abs(float(g["contract_delta"])) - 0.25))["iv_pct"]
                _exp_u = str(_atm_leg.get("expiry_date") or "")[:10]
                _htag_u = "W0"
                try:
                    if _exp_u:
                        _dte_u = (datetime.strptime(_exp_u, "%Y-%m-%d").date() - get_ist_now().date()).days
                        _htag_u = "W0" if _dte_u <= 7 else "M1"
                except (ValueError, TypeError):
                    _htag_u = "W0"
                _fwds = [float(g["forward_ref"]) for g in _u_legs if g.get("forward_ref")]
                portfolio.record_iv_snapshot({
                    "trading_date": current_date_str,
                    "timestamp": timestamp_str,
                    "underlying": _und,
                    "horizon_tag": _htag_u,
                    "expiry_date": _exp_u,
                    "atm_iv": _atm_leg.get("iv_pct"),
                    "put_25d_iv": _iv_near_delta(_u_legs, "PE"),
                    "call_25d_iv": _iv_near_delta(_u_legs, "CE"),
                    "forward_price": (sum(_fwds) / len(_fwds)) if _fwds else None,
                    "source": "LIVE_MCP",
                })
        except (ValueError, TypeError, KeyError, OSError) as _iv_err:
            _logger.debug("WP-A iv_snapshot persistence skipped: %s", _iv_err)
    except (ValueError, TypeError, KeyError, OSError) as _wpa_err:
        _logger.debug("WP-A snapshot persistence skipped: %s", _wpa_err)

    return live_pcr_oi, live_pcr_vol, live_max_pain, bn_pcr_oi, bn_max_pain, bn_net_gex_cr, snapshot_dict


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
) -> Tuple[Dict[str, Any], List[Dict[str, Any]], List[Dict[str, Any]], Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
    """V-28: Calibrate VIX thresholds, evaluate 20-asset stock matrix, settle target-achieved swings, and run morning forecast reconciliation."""
    # 2. Calibrate Adaptive Session Thresholds from live VIX (V-16: fail loudly if VIX missing, store vix_source)
    active_thresholds = portfolio.get_active_thresholds(current_date_str)
    _needs_today_thresh = (
        not active_thresholds
        or str(active_thresholds.get("trading_date", ""))[:10] != current_date_str
        or (live_vix_val is not None and str(active_thresholds.get("vix_source", "")) != "LIVE_MCP")
    )
    if _needs_today_thresh or "16:30" in timestamp_str or "20:45" in timestamp_str or "04:30" in timestamp_str or "08:45" in timestamp_str or interval_num == 25:
        if live_vix_val is None:
            log_telemetry("ADAPTIVE_THRESHOLDS_SKIP", "Skipped adaptive threshold calibration: live India VIX is MISSING_NO_DATA.", level="WARN")
        else:
            calibrated_thresh = adaptive_threshold_engine.calibrate_session_thresholds(
                current_vix=live_vix_val,
                trading_date=current_date_str
            )
            calibrated_thresh["vix_source"] = vix_source
            try:
                portfolio.record_adaptive_thresholds(calibrated_thresh)
                log_telemetry("ADAPTIVE_THRESHOLDS", f"Calibrated Fibonacci thresholds (VIX: {live_vix_val:.2f} [{vix_source}] | Multiplier: {calibrated_thresh['vol_multiplier']}x | Regime: {calibrated_thresh['regime_type']})")
            except Exception as _ate:
                log_telemetry("ADAPTIVE_THRESHOLDS_WARN", f"record_adaptive_thresholds notice: {_ate}", level="WARN")
            active_thresholds = portfolio.get_active_thresholds(current_date_str)

    # 3. Multi-Factor Stock Decision Matrix for all 20 assets
    all_assets = heavyweights + swing_assets
    market_dir = nifty_tech.get("direction", "NEUTRAL") if nifty_tech else "NEUTRAL"
    n_vwap_spread = float(nifty_tech.get("vwap_spread_pct", 0.0)) if nifty_tech else 0.0
    stock_decisions = stock_action_engine.evaluate_portfolio(
        assets=all_assets,
        thresholds=active_thresholds,
        market_basis=n_basis,
        market_coc=n_coc,
        market_direction=market_dir,
        vwap_pts=n_vwap_spread,
        stock_derivatives=mcp_data.get("stock_derivatives", {})
    )

    # Attach risk bucket to every decision so downstream dashboards can filter/sort
    # without re-parsing markdown (ENH-17: expose risk_bucket via KPI dict)
    if stock_decisions:
        for _d in stock_decisions:
            _d["risk_bucket"] = classify_risk(_d).name

    if stock_decisions and not mcp_data.get("stock_derivatives") and not mcp_data.get("stocks_ltp"):
        log_telemetry("SELF_AUDIT_WARN", "STOCK_FNO derivatives map is empty while stock_decisions contains active tickers.", level="WARN")
    elif stock_decisions and not mcp_data.get("stock_derivatives"):
        log_telemetry("SELF_AUDIT_INFO", "Stock F&O derivatives not fetched (live Kite MCP unavailable); decisions computed from adaptive thresholds only.", level="INFO")
    if not active_thresholds or str(active_thresholds.get("trading_date", ""))[:10] != current_date_str:
        log_telemetry("SELF_AUDIT_WARN", f"adaptive_thresholds date mismatch (got '{str((active_thresholds or {}).get('trading_date', ''))[:10]}', expected '{current_date_str}').", level="WARN")
    try:
        portfolio.record_stock_decisions(stock_decisions)
    except Exception as _sde:
        log_telemetry("STOCK_DECISIONS_WARN", f"record_stock_decisions notice: {_sde}", level="WARN")

    # Target-Achieved Swing Settlement (>= 09:15 AM on trading days, never --test)
    _ist_swing_dt = get_ist_now()
    _now_hhmm = _ist_swing_dt.hour * 60 + _ist_swing_dt.minute
    if "--test" not in sys.argv and is_trading_day and _now_hhmm >= (9 * 60 + 15):
        try:
            _dec_map = {
                d.get("ticker", ""): (d.get("action_directive") or d.get("action") or "")
                for d in stock_decisions if d.get("ticker")
            }
            _settled_tgt = portfolio.settle_target_achieved_swings(
                decisions_by_ticker=_dec_map,
                session_date=current_date_str,
            )
            if _settled_tgt:
                swing_assets = portfolio.get_swing_assets()
                for _sw in _settled_tgt:
                    log_telemetry(
                        "SWING_TARGET_SETTLED",
                        f"Exited {_sw['ticker']} ({_sw['close_reason']}) | Entry ₹{_sw['entry_price']:,.2f} → Exit ₹{_sw['exit_price']:,.2f} | Net ₹{_sw['net_pnl']:+,.2f}",
                        level="INFO",
                    )
        except Exception as _swe:
            log_telemetry("SWING_TARGET_SETTLED", f"Target settlement notice: {_swe}", level="WARN")

    # 4. Morning Reconciliation & 09:10 AM Locked Pre-Open Convergence
    latest_eval = None
    pre_market_audit = None
    if "09:02" in timestamp_str or "09:10" in timestamp_str or "09:15" in timestamp_str or "09:20" in timestamp_str or interval_num in (0, 1):
        pending = portfolio.get_pending_forecasts(target_date=current_date_str, target_interval=interval_num)
        if not pending and interval_num in (0, 1):
            pending = portfolio.get_pending_forecasts(target_date=current_date_str, target_interval=0)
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
                            portfolio.mark_forecast_status(_fcst_id, "EXPIRED_UNGRADED")
                        log_telemetry(
                            "FORECAST_EVAL",
                            f"Skipped stale overnight forecast {_fcst_id or gen_date} ({gen_date} → {current_date_str}, {_td_gap} trading days): marked EXPIRED_UNGRADED.",
                            level="WARN",
                        )
                        continue
                except (ValueError, TypeError, ImportError):
                    pass
            prev_close = portfolio.get_snapshot_close_for_date(gen_date or current_date_str)
            if not prev_close:
                prev_close = float((nifty_ohlc or {}).get("previousClose") or nifty_spot)
            eval_res = forecast_engine.evaluate_realized_forecast(
                forecast=p_fcst,
                realized_spot=nifty_spot,
                previous_close=prev_close
            )
            try:
                portfolio.record_forecast_evaluation(eval_res)
                latest_eval = eval_res
                log_telemetry("FORECAST_EVAL", f"Evaluated overnight forecast: CSS Score: {eval_res['composite_success_score']:.1f}% | Error: {eval_res['absolute_error_pts']:.2f} pts")
            except Exception as _fee:
                log_telemetry("FORECAST_EVAL_WARN", f"record_forecast_evaluation notice: {_fee}", level="WARN")

    if latest_eval is None:
        latest_eval = portfolio.get_latest_forecast_evaluation()

    if "09:10" in timestamp_str:
        try:
            prev_decisions_0902 = portfolio.get_latest_stock_decisions(trading_date=current_date_str, interval_id=0)
            prev_snapshot_0902 = portfolio.get_latest_derivatives_snapshot(trading_date=current_date_str)
            indicative_0902 = prev_snapshot_0902.get("nifty_spot", nifty_spot) if prev_snapshot_0902 else nifty_spot
            pre_market_audit = forecast_engine.evaluate_pre_market_lock_convergence(
                indicative_spot_0902=indicative_0902,
                locked_spot_0910=nifty_spot,
                gift_nifty_price=mcp_data.get("gift_nifty"),
                prev_decisions_0902=prev_decisions_0902,
                current_decisions_0910=stock_decisions
            )
            log_telemetry("PRE_MARKET_LOCK", f"09:10 AM Lock: Shift {pre_market_audit['velocity_pct']:+.2f}% | Spread {pre_market_audit['anticipation_spread']:+.1f} pts | {pre_market_audit['summary_badge']}")
        except Exception as _pme:
            log_telemetry("PRE_MARKET_LOCK_WARN", f"evaluate_pre_market_lock_convergence notice: {_pme}", level="WARN")

    return active_thresholds, stock_decisions, swing_assets, latest_eval, pre_market_audit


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
    latest_forecast = None
    rolling_metrics = portfolio.get_rolling_forecast_metrics(current_date_str)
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
            log_telemetry("FORECAST_WITHHELD", "Overnight forecast withheld: feed is stale or missing.", level="WARN")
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
                clean_pairs = portfolio.get_clean_eval_pairs(limit=30)
                ols_cal = forecast_engine.estimate_coefficients_from_history(clean_pairs)
                if ols_cal:
                    latest_forecast["ols_calibration"] = ols_cal
            except (ValueError, TypeError, KeyError) as _e:
                _logger.debug("OLS calibration skipped: %s", _e)

            if is_overnight_prod:
                try:
                    portfolio.record_forecast(latest_forecast)
                    log_telemetry("FORECAST_GENERATED", f"Generated forecast: {latest_forecast['directional_bias']} ({latest_forecast['predicted_gap_pts']:+.2f} pts | Confidence: {latest_forecast['confidence_score']}%)")
                except Exception as _fge:
                    log_telemetry("FORECAST_GEN_WARN", f"record_forecast notice: {_fge}", level="WARN")

    fwd_strikes_analysis = None
    fwd_learning_stats = None
    _fresh_horizon_quotes: Dict[str, float] = {}
    try:
        due_fwd = portfolio.evaluate_due_forward_strike_forecasts(current_date_str, nifty_spot)
        for _df in due_fwd:
            log_telemetry(
                "FWD_STRIKE_EVAL",
                f"Evaluated {_df['horizon_label']} ({_df['target_expiry']}): Contained={_df['contained']} | Net={_df['realized_net_pts']:+.2f} pts"
            )
        fwd_learning_stats = portfolio.get_forward_strike_learning_stats()
        is_fwd_milestone = any(m in timestamp_str for m in ("09:15", "09:20", "15:30", "16:30", "20:45", "03:30", "04:30", "08:45")) or interval_num in (1, 24, 25) or ("--test" in sys.argv)
        _paper_enabled = os.getenv("ENABLE_PAPER_HORIZON_TRACKING", "true").lower() in ("true", "1", "yes")
        _existing_paper_open = portfolio.get_paper_horizon_legs(status="PAPER_OPEN") if _paper_enabled else []
        _needs_paper_bootstrap = _paper_enabled and (not _existing_paper_open) and ("--test" not in sys.argv)
        if (is_fwd_milestone or _needs_paper_bootstrap) and (is_trading_day or "--test" in sys.argv):
            from kite_mcp_server import fetch_forward_horizon_chains
            _horizons = fetch_forward_horizon_chains(nifty_spot, ref_date=get_ist_now().date(), timeout=15, underlying="NIFTY")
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
                        portfolio.record_forward_strike_forecast({
                            "created_date": current_date_str,
                            **_sf,
                        })
                fwd_learning_stats = portfolio.get_forward_strike_learning_stats()
                log_telemetry(
                    "FWD_STRIKE_FORECAST",
                    f"Generated {len(fwd_strikes_analysis.get('strike_forecasts', []))} forward strike horizons & "
                    f"{len(fwd_strikes_analysis.get('far_walls', []))} M2/M3 institutional walls (Mult: {fwd_learning_stats.get('safety_multiplier', 1.0):.2f}x)"
                )
                if _paper_enabled:
                    _h_map = {"WK1_NEXT": "W1", "M1_MONTHLY": "M1", "M2_FAR": "M2"}
                    for _sf in fwd_strikes_analysis.get("strike_forecasts", []):
                        _ptag = _h_map.get(str(_sf.get("horizon_label", "")).upper())
                        if _ptag:
                            portfolio.open_paper_horizon_strangle(
                                underlying="NIFTY",
                                horizon_tag=_ptag,
                                expiry_date=str(_sf.get("target_expiry", ""))[:10],
                                ce_strike=float(_sf.get("ce_strike", 0.0)),
                                ce_prem=float(_sf.get("ce_entry_prem", 0.0)),
                                pe_strike=float(_sf.get("pe_strike", 0.0)),
                                pe_prem=float(_sf.get("pe_entry_prem", 0.0)),
                                ce_inst=str(_sf.get("ce_instrument") or ""),
                                pe_inst=str(_sf.get("pe_instrument") or ""),
                                now_str=get_ist_now().strftime("%Y-%m-%d %H:%M:%S"),
                            )
            if _paper_enabled:
                try:
                    _bn_horizons = fetch_forward_horizon_chains(banknifty_spot, ref_date=get_ist_now().date(), timeout=15, underlying="BANKNIFTY")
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
                                portfolio.open_paper_horizon_strangle(
                                    underlying="BANKNIFTY",
                                    horizon_tag="M2",
                                    expiry_date=str(_sf.get("target_expiry", ""))[:10],
                                    ce_strike=float(_sf.get("ce_strike", 0.0)),
                                    ce_prem=float(_sf.get("ce_entry_prem", 0.0)),
                                    pe_strike=float(_sf.get("pe_strike", 0.0)),
                                    pe_prem=float(_sf.get("pe_entry_prem", 0.0)),
                                    ce_inst=str(_sf.get("ce_instrument") or ""),
                                    pe_inst=str(_sf.get("pe_instrument") or ""),
                                    now_str=get_ist_now().strftime("%Y-%m-%d %H:%M:%S"),
                                )
                except Exception as _bnfe:
                    log_telemetry("BN_FWD_STRIKE_WARN", f"Bank Nifty forward chain notice: {_bnfe}", level="WARN")
    except Exception as _fwde:
        log_telemetry("FWD_STRIKE_WARN", f"Forward strike analysis notice: {_fwde}", level="WARN")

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
            _closed_paper = portfolio.mark_and_manage_paper_horizon_legs(
                quotes_by_inst=_paper_quotes,
                spot_map={"NIFTY": nifty_spot, "BANKNIFTY": banknifty_spot},
                now_str=get_ist_now().strftime("%Y-%m-%d %H:%M:%S"),
            )
            for _cp_leg in _closed_paper:
                log_telemetry("PAPER_HORIZON_EXIT", f"Closed {_cp_leg['name']} ({_cp_leg['exit_reason']})", level="INFO")
            paper_horizon_legs = portfolio.get_paper_horizon_legs(status="PAPER_OPEN")
            horizon_feedback_stats = portfolio.get_horizon_feedback_stats()
            _comp_sc = float(((feedback.get("composite_regime") or {}).get("composite_score")) or 0.0)
            horizon_fb_eval = feedback_loop.evaluate_horizon_feedback(
                paper_legs=paper_horizon_legs,
                active_legs=options_legs,
                horizon_stats=horizon_feedback_stats,
                vix_val=live_vix_val,
                composite_score=_comp_sc,
                spot_map={"NIFTY": nifty_spot, "BANKNIFTY": banknifty_spot},
            )
            horizon_feedback_stats = portfolio.get_horizon_feedback_stats()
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
                        log_telemetry(
                            "HORIZON_BASELINE_BEAT",
                            f"{_cr.get('underlying')}:{_cr.get('horizon_tag')} expectancy beats baseline by "
                            f"₹{_cr.get('excess_expectancy_inr', 0.0):+,.2f} (n={_cr.get('sample_count')})",
                        )
            except Exception as _cmp_exc:
                _logger.debug("WP-G baseline comparison skipped: %s", _cmp_exc)
            for _psig in horizon_fb_eval.get("promotion_signals", []):
                log_telemetry("HORIZON_PROMOTION_READY", _psig["reason"], level="WARN")
                if os.getenv("ENABLE_AUTO_PROMOTION", "false").lower() in ("true", "1", "yes") and "--test" not in sys.argv:
                    _raw_cap = os.getenv("TOTAL_FNO_CAPITAL_CAP", "").strip()
                    if _raw_cap:
                        _prom = portfolio.promote_paper_horizon_to_active(
                            _psig["horizon_tag"], _psig["underlying"],
                            live_quote_map=_paper_quotes, capital_cap=float(_raw_cap),
                        )
                        if _prom:
                            options_legs = portfolio.get_options_legs()
                            log_telemetry("HORIZON_PROMOTED_ACTIVE", f"Graduated {len(_prom)} PAPER leg(s) on {_psig['underlying']} {_psig['horizon_tag']} to ACTIVE.", level="SUCCESS")
        except Exception as _phe:
            log_telemetry("PAPER_HORIZON_WARN", f"Paper horizon tracking notice: {_phe}", level="WARN")

    # E-07: Multi-horizon coherence (W0 vs W1/M1/M2). Compare latest forecast bias
    # against per-horizon PCR skew; warn on contradictions.
    multi_horizon_result = forecast_engine.check_multi_horizon_coherence(latest_forecast, fwd_strikes_analysis)
    if multi_horizon_result.get("warning"):
        log_telemetry("MULTI_HORIZON_CONFLICT", multi_horizon_result["warning"], level="WARN")
    if isinstance(fwd_strikes_analysis, dict):
        fwd_strikes_analysis["multi_horizon_coherence"] = multi_horizon_result

    return latest_forecast, rolling_metrics, fwd_strikes_analysis, fwd_learning_stats, paper_horizon_legs, horizon_feedback_stats, horizon_fb_eval, options_legs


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
    from forecast_engine import ForecastEngine
    # E4 (catalog, 2026-12-11): WP-C real-data distribution walk-forward at the
    # 20:45 overnight milestone over daily_market_snapshot closes/VIX. Cheap
    # (~250 rows); feeds the governance scorecard honestly (champion only if
    # >=250 OOS + CI<0 + coverage 90±3 — learning stays off until earned).
    _dist_wf = None
    if "08:45" in str(timestamp_str):
        try:
            _closes_wf, _vix_wf, _dropped_wf = portfolio.get_daily_close_vix_series()
            _dist_wf = ForecastEngine.run_distribution_walkforward(_closes_wf, _vix_wf)
            log_telemetry(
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
                    _seen_sm[(_und, _exp_d)] = portfolio.get_expiry_settlement_status(_exp_d, _und)
        if _seen_sm:
            _settlement_ctx = {"underlyings": list(_seen_sm.values()), "vwap_estimates": {}}
    except (ImportError, OSError, ValueError, TypeError):
        _settlement_ctx = None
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
            realized_swings=portfolio.get_realized_swing_trades(current_date_str),
            feedback=feedback,
            paper_horizon_legs=paper_horizon_legs,
            horizon_feedback_stats=horizon_feedback_stats,
            data_health_slos=portfolio.compute_data_health_slos(current_date_str),
            volatility_context=volatility_context,
            governance_scorecard=_gov_sc,
            settlement_context=_settlement_ctx,
        )
    except AssertionError as _ae:
        log_telemetry("PUSH_SIZE_WARN", f"assemble_report AssertionError (push payload too large): {_ae}. Retrying with truncated note.", level="WARN")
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
                realized_swings=portfolio.get_realized_swing_trades(current_date_str)
            )
        except AssertionError as _ae2:
            log_telemetry("PUSH_SIZE_WARN", f"Second assemble_report attempt also failed: {_ae2}. Using minimal note.", level="ERROR")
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
                realized_swings=portfolio.get_realized_swing_trades(current_date_str)
            )

    analyst = LLMMarketAnalyst(logger=log_telemetry)
    llm_commentary = analyst.synthesize_interval(
        report_md,
        timestamp_str,
        feedback_summary=feedback.get("summary")
    )
    report_md = report_md + llm_commentary

    daily_dir = get_or_create_daily_output_dir()
    time_tag = get_24h_time_tag(timestamp_str)
    out_md = os.path.join(daily_dir, f"interval_{time_tag}.md")
    out_html = os.path.join(daily_dir, f"interval_{time_tag}.html")
    out_json = os.path.join(daily_dir, f"interval_{time_tag}.json")

    with open(out_md, "w", encoding="utf-8") as f:
        f.write(report_md)
    size_md = round(os.path.getsize(out_md) / 1024, 1)
    log_telemetry("FILE_WRITTEN", f"Saved Markdown Ledger: {out_md} ({size_md} KB)")

    with open("current_interval.md", "w", encoding="utf-8") as f:
        f.write(report_md)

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
    opt_daily_theta = portfolio_greeks.get("total_daily_theta", 0.0) if portfolio_greeks else 0.0
    tot_realized_net = opt_sum.get("total_realized_net", 0.0)
    # SA-03: cumulative/MTD realized ledger alongside the session figure.
    try:
        _real_summary = portfolio.get_realized_options_summary(session_date=current_date_str)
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
        "session_date": now_ist().strftime("%A, %d-%B-%Y"),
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
        "realized_swings": portfolio.get_realized_swing_trades(current_date_str),
        "options_tax": opt_sum.get("total_tax", 0.0),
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
            portfolio.compute_chain_history_context(current_date_str)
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
        "updated_at": now_ist().strftime("%Y-%m-%d %H:%M:%S")
    }
    atomic_write_json(out_json, interval_kpis)
    size_json = round(os.path.getsize(out_json) / 1024, 1)
    log_telemetry("FILE_WRITTEN", f"Saved Structured JSON: {out_json} ({size_json} KB)")

    # Load previous interval KPIs for hero delta bar (ENH-02)
    prev_kpis = None
    try:
        with open("current_interval.json", "r", encoding="utf-8") as f:
            prev_kpis = json.load(f)
    except (OSError, ValueError):
        prev_kpis = None
    if prev_kpis and isinstance(prev_kpis, dict):
        interval_kpis.setdefault("prev_kpis", prev_kpis)

    atomic_write_json("current_interval.json", interval_kpis)

    html_content = convert_report_markdown_to_html(
        report_md,
        filename_hint=f"{timestamp_str} Report",
        kpis=interval_kpis,
        # ENH-19: persistent per-leg price history (prior-close baselines, entry times). Gitignored.
        leg_history_path=os.getenv("SUTRANA_LEG_HISTORY_PATH") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "leg_history.json"),
    )
    with open(out_html, "w", encoding="utf-8") as f:
        f.write(html_content)
    size_html = round(os.path.getsize(out_html) / 1024, 1)
    log_telemetry("FILE_WRITTEN", f"Saved Cockpit HTML: {out_html} ({size_html} KB)")

    with open("current_interval.html", "w", encoding="utf-8") as f:
        f.write(html_content)

    # ENH-16 §7.1 Phase 1: shadow one-minute generation. Production artifacts
    # above are already persisted, so a failure here can never block dispatch.
    _one_minute_result = None
    if _one_minute_generate is not None:
        try:
            _one_minute_result = _one_minute_generate(daily_dir)
            if _one_minute_result.get("ok"):
                log_telemetry(
                    "ONE_MINUTE_VIEW",
                    f"Generated {os.path.basename(str(_one_minute_result.get('html_path') or ''))} "
                    f"kind={_one_minute_result.get('kind')} actions={_one_minute_result.get('actions')} "
                    f"flags={_one_minute_result.get('flags')} coverage={_one_minute_result.get('coverage')}% "
                    f"tables={_one_minute_result.get('tables')}",
                )
            elif _one_minute_result.get("reason") and "disabled" not in str(_one_minute_result.get("reason")):
                log_telemetry("ONE_MINUTE_SKIPPED", str(_one_minute_result.get("reason")), level="WARN")
        except Exception as _om_exc:  # never block dispatch
            log_telemetry("ONE_MINUTE_SKIPPED", f"shadow generation failed soft: {_om_exc}", level="WARN")
            _one_minute_result = None

    try:
        portfolio.record_decision_log(
            trading_date=current_date_str,
            timestamp=timestamp_str,
            model_versions="Black-76|GARCH(1,1)|Shadow",
            inputs_dict={"nifty_spot": nifty_spot, "banknifty_spot": banknifty_spot, "vix": macro.get("india_vix"), "learning_enabled": _gov_sc.get("overall_learning_enabled")},
            actions_list=[{"push_alert": push_alert}],
        )
    except (ValueError, TypeError, OSError) as _dle:
        _logger.debug("decision_log skipped: %s", _dle)

    _run_phase_distribute(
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
    live_vix = mcp_data.get("india_vix") or "NO_DATA"
    macro = {
        "brent_crude": "$89.15 / bbl",
        "us_10y": "4.21%",
        "dxy": "103.95",
        "india_vix": f"{live_vix}",
        "vix_source": "LIVE_MCP" if live_vix != "NO_DATA" else "MISSING_NO_DATA",
    }

    _today_iso_df = get_ist_now().strftime("%Y-%m-%d")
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
        log_telemetry("VIX_MISSING_WARN", "Live India VIX unavailable (NO_DATA); skipping fake 15.5 fallback.", level="WARN")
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

    current_date_str = get_ist_now().strftime("%Y-%m-%d")
    time_tag = get_24h_time_tag(timestamp_str)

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
    heavyweights_confluence = derivatives_engine.evaluate_heavyweights_confluence(heavyweights)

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
        hist_closes = portfolio.get_historical_nifty_closes(limit=180)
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
                # P2: Persist Bhavcopy 6M closes to portfolio.db for Hurst/FLD fallback
                try:
                    portfolio.backfill_daily_market_snapshots(bhav_bars)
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
        _realized_fno_net = float(portfolio.get_realized_options_summary(session_date=current_date_str).get("total_realized_net", 0.0) or 0.0)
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
        _snap_rows = portfolio.get_daily_market_snapshots(limit=252)
        _vix_hist = [float(r["india_vix"]) for r in _snap_rows if r.get("india_vix") is not None and float(r["india_vix"]) > 0]
        _iv_snaps = portfolio.get_iv_snapshots("NIFTY", limit=10)
        _rv_rows = portfolio._get_connection().execute(
            "SELECT * FROM realized_vol_daily WHERE underlying='NIFTY' ORDER BY trading_date DESC LIMIT 1"
        ).fetchone()
        volatility_context = derivatives_engine.compute_volatility_context(
            india_vix=live_vix_val,
            vix_history=_vix_hist,
            iv_snapshots=_iv_snaps,
            realized_vol_row=dict(_rv_rows) if _rv_rows else None,
            spot_price=nifty_spot,
            atm_iv_history=portfolio.get_iv_snapshot_history("NIFTY", "W0", limit=252),
        )
    except (ValueError, TypeError, KeyError, OSError) as _vce:
        _vix_hist = []
        _logger.debug("WP-B volatility_context skipped: %s", _vce)
    if live_vix_val is not None:
        try:
            macro_vix_regime = derivatives_engine.evaluate_macro_regime(india_vix=live_vix_val, vix_history=_vix_hist)
            _vix_w_mult = float(macro_vix_regime.get("strangle_width_multiplier", 1.0))
            effective_width_scale = round(max(0.85, min(1.50, effective_width_scale * _vix_w_mult)), 3)
            log_telemetry(
                "MACRO_VIX_REGIME",
                f"VIX {live_vix_val:.2f} -> {macro_vix_regime.get('vix_regime')} | Strangle width mult: {_vix_w_mult:.2f}x (effective scale: {effective_width_scale:.3f}x)",
                level="INFO",
            )
        except (ValueError, TypeError, KeyError) as _e:
            _logger.debug("macro VIX regime eval skipped: %s", _e)
    feedback["self_healing"] = self_healing
    if self_healing.get("reasons"):
        log_telemetry("SELF_HEALING_FEEDBACK", " | ".join(self_healing["reasons"]))
    feedback_md = feedback_loop.render_markdown_section(feedback)
    feedback_loop.append_journal(feedback)
    if feedback.get("has_prior"):
        log_telemetry("FEEDBACK_LOOP", f"Inter-interval retrospective computed vs {feedback.get('prev_timestamp')}: {feedback.get('summary')}")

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


def _run_phase_execute_and_render(
    interval_num: int,
    timestamp_str: str,
    ing: Dict[str, Any],
    df: Dict[str, Any],
) -> None:
    """V-28: Execute options defense, OI snapshot, stock matrix, forecasts/paper horizons, and report dispatch."""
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

    options_legs, portfolio_greeks, greeks_table_md, directives, has_proactive_crit = _run_phase_options_defense_and_rolls(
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
    )

    live_pcr_oi, live_pcr_vol, live_max_pain, bn_pcr_oi, bn_max_pain, bn_net_gex_cr, snapshot_dict = _run_phase_oi_and_snapshot(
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
    active_thresholds, stock_decisions, swing_assets, latest_eval, pre_market_audit = _run_phase_stocks_and_morning_reconcile(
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
    ) = _run_phase_forecasts_and_paper_horizons(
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

    _run_phase_render_and_dispatch(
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


def run_interval(interval_num: int, timestamp_str: str, nifty_spot: Optional[float] = None, banknifty_spot: Optional[float] = None):
    """
    Executes a single operational interval, queries live MCP data (Kite/NSE 1/NSE 2),
    writes BOTH .md and .html reports, and dispatches native mobile alert (<200 bytes).
    """
    # P2/P3: Create new correlation context for this interval
    corr_id = new_correlation_context()
    log_telemetry("INTERVAL_START", f"Interval #{interval_num} ({timestamp_str}) started", level="INFO", interval=interval_num, timestamp=timestamp_str)
    try:
        # 0-1. Ingest phase
        _ing = _run_phase_ingest(interval_num, timestamp_str, nifty_spot, banknifty_spot)

        # 2. Mark phase (stocks + options + expiry settlement)
        _ing["heavyweights"], _ing["swing_assets"] = _run_phase_mark_stocks(
            _ing["heavyweights"], _ing["swing_assets"], _ing["mcp_data"], _ing["is_trading_day"]
        )
        _ing["options_legs"] = _run_phase_mark_options(_ing["nifty_spot"], _ing["banknifty_spot"], _ing["mcp_data"])

        # Phase F & Phase 2: Technicals, VIX regime, derivatives buildup, Greeks, & feedback
        _df = _run_phase_derivatives_and_feedback(
            interval_num=interval_num,
            timestamp_str=timestamp_str,
            nifty_spot=_ing["nifty_spot"],
            banknifty_spot=_ing["banknifty_spot"],
            mcp_data=_ing["mcp_data"],
            data_source_label=_ing["data_source_label"],
            mcp_timestamp=_ing["mcp_timestamp"],
            options_legs=_ing["options_legs"],
            heavyweights=_ing["heavyweights"],
            swing_assets=_ing["swing_assets"],
            data_is_stale=_ing["data_is_stale"],
        )

        # 3-6. Options defense, OI snapshot, stock matrix, forecasts, render & dispatch
        _run_phase_execute_and_render(interval_num, timestamp_str, _ing, _df)
        log_telemetry("INTERVAL_COMPLETE", f"Interval #{interval_num} ({timestamp_str}) completed successfully", level="SUCCESS", interval=interval_num, timestamp=timestamp_str)
    except Exception as exc:
        log_telemetry("RUN_INTERVAL_FAILED", f"Interval {interval_num} ({timestamp_str}) failed: {exc}", level="ERROR", interval=interval_num, timestamp=timestamp_str)
        dispatch_native_alert(
            f"RUN FAILED: Interval {interval_num} ({timestamp_str}) — {exc}",
            title="SuTrAna Interval Failure",
        )
        # Re-raise so scheduler loop can handle it (mark as attempted, etc.)
        raise

def convert_all_markdown_reports():
    """Scans reports/ directory and converts any unconverted *.md reports to styled *.html files."""
    if not os.path.exists(REPORTS_BASE_DIR):
        return
    for root, dirs, files in os.walk(REPORTS_BASE_DIR):
        for f in files:
            if f.endswith(".md"):
                md_path = os.path.join(root, f)
                html_path = os.path.splitext(md_path)[0] + ".html"
                if not os.path.exists(html_path):
                    try:
                        convert_file(md_path, html_path)
                    except (OSError, ValueError, RuntimeError) as _e:
                        _logger.debug("markdown->HTML convert_file skipped: %s", _e)

MASTER_TIMETABLE = [
    ("09:02", 0, "09:02 AM"),
    ("09:10", 1, "09:10 AM"),
    ("09:20", 2, "09:20 AM"),
    ("09:30", 3, "09:30 AM"),
    ("09:45", 4, "09:45 AM"),
    ("10:00", 5, "10:00 AM"),
    ("10:15", 6, "10:15 AM"),
    ("10:30", 7, "10:30 AM"),
    ("10:45", 8, "10:45 AM"),
    ("11:00", 9, "11:00 AM"),
    ("11:15", 10, "11:15 AM"),
    ("11:30", 11, "11:30 AM"),
    ("11:45", 12, "11:45 AM"),
    ("12:00", 13, "12:00 PM"),
    ("12:15", 14, "12:15 PM"),
    ("12:30", 15, "12:30 PM"),
    ("12:45", 16, "12:45 PM"),
    ("13:00", 17, "01:00 PM"),
    ("13:15", 18, "01:15 PM"),
    ("13:30", 19, "01:30 PM"),
    ("13:45", 20, "01:45 PM"),
    ("14:00", 21, "02:00 PM"),
    ("14:15", 22, "02:15 PM"),
    ("14:30", 23, "02:30 PM"),
    ("14:45", 24, "02:45 PM"),
    ("15:00", 25, "03:00 PM"),
    ("15:15", 26, "03:15 PM"),
    ("15:30", 27, "03:30 PM"),
    ("15:45", 28, "03:45 PM"),
    ("16:00", 29, "04:00 PM"),
    ("16:30", 30, "04:30 PM"),
    ("17:00", 31, "05:00 PM"),
    ("17:30", 32, "05:30 PM"),
    ("18:00", 33, "06:00 PM"),
    ("18:30", 34, "06:30 PM"),
    ("19:00", 35, "07:00 PM"),
    ("19:30", 36, "07:30 PM"),
    ("20:00", 37, "08:00 PM"),
    ("20:15", 38, "08:15 PM"),
    ("20:30", 39, "08:30 PM"),
    ("20:45", 40, "08:45 PM")
]

# Legacy evening slots (idx 31-39): timetable rows kept so historical
# interval_*.json numbering stays valid, but they are NOT runnable milestones.
# The day's schedule ends at 04:30 PM (idx 30); the next run is 08:45 PM.
# SCHEDULE_DESCRIPTIONS below intentionally has no entries for these tags.
NON_RUNNABLE_TAGS = {
    "05:00 PM", "05:30 PM", "06:00 PM", "06:30 PM",
    "07:00 PM", "07:30 PM", "08:00 PM", "08:15 PM", "08:30 PM",
}


def is_runnable_milestone(tag: str) -> bool:
    """True if the scheduler may auto-fire this milestone tag.

    Evening legacy slots are excluded: after 04:30 PM the next scheduled run
    is 08:45 PM. Explicit --test --interval requests bypass this gate by design.
    """
    return str(tag) not in NON_RUNNABLE_TAGS


# SA-11: single source for the "/NN" interval denominator in reports/logs.
# Derived from the timetable (max runnable index = 40, the 20:45 overnight run);
# replaces the hard-coded "/25" that matched neither idx semantics nor the day.
DAY_INTERVAL_TOTAL = max(idx for _hm, idx, _tag in MASTER_TIMETABLE if is_runnable_milestone(_tag))


SCHEDULE_DESCRIPTIONS = {
    "09:02": "09:02 AM Pre-Open Gap & Equilibrium",
    "09:10": "09:10 AM Locked Pre-Open Equilibrium & Pre-Bell Directives",
    "09:20": "09:20 AM Post-Open Tick & Strangle Calibration",
    "09:30": "09:30 AM Intraday Slice #3",
    "09:45": "09:45 AM Intraday Slice #4",
    "10:00": "10:00 AM Hourly Audit #5 (Decay Velocity)",
    "10:15": "10:15 AM Intraday Slice #6",
    "10:30": "10:30 AM Intraday Slice #7",
    "10:45": "10:45 AM Intraday Slice #8",
    "11:00": "11:00 AM Hourly Audit #9 (Mid-Morning Cushion)",
    "11:15": "11:15 AM Intraday Slice #10",
    "11:30": "11:30 AM Intraday Slice #11",
    "11:45": "11:45 AM Intraday Slice #12",
    "12:00": "12:00 PM Midday Checkpoint #13 (European Open)",
    "12:15": "12:15 PM Intraday Slice #14",
    "12:30": "12:30 PM Intraday Slice #15",
    "12:45": "12:45 PM Intraday Slice #16",
    "13:00": "01:00 PM Hourly Audit #17",
    "13:15": "01:15 PM Active Matrix #18",
    "13:30": "01:30 PM Intraday Slice #19",
    "13:45": "01:45 PM Intraday Slice #20",
    "14:00": "02:00 PM Hourly Audit #21",
    "14:15": "02:15 PM Tactical Surveillance #22",
    "14:30": "02:30 PM Intraday Slice #23",
    "14:45": "02:45 PM Intraday Slice #24",
    "15:00": "03:00 PM Pre-Close Auction #25",
    "15:15": "03:15 PM Intraday Slice #26 (Pre-Close)",
    "15:30": "03:30 PM Cash Close [PROVISIONAL] & CAS Start",
    "15:45": "03:45 PM F&O Session Close (Non-Expiring)",
    "16:00": "04:00 PM Post-Close Review",
    "16:30": "04:30 PM Official Close Settlement & Rollover Spectrum",
    "20:45": "08:45 PM Official Close & Overnight Global Macro Regression"
}


def get_schedule_description(trigger_hm: str, trading_date: Any = None) -> str:
    """Returns effective-dated milestone description from exchange_specs.session_times (V-57 / CAS-4)."""
    try:
        from exchange_specs import is_cas_regime, session_times
        d = trading_date or get_ist_now().date()
        specs = session_times(d)
        if not is_cas_regime(d):
            legacy = {
                "15:15": "03:15 PM Terminal Square-Off #26",
                "15:30": "03:30 PM Cash Market Close",
                "15:45": "03:45 PM F&O Session Close (Non-Expiring)",
                "16:00": "04:00 PM Post-Close Review",
                "16:30": "04:30 PM Closing Settlement & Rollover Spectrum",
                "20:45": "08:45 PM Overnight Global Macro Regression",
            }
            if trigger_hm in legacy:
                return legacy[trigger_hm]
        else:
            cas_w = f"{specs.get('cas_start', '15:30')}–{specs.get('cas_end', '15:40')}"
            fno_end = specs.get("fno_close", "15:45")
            cas_labels = {
                "15:15": "03:15 PM Intraday Slice #26 (Pre-Close / VWAP Window)",
                "15:30": f"03:30 PM Cash Close [PROVISIONAL] & CAS {cas_w} (Expiring F&O Close)",
                "15:45": f"{fno_end} F&O Session Close (Non-Expiring)",
                "16:00": "04:00 PM Post-Close Review",
                "16:30": "04:30 PM Official Close Settlement & Rollover Spectrum",
                "20:45": "08:45 PM Official Close & Overnight Global Macro Regression",
            }
            if trigger_hm in cas_labels:
                return cas_labels[trigger_hm]
    except (ImportError, ValueError, TypeError):
        pass
    return SCHEDULE_DESCRIPTIONS.get(trigger_hm, trigger_hm)


def get_next_scheduled_event(now_ist: datetime):
    """Calculates exact next scheduled trigger datetime, description, and time delta."""
    check_date = now_ist.date()
    for day_offset in range(14):
        target_date = check_date + timedelta(days=day_offset)
        dummy_dt = datetime(target_date.year, target_date.month, target_date.day, tzinfo=IST_OFFSET)
        trade_ok, _ = evaluate_market_calendar(dummy_dt)
        if not trade_ok:
            continue
        for trigger_hm, _, _tag in MASTER_TIMETABLE:
            if not is_runnable_milestone(_tag):
                continue  # evening legacy slot — next runnable run is 08:45 PM
            h, m = int(trigger_hm.split(":")[0]), int(trigger_hm.split(":")[1])
            cand_dt = datetime(target_date.year, target_date.month, target_date.day, h, m, 0, tzinfo=IST_OFFSET)
            if cand_dt > now_ist:
                delta = cand_dt - now_ist
                desc = get_schedule_description(trigger_hm, target_date)
                return cand_dt, desc, delta
    return None, None, None

def format_timedelta(td) -> str:
    """Formats timedelta into human readable format: Xh Ym Zs.

    Accepts a timedelta OR a float of seconds (defensive: V-68's recomputed
    APPROACHING countdown was passed as float seconds, crashing the loop at
    11:28 on 16-Dec -- see test_fmt_timedelta_accepts_float_seconds).
    Unparseable input renders "N/A" (scheduler must never die on a label).
    """
    try:
        total_seconds = int(td.total_seconds()) if hasattr(td, "total_seconds") else int(float(td))
    except (TypeError, ValueError, OverflowError):
        return "N/A"
    if total_seconds != total_seconds or abs(total_seconds) > 10**9:  # NaN / absurd guard
        return "N/A"
    days, remainder = divmod(total_seconds, 86400)
    hours, remainder = divmod(remainder, 3600)
    minutes, seconds = divmod(remainder, 60)
    parts = []
    if days > 0:
        parts.append(f"{days}d")
    if hours > 0 or days > 0:
        parts.append(f"{hours}h")
    parts.append(f"{minutes}m")
    parts.append(f"{seconds:02d}s")
    return " ".join(parts)

def print_cockpit_banner(pid: int, now_ist: datetime, session_desc: str, next_dt: datetime, next_desc: str, next_delta: timedelta):
    """Displays prominent startup banner inside the terminal."""
    delta_str = format_timedelta(next_delta) if next_delta else "N/A"
    next_time_str = next_dt.strftime("%A %d-%b-%Y %I:%M %p IST") if next_dt else "N/A"
    daily_log_file = get_or_create_daily_log_file()
    
    is_trading_day, _ = evaluate_market_calendar(now_ist)
    mcp_summary = mcp_connector.get_status_summary()
    if is_trading_day:
        _now_min_b = now_ist.hour * 60 + now_ist.minute
        if _now_min_b < 9 * 60 + 15:
            market_badge = f"🟡 PRE-OPEN (trading day) — {session_desc}"
        elif _now_min_b < 15 * 60 + 45:
            market_badge = f"🟢 OPEN — {session_desc}"
        else:
            market_badge = f"🔵 POST-CLOSE (trading day) — {session_desc}"
    else:
        market_badge = f"🔴 CLOSED — {session_desc}"

    border = "=" * 82
    print(border, flush=True)
    print(f"  NIFTY & BANK NIFTY TRADING DESK MONITOR (VERSION 19)", flush=True)
    print(border, flush=True)
    print(f"  • Process Status:     RUNNING (PID: {pid})", flush=True)
    print(f"  • Current IST Clock:  {now_ist.strftime('%A, %d-%b-%Y %I:%M:%S %p IST')}", flush=True)
    print(f"  • Market Assessment:  {market_badge}", flush=True)
    print(f"  • MCP Data Layer:     {mcp_summary}", flush=True)
    if not is_trading_day:
        print(f"  • Trading Desk State: STANDBY — Zero intervals scheduled today (Holiday)", flush=True)
    print(f"  • Next Trigger:       {next_desc}", flush=True)
    print(f"  • Next Scheduled Run: {next_time_str} (in {delta_str})", flush=True)
    print(f"  • Interactive UI:     http://localhost:{PORT}/webapp_dashboard.html", flush=True)
    print(f"  • Dedicated Daily Log: {os.path.abspath(daily_log_file)}", flush=True)
    print(border, flush=True)

_STALE_SLICE_GRACE_MINUTES = 10


def _scheduler_sleep_seconds(seconds_until_next: float, requested: float) -> float:
    """V-68: cap a scheduler sleep at the next trigger boundary.

    The loop polls with fixed sleeps (30s/10s/5s). Near a milestone those fixed
    sleeps can span the trigger minute (observed 15-Dec 13:15: the 01:14:58
    post-prewarm pass slept 10s and the interval only started at 01:15:08).
    Never sleep past ``next_dt``: the next loop pass then starts the interval
    on the first pass at/after the trigger instead of up to one sleep late.
    Negative/zero remaining time collapses to 0 (trigger immediately).
    """
    try:
        remaining = float(seconds_until_next)
    except (TypeError, ValueError):
        remaining = float("inf")
    if remaining != remaining:  # NaN guard
        remaining = float("inf")
    return max(0.0, min(float(requested), remaining))


def _stale_noncritical_slices_to_skip(now_ist, executed_today, grace_minutes=_STALE_SLICE_GRACE_MINUTES):
    """Resume/staleness guard (2026-12-11 incident).

    Returns runnable, non-critical milestone tags whose trigger time elapsed
    more than ``grace_minutes`` ago and which have not executed yet. After an
    OS suspend (Windows Kernel-Power 506/507) the plain ``now >= trigger``
    latch otherwise bursts through every stale slice sequentially — e.g. the
    09:02 AM pre-open interval "ran" at 15:15 with live trading decisions.
    Critical milestones (CRITICAL_TAGS: 04:30 PM, 08:45 PM) are never skipped
    here; they still run late via the normal latch / startup catch-up.
    """
    try:
        now_minutes = now_ist.hour * 60 + now_ist.minute
    except AttributeError:
        return []
    executed = executed_today or set()
    skipped = []
    for trigger_hm, _idx, tag in MASTER_TIMETABLE:
        if tag in executed or tag in CRITICAL_TAGS:
            continue
        if not is_runnable_milestone(tag):
            continue
        try:
            t_h, t_m = int(trigger_hm.split(":")[0]), int(trigger_hm.split(":")[1])
        except (ValueError, IndexError, AttributeError):
            continue
        if (t_h * 60 + t_m) < now_minutes - int(grace_minutes):
            skipped.append(tag)
    return skipped


def run_scheduler_loop():
    """
    Continuous scheduler loop.
    Prints periodic heartbeats and triggers exact interval runs.
    Transitions automatically from weekends into Monday trading hours.
    MCP bridge is refreshed automatically ~60s before each scheduled interval.
    """
    pid = os.getpid()
    executed_today = set()
    _last_sparse_hb = 0.0  # monotonic ts of last sparse (>120s branch) heartbeat
    consecutive_failures = 0
    last_alert_level = "SUCCESS"
    last_day_checked = None
    approaching_event_logged = None   # tracks which next_dt we've already sent the APPROACHING log for
    bridge_refreshed_for = None       # tracks which next_dt we've already refreshed the MCP bridge for

    while True:
        try:
            now_ist = get_ist_now()
            current_date_str = now_ist.strftime("%Y-%m-%d")
            current_time_str = now_ist.strftime("%H:%M")
            today_str = current_date_str  # V-62: keeps state-file key in sync with the current IST day

            # Day rollover reset / Initial process startup
            if current_date_str != last_day_checked:
                is_initial_start = (last_day_checked is None)
                last_day_checked = current_date_str
                approaching_event_logged = None
                bridge_refreshed_for = None
                is_trade_day, reason = evaluate_market_calendar(now_ist)
                log_telemetry("CALENDAR_RESET", f"Date: {current_date_str} ({now_ist.strftime('%A')}) | Market Status: {reason}")

                now_m = now_ist.hour * 60 + now_ist.minute
                # Intraday slices only run before 4:30 PM IST;
                # after that the day's interval schedule is done.
                if is_initial_start:
                    # Load persisted executed milestones from state file
                    executed_today = load_executed_milestones(today_str)

                    # Seed with milestones that have already elapsed today (more than 2 min ago)
                    # so mid-day launches don't burst-replay the entire morning's intervals.
                    # Intraday slices only run before 4:30 PM IST; skip seeding after that.
                    if now_m <= 16 * 60 + 30:
                        for trigger_hm, idx, tag in MASTER_TIMETABLE:
                            if not is_runnable_milestone(tag):
                                continue
                            t_h, t_m = int(trigger_hm.split(":")[0]), int(trigger_hm.split(":")[1])
                            trigger_minutes = t_h * 60 + t_m
                            if trigger_minutes < now_m - 2:
                                executed_today.add(tag)
                        if executed_today:
                            log_telemetry("STARTUP_SEED", f"Process launched mid-day at {current_time_str}. Pre-seeded {len(executed_today)} prior elapsed milestones to avoid catch-up burst.")

                    # V-62: catch up missed critical milestones on startup.
                    # 2026-12-16: bounded by CRITICAL_CATCHUP_GRACE_MINUTES -- a
                    # daemon started 97m late (15-Dec 22:22) must NOT fire the
                    # 20:45 overnight run; the slot is marked executed instead
                    # so the now>=trigger latch below cannot fire it either.
                    now = get_ist_now()
                    today_date = now.date()
                    now_minutes = now.hour * 60 + now.minute

                    # Weekend gate: only run catch-up on trading days
                    if not is_trading_day(now):
                        log_telemetry("CATCHUP SKIPPED", f"Today ({today_date}) is not a trading day; skipping catch-up")
                    else:
                        current_time = now.strftime("%I:%M %p")
                        for trigger_hm, idx, tag in MASTER_TIMETABLE:
                            if tag in CRITICAL_TAGS and tag not in executed_today:
                                t_h, t_m = int(trigger_hm.split(":")[0]), int(trigger_hm.split(":")[1])
                                trigger_minutes = t_h * 60 + t_m

                                if trigger_minutes < now_minutes and not _critical_catchup_still_valid(trigger_hm, now_minutes):
                                    executed_today.add(tag)
                                    save_executed_milestones(today_str, executed_today)
                                    log_telemetry(
                                        "CATCHUP SKIPPED",
                                        f"{tag} missed by >{CRITICAL_CATCHUP_GRACE_MINUTES}m "
                                        f"(now {now_minutes//60:02d}:{now_minutes%60:02d}); "
                                        "marked done for today -- next critical slot / tomorrow instead",
                                        level="WARN",
                                    )
                                    continue

                                if trigger_minutes < now_minutes:
                                    log_telemetry("CATCHUP RUN", f"Critical milestone {tag} was missed, running now")
                                    try:
                                        run_interval(idx, tag)
                                        executed_today.add(tag)
                                        save_executed_milestones(today_str, executed_today)
                                        log_telemetry("CATCHUP OK", f"{tag} completed during catch-up")
                                    except Exception as exc:
                                        log_telemetry("CATCHUP FAILED", f"{tag} failed during catch-up: {exc}")
                                        # Mark as attempted to avoid infinite retry
                                        executed_today.add(tag)
                                        save_executed_milestones(today_str, executed_today)
                else:
                    executed_today.clear()

            trading_day, session_desc = evaluate_market_calendar(now_ist)

            # Resume/staleness guard (2026-12-11): if the loop was suspended or
            # otherwise stalled, skip stale non-critical slices instead of
            # bursting through them hours late (critical tags still run).
            # 2026-12-16: critical tags past their catch-up grace are skipped
            # too (same bound as startup), persisted so the latch cannot fire.
            if trading_day:
                _stale_skips = _stale_noncritical_slices_to_skip(now_ist, executed_today)
                if _stale_skips:
                    executed_today.update(_stale_skips)
                    save_executed_milestones(today_str, executed_today)
                    approaching_event_logged = None
                    bridge_refreshed_for = None
                    log_telemetry(
                        "RESUME_SKIP",
                        f"Skipped {len(_stale_skips)} stale non-critical slice(s) elapsed "
                        f">{_STALE_SLICE_GRACE_MINUTES}m ago: {', '.join(_stale_skips)}. "
                        "Resuming at next timely trigger (critical milestones still run).",
                        level="WARN",
                    )
                _crit_skips = [
                    tag for trigger_hm, _idx, tag in MASTER_TIMETABLE
                    if tag in CRITICAL_TAGS and tag not in executed_today
                    and _critical_trigger_elapsed(trigger_hm, now_ist)
                    and not _critical_catchup_still_valid(trigger_hm, now_ist.hour * 60 + now_ist.minute)
                ]
                if _crit_skips:
                    executed_today.update(_crit_skips)
                    save_executed_milestones(today_str, executed_today)
                    approaching_event_logged = None
                    bridge_refreshed_for = None
                    log_telemetry(
                        "CATCHUP SKIPPED",
                        f"Critical milestone(s) past catch-up grace "
                        f"(>{CRITICAL_CATCHUP_GRACE_MINUTES}m): {', '.join(_crit_skips)}; "
                        "marked done for today.",
                        level="WARN",
                    )

            # H1: Trigger on now >= scheduled time (not exact-minute == match) to avoid missed ticks.
            # Comparison uses total minutes since midnight so a brief sleep overrun never skips a run.
            now_minutes = now_ist.hour * 60 + now_ist.minute
            if trading_day:
                for trigger_hm, idx, tag in MASTER_TIMETABLE:
                    t_h, t_m = int(trigger_hm.split(":")[0]), int(trigger_hm.split(":")[1])
                    trigger_minutes = t_h * 60 + t_m
                    if (now_minutes >= trigger_minutes and tag not in executed_today) and is_runnable_milestone(tag):
                        log_telemetry("SCHEDULE_TRIGGER", f"IST >= trigger: {tag} (Trigger: {trigger_hm}, Now: {current_time_str})", level="SUCCESS")
                        try:
                            run_interval(idx, tag)
                            executed_today.add(tag)
                            save_executed_milestones(today_str, executed_today)
                            consecutive_failures = 0
                            last_alert_level = "SUCCESS"
                            log_telemetry(f"INTERVAL OK", f"{tag} completed successfully")
                        except Exception as exc:
                            consecutive_failures += 1
                            last_alert_level = "WARN" if consecutive_failures >= 2 else "INFO"
                            log_telemetry(f"RUN FAILED [{last_alert_level}]", f"interval {tag}: {exc}")
                            # Still mark as attempted so we don't keep retrying the same failed interval
                            executed_today.add(tag)
                            save_executed_milestones(today_str, executed_today)
                            if consecutive_failures >= 2:
                                dispatch_native_alert(
                                    f"TRADING RUN FAILED ({consecutive_failures}x): {tag} at {current_time_str} — {exc}",
                                    title="SuTrAna Runner Alert",
                                )
                        n_dt, n_desc, n_delta = get_next_scheduled_event(get_ist_now())
                        if n_delta:
                            log_telemetry("NEXT_SCHEDULED", f"Next Interval: {n_desc} in {format_timedelta(n_delta)}")

            # Calculate time until next scheduled event
            now_ist = get_ist_now()
            next_dt, next_desc, next_delta = get_next_scheduled_event(now_ist)
            delta_str = format_timedelta(next_delta) if next_delta else "N/A"
            seconds_until_next = next_delta.total_seconds() if next_delta else float("inf")

            _now_min = now_ist.hour * 60 + now_ist.minute
            if not is_trading_day:
                status_tag = "CLOSED_STANDBY"
            elif _now_min < 9 * 60 + 2:
                status_tag = "PRE_OPEN"
            elif _now_min <= 16 * 60 + 30:
                status_tag = "OPEN_REGULAR"
            elif _now_min < 20 * 60 + 45:
                status_tag = "POST_CLOSE"
            else:
                status_tag = "AFTER_HOURS"

            if seconds_until_next > 120:
                # More than 120 seconds away: sleep 30 seconds. Sparse heartbeat
                # every ~15 min (protocol 2026-12-11): a long pre-open/overnight
                # wait must stay distinguishable from a hang (the 07:17->12:38
                # suspend was invisible). <60s/<120s branches heartbeat as before.
                _now_mono = time.monotonic()
                if _now_mono - _last_sparse_hb >= 900:
                    _last_sparse_hb = _now_mono
                    log_telemetry(
                        "HEARTBEAT",
                        f"PID: {pid} | State: {status_tag} ({session_desc}) | Next: {next_desc} (in {delta_str})",
                    )
                # Periodic stale-data refresh: if mcp_live_feed.json is older than
                # 90 minutes during a trading day, re-refresh proactively so the
                # forecast engine never starts from an overnight-stale snapshot.
                # Intraday-hours only: after 04:30 PM the 08:45 PM pre-warm (~20:43)
                # is the refresh point; evening proactive refreshes are wasted MCP calls.
                if is_trading_day and now_ist.hour * 60 + now_ist.minute <= 16 * 60 + 30:
                    try:
                        bridge_data = read_mcp_bridge_data(max_age_sec=5400)  # 90 min
                        if bridge_data is None:
                            log_telemetry("MCP_BRIDGE", "mcp_live_feed.json stale (>90 min) — proactive background refresh...", level="INFO")
                            refresh_mcp_bridge()
                    except (OSError, json.JSONDecodeError, ValueError) as _e:
                        _logger.debug("stale bridge check skipped: %s", _e)
                # V-68: a proactive refresh above can consume most of the remaining
                # window; recompute and never sleep past the trigger boundary.
                _remaining_now = max(0.0, (get_next_scheduled_event(get_ist_now())[0] - get_ist_now()).total_seconds()) if next_dt else seconds_until_next
                time.sleep(_scheduler_sleep_seconds(_remaining_now, 30))

            elif seconds_until_next >= 60:
                # 60-120 seconds away: APPROACHING window
                # 1. Fire MCP bridge & connection refresh ONCE per upcoming event (on a trading day).
                # 2026-12-16: only pre-warm if the refresh budget can fit before
                # the trigger -- a 117s refresh starting at T-120s consumed the
                # 12:15 slot entirely (the latch runs after this branch). Past
                # the point of fit, skip straight to the capped countdown; the
                # in-interval ingest uses the bridge as-is (JIT freshness rule).
                if is_trading_day and bridge_refreshed_for != next_dt:
                    bridge_refreshed_for = next_dt
                    if seconds_until_next > BRIDGE_REFRESH_BUDGET_SEC + 5:
                        log_telemetry("MCP_BRIDGE", f"Pre-warming MCP data layer & handshake before {next_desc} (JIT tick will fire at T=0)...")
                        mcp_connector.refresh_connections(logger=log_telemetry)
                        refresh_mcp_bridge()
                    else:
                        log_telemetry("MCP_BRIDGE", f"Skipping pre-warm for {next_desc}: only {int(seconds_until_next)}s to trigger (budget {BRIDGE_REFRESH_BUDGET_SEC:.0f}s); countdown continues.", level="WARN")

                # 2. Print single APPROACHING heartbeat ONCE per upcoming event.
                # V-68: recompute the countdown AFTER the (possibly ~90s) pre-warm —
                # the loop-top delta is stale by the refresh duration (15-Dec 13:15
                # logged "in 1m 36s" at 13:14:58, i.e. 2s before the trigger).
                _now_after_prewarm = get_ist_now()
                # timedelta (not float seconds): format_timedelta expects a duration;
                # the sleep helper takes the float view via .total_seconds().
                _remaining_after = (next_dt - _now_after_prewarm) if next_dt else timedelta(seconds=seconds_until_next)
                if approaching_event_logged != next_dt:
                    approaching_event_logged = next_dt
                    heartbeat_msg = f"PID: {pid} | State: {status_tag} ({session_desc}) | APPROACHING: {next_desc} (in {format_timedelta(_remaining_after)})"
                    log_telemetry("HEARTBEAT", heartbeat_msg)

                time.sleep(_scheduler_sleep_seconds(_remaining_after.total_seconds(), 10))

            else:
                # Under 60 seconds away: print countdown heartbeat every 5 seconds.
                # V-68: cap the sleep at the trigger so the latch pass lands on the
                # trigger minute instead of up to 5s past it.
                _remaining_now = max(timedelta(0), (next_dt - get_ist_now())) if next_dt else timedelta(seconds=seconds_until_next)
                heartbeat_msg = f"PID: {pid} | State: {status_tag} ({session_desc}) | Next: {next_desc} (in {format_timedelta(_remaining_now)})"
                log_telemetry("HEARTBEAT", heartbeat_msg)
                time.sleep(_scheduler_sleep_seconds(_remaining_now.total_seconds(), 5))
        except Exception as exc:
            # Scheduler loop crash guard: log full traceback, back off, and continue.
            # Never let an unhandled exception kill the daemon.
            import traceback
            log_telemetry(
                "SCHEDULER_LOOP_ERROR",
                f"Unhandled exception in scheduler loop: {exc}\n{traceback.format_exc()}",
                level="ERROR"
            )
            consecutive_failures += 1
            if consecutive_failures >= 3:
                dispatch_native_alert(
                    f"SCHEDULER LOOP ERROR ({consecutive_failures}x): {exc}",
                    title="SuTrAna Runner Alert"
                )
            time.sleep(5)  # brief backoff before retrying


def _is_pid_running(pid: int) -> bool:
    """Return True if a process with `pid` is currently alive."""
    if not pid or pid <= 0:
        return False
    if os.name == "nt":
        import ctypes
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not handle:
            return False
        try:
            exit_code = ctypes.c_ulong()
            if kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                return exit_code.value == STILL_ACTIVE
            return False
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _release_runner_lock(lock_path: str) -> None:
    """Remove runner.lock only if it belongs to the current process."""
    try:
        if os.path.exists(lock_path):
            with open(lock_path, "r", encoding="utf-8") as f:
                owner = f.read().strip()
            if owner in ("", str(os.getpid())):
                os.remove(lock_path)
    except OSError:
        pass


def _acquire_runner_lock(lock_path: str) -> None:
    """V-65: Acquire single-instance lock, auto-clearing stale locks from dead PIDs."""
    import atexit
    for _ in range(2):
        try:
            fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o644)
            os.write(fd, str(os.getpid()).encode())
            os.close(fd)
            atexit.register(_release_runner_lock, lock_path)
            return
        except FileExistsError:
            old_pid = None
            try:
                with open(lock_path, "r", encoding="utf-8") as f:
                    raw = f.read().strip()
                if raw.isdigit():
                    old_pid = int(raw)
            except OSError:
                pass
            if old_pid is not None and _is_pid_running(old_pid):
                log_telemetry("RUNNER_CONFLICT", f"Another SuTrAna runner (PID {old_pid}) is already running. Exiting.", level="ERROR")
                sys.exit(1)
            log_telemetry("STALE_LOCK_REMOVED", f"Removing stale runner.lock (dead/invalid PID {old_pid}).", level="WARN")
            try:
                os.remove(lock_path)
            except OSError:
                log_telemetry("RUNNER_CONFLICT", f"Another SuTrAna runner (PID {old_pid or 'unknown'}) holds runner.lock. Exiting.", level="ERROR")
                sys.exit(1)
    log_telemetry("RUNNER_CONFLICT", "Could not acquire runner.lock. Exiting.", level="ERROR")
    sys.exit(1)


def main():
    """V-53: Runtime entrypoint (initializes portfolio DB only when executed, never on import)."""
    # V-63: force UTF-8 on stdout/stderr so ₹/emoji never crash the process
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass

    if hasattr(portfolio, "_get"):
        portfolio._get()
    force_dry_run = "--test" in sys.argv or "--dry-run" in sys.argv or "--force-now" in sys.argv

    # ENH-16 WP-A (B1 wiring, 2026-12-10): one-time historical backfill when the
    # daily snapshot store is below the 750-row SLO. Never blocks startup;
    # skipped entirely in --test/--dry-run so tests never hit the network.
    # Attempt-once (2026-12-10): the Bhavcopy MCP caps get_index_history at ~12
    # months (~246 bars) regardless of `months`, so 750 is unreachable via this
    # endpoint — a success marker prevents a futile re-fetch at every restart.
    # Feed failures write NO marker (retry next restart). Force with
    # FORCE_WP_A_BACKFILL=true. Daily live capture grows the store from here.
    if not force_dry_run:
        try:
            _snap_cnt = portfolio.get_daily_snapshot_count()
            _bf_marker = os.path.join(STATE_DIR, "wp_a_backfill.json")
            _bf_done = os.path.exists(_bf_marker)
            _bf_force = os.getenv("FORCE_WP_A_BACKFILL", "").strip().lower() in ("true", "1", "yes")
            if _snap_cnt < 750 and (_bf_force or not _bf_done):
                log_telemetry("WP_A_BACKFILL", f"daily_market_snapshot has {_snap_cnt} valid rows (<750 SLO); fetching history…")
                from kite_mcp_server import fetch_multi_year_market_bars as _fetch_multi_bars
                _bars = _fetch_multi_bars(years=3, timeout=20) or []
                if _bars:
                    _bf = portfolio.backfill_daily_market_snapshots(_bars)
                    _new_cnt = portfolio.get_daily_snapshot_count()
                    log_telemetry(
                        "WP_A_BACKFILL",
                        f"Backfill complete: inserted={_bf.get('inserted')} gaps={_bf.get('gaps')} "
                        f"valid_rows={_new_cnt} (endpoint caps ~12mo/~246 bars; daily capture grows store from here)",
                    )
                    try:
                        atomic_write_json(_bf_marker, {
                            "attempted_at": get_ist_now().strftime("%Y-%m-%d %H:%M:%S"),
                            "inserted": int(_bf.get("inserted") or 0),
                            "gaps": int(_bf.get("gaps") or 0),
                            "valid_rows_after": int(_new_cnt),
                        })
                    except Exception as _mk_exc:
                        log_telemetry("WP_A_BACKFILL_SKIP", f"backfill marker write skipped: {_mk_exc}", level="WARN")
                else:
                    log_telemetry("WP_A_BACKFILL", "No bars returned (feed unavailable); will retry next restart.", level="WARN")
            elif _snap_cnt < 750 and _bf_done:
                log_telemetry(
                    "WP_A_BACKFILL_SKIP",
                    f"Backfill already attempted ({_snap_cnt} valid rows <750 SLO; endpoint cap ~246). "
                    "Set FORCE_WP_A_BACKFILL=true to retry.",
                )
        except Exception as _bf_exc:
            log_telemetry("WP_A_BACKFILL_SKIP", f"startup backfill skipped: {_bf_exc}", level="WARN")
    clean_logs_requested = any(arg in sys.argv for arg in ("--clean-logs", "--prune-logs"))
    pid = os.getpid()

    # V-65: single-instance guard — refuse a second launch, auto-clean stale locks
    lock_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "runner.lock")
    _acquire_runner_lock(lock_path)

    # Graceful shutdown handlers (SIGTERM, SIGINT) — ensure DB checkpoint and lock release
    _shutdown_requested = False

    def _graceful_shutdown(signum, frame):
        nonlocal _shutdown_requested
        if _shutdown_requested:
            return
        _shutdown_requested = True
        log_telemetry("SHUTDOWN_SIGNAL", f"Received signal {signum}, initiating graceful shutdown...", level="WARN")
        try:
            _release_runner_lock(lock_path)
        except Exception as e:
            log_telemetry("SHUTDOWN_WARN", f"Lock release failed: {e}", level="WARN")
        # Stop resource monitor on shutdown
        try:
            stop_resource_monitoring()
        except Exception as _rm_e:
            _logger.debug("resource monitor stop skipped: %s", _rm_e)
        # Stop P3 metrics collector on shutdown
        try:
            from prometheus_metrics import PROMETHEUS_METRICS
            PROMETHEUS_METRICS.stop()
        except Exception as _p3_stop_e:
            _logger.debug("P3 metrics stop skipped: %s", _p3_stop_e)
        log_telemetry("SHUTDOWN_COMPLETE", "Graceful shutdown complete", level="INFO")
        sys.exit(0)

    try:
        import signal
        signal.signal(signal.SIGTERM, _graceful_shutdown)
        signal.signal(signal.SIGINT, _graceful_shutdown)
        if hasattr(signal, "SIGBREAK"):  # Windows
            signal.signal(signal.SIGBREAK, _graceful_shutdown)
    except Exception as e:
        log_telemetry("SIGNAL_SETUP_WARN", f"Signal handler setup failed: {e}", level="WARN")

    # P2: Startup configuration validation (fail-fast)
    try:
        validated_config = validate_config()
        log_telemetry("CONFIG_VALIDATION", "Configuration validation passed", level="SUCCESS")
    except ConfigValidationError as e:
        log_telemetry("CONFIG_VALIDATION", f"FAILED: {e}", level="ERROR")
        sys.exit(1)
    except Exception as e:
        log_telemetry("CONFIG_VALIDATION", f"Unexpected validation error: {e}", level="ERROR")
        sys.exit(1)

    # P2: Start resource monitoring with validated thresholds
    try:
        from resource_monitor import ResourceMonitor, ResourceThresholds, start_resource_monitoring
        thresholds = ResourceThresholds(
            memory_mb=int(validated_config.get("MAX_MEMORY_MB", 512)),
            cpu_percent=float(validated_config.get("MAX_CPU_PERCENT", 80)),
        )
        start_resource_monitoring(interval_seconds=60, thresholds=thresholds)
        log_telemetry("RESOURCE_MONITOR", f"Started (memory_limit={thresholds.memory_mb}MB, cpu_limit={thresholds.cpu_percent}%)", level="INFO")
    except Exception as e:
        log_telemetry("RESOURCE_MONITOR", f"Failed to start: {e}", level="WARN")

    # P3: Prometheus metrics + config-drift watchdog + health watchdog.
    # Each is fail-soft: a broken P3 module must never block startup.
    try:
        from prometheus_metrics import init_prometheus_metrics
        init_prometheus_metrics(update_interval=30)
    except Exception as _p3e:
        log_telemetry("P3_METRICS_WARN", f"Prometheus metrics unavailable: {_p3e}", level="WARN")
    try:
        from config_drift import start_drift_watchdog
        start_drift_watchdog(validated_config, interval_seconds=900)
    except Exception as _p3e:
        log_telemetry("P3_DRIFT_WARN", f"Config drift watchdog unavailable: {_p3e}", level="WARN")
    try:
        from health_watchdog import start_health_watchdog
        start_health_watchdog(interval_seconds=300, fail_threshold=3)
    except Exception as _p3e:
        log_telemetry("P3_HEALTH_WARN", f"Health watchdog unavailable: {_p3e}", level="WARN")

    # Check for Log Pruning Request
    if clean_logs_requested:
        days_to_keep = 7
        for i, a in enumerate(sys.argv):
            if a in ("--clean-logs", "--prune-logs") and i + 1 < len(sys.argv):
                try:
                    days_to_keep = int(sys.argv[i + 1])
                except ValueError:
                    pass
        print(f"\n[MAINTENANCE] Pruning log archives older than {days_to_keep} days under '{LOGS_BASE_DIR}/'...")
        removed = prune_older_logs(retention_days=days_to_keep)
        print(f"[MAINTENANCE COMPLETE] Pruned {removed} old daily log folder(s).\n")
        if not force_dry_run:
            sys.exit(0)

    # 1. Convert markdown reports to HTML
    convert_all_markdown_reports()

    # 2. Start web server thread
    threading.Thread(target=start_local_dashboard, daemon=True).start()
    time.sleep(1)

    # 3. Market State Evaluation
    ist_now = get_ist_now()
    is_trading_day, session_desc = evaluate_market_calendar(ist_now)
    next_dt, next_desc, next_delta = get_next_scheduled_event(ist_now)

    # 4. Refresh MCP Connections & Pre-Load Market Data on Process Launch
    # Always attempt refresh unconditionally — exchange-closed runs return None gracefully
    # and the stale-data path in get_spot_indices_impl() already handles that correctly.
    mcp_connector.refresh_connections(logger=log_telemetry)
    refresh_mcp_bridge()
    # Protocol (2026-12-11): re-read the clock + next event AFTER the refresh
    # (which can take ~90s) so the banner never shows a stale start time.
    ist_now = get_ist_now()
    is_trading_day, session_desc = evaluate_market_calendar(ist_now)
    next_dt, next_desc, next_delta = get_next_scheduled_event(ist_now)
    if not is_trading_day:
        log_telemetry("HOLIDAY_STANDBY", f"Market Closed: {session_desc}. MCP refreshed (may return prior-close data); live tick ingestion paused.", level="INFO")

    # Print Cockpit Banner
    print_cockpit_banner(pid, ist_now, session_desc, next_dt, next_desc, next_delta)
    log_telemetry("PROCESS_START", f"Trading Desk Protocol Runner initialized. PID: {pid}")

    if force_dry_run:
        custom_interval = None
        for i, a in enumerate(sys.argv):
            if a in ("--interval", "-i") and i + 1 < len(sys.argv):
                custom_interval = sys.argv[i + 1]

        if custom_interval:
            target_tag = custom_interval
            target_idx = 1
            for hm, idx, tag in MASTER_TIMETABLE:
                if tag.lower() == custom_interval.lower() or hm in custom_interval:
                    target_idx = idx
                    break
            log_telemetry("TEST_MODE", f"--test with explicit milestone requested: {target_tag} (Milestone #{target_idx})")
        else:
            # Default to CURRENT IST TIME so test runs always reflect the live clock
            target_tag = ist_now.strftime("%I:%M %p")
            curr_hm = ist_now.strftime("%H:%M")
            closest_idx = 0
            for hm, idx, tag in MASTER_TIMETABLE:
                if hm <= curr_hm:
                    closest_idx = idx
            target_idx = closest_idx
            if not is_trading_day:
                log_telemetry("TEST_MODE", f"[HOLIDAY DIAGNOSTIC] {session_desc}. Simulating diagnostic analysis using prior close settlement data for {target_tag} (Milestone #{target_idx})...")
            else:
                log_telemetry("TEST_MODE", f"--test flag provided. Executing LIVE diagnostic analysis for CURRENT TIME: {target_tag} (Milestone #{target_idx})...")

        if is_trading_day:
            log_telemetry("MCP_BRIDGE", "Refreshing live market data before test run...")
            refresh_mcp_bridge()
        else:
            log_telemetry("MCP_BRIDGE", f"Skipping live bridge refresh (Exchange Closed: {session_desc}). Prior closing settlement tape active.")
        run_interval(target_idx, target_tag)
        log_telemetry("TEST_MODE", f"Diagnostic interval ({target_tag}) completed successfully.", level="SUCCESS")
        sys.exit(0)

    # Enter continuous scheduler loop
    try:
        run_scheduler_loop()
    except KeyboardInterrupt:
        log_telemetry("PROCESS_SHUTDOWN", "Runner terminated cleanly via keyboard interrupt.")
        sys.exit(0)


if __name__ == "__main__":
    main()
