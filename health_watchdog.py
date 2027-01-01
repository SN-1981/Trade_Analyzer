#!/usr/bin/env python3
"""Health watchdog (P3): periodic readiness probe with safe auto-restart.
Evaluates the same signals as GET /ready (DB + bridge file) plus circuit
states. On sustained un-readiness it logs WARN/ERROR via structured
logging. Actual process restart happens ONLY when
ENABLE_AUTO_RESTART=true (default off — alert-only is the safe default for a read-only desk monitor). Restart = subprocess.Popen + os._exit
guarded by a cooldown so a persistently broken env cannot loop-restart.
Never raises into the caller.

SA-31 enhancements:
- Feed age check: mcp_live_feed.json timestamp staleness
- Interval age check: current_interval.json updated_at staleness  
- External dead-man's switch alert (webhook/email) for sustained un-readiness
"""
import os
import sys
import subprocess
import threading
import time
import json
from datetime import datetime, timezone, timedelta
from typing import Dict, Optional
from structured_logging import _logger as logger
def _env_true(name: str) -> bool:
    return os.getenv(name, "").strip().lower() in ("true", "1", "yes", "on")


def _parse_iso_timestamp(ts: str) -> Optional[datetime]:
    if not ts:
        return None
    try:
        if '+' in ts or ts.endswith('Z'):
            return datetime.fromisoformat(ts.replace('Z', '+00:00'))
        else:
            return datetime.fromisoformat(ts).replace(tzinfo=timezone(timedelta(hours=5, minutes=30)))
    except Exception:
        return None


def _parse_updated_at(ts: str) -> Optional[datetime]:
    if not ts:
        return None
    try:
        return datetime.strptime(ts, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone(timedelta(hours=5, minutes=30)))
    except Exception:
        return None


def _get_feed_age_seconds(bridge_path: Optional[str] = None) -> Optional[float]:
    try:
        bpath = bridge_path or os.path.join(os.path.dirname(os.path.abspath(__file__)), "mcp_live_feed.json")
        if not os.path.exists(bpath):
            return None
        with open(bpath, "r") as f:
            data = json.load(f)
        ts = data.get("timestamp")
        dt = _parse_iso_timestamp(ts)
        if dt is None:
            return None
        now = datetime.now(timezone(timedelta(hours=5, minutes=30)))
        return (now - dt).total_seconds()
    except Exception:
        return None


def _get_interval_age_seconds(interval_path: Optional[str] = None) -> Optional[float]:
    try:
        ipath = interval_path or os.path.join(os.path.dirname(os.path.abspath(__file__)), "current_interval.json")
        if not os.path.exists(ipath):
            return None
        # Use file mtime instead of json.load to avoid parsing 27MB file every 300s
        # updated_at in the file should be close to mtime; mtime is O(1) syscall
        mtime = os.path.getmtime(ipath)
        now_ts = time.time()
        age = now_ts - mtime
        if age < 0 or age > 86400 * 7:  # sanity: not future, not older than a week
            return None
        return age
    except Exception:
        return None


def _dead_mans_switch_alert(message: str, details: Dict) -> None:
    webhook = os.getenv("DEAD_MANS_SWITCH_WEBHOOK", "").strip()
    email_to = os.getenv("DEAD_MANS_SWITCH_EMAIL", "").strip()
    
    payload = {
        "alert": "HEALTH_WATCHDOG_DEAD_MANS_SWITCH",
        "message": message,
        "details": details,
        "timestamp": datetime.now(timezone(timedelta(hours=5, minutes=30))).isoformat(),
    }
    
    if webhook:
        try:
            import urllib.request
            req = urllib.request.Request(
                webhook,
                data=json.dumps(payload).encode(),
                headers={"Content-Type": "application/json"},
                method="POST"
            )
            urllib.request.urlopen(req, timeout=10)
            logger.info("HEALTH_WATCHDOG", f"Dead-man's switch webhook sent: {message}")
        except Exception as exc:
            logger.warning("HEALTH_WATCHDOG", f"Dead-man's switch webhook failed: {exc}")
    
    if email_to:
        try:
            sender = os.getenv("MAIL_SENDER", "").strip()
            password = os.getenv("MAIL_PASSWORD", "").strip().replace(" ", "")
            smtp_host = os.getenv("SMTP_HOST", "smtp.gmail.com").strip()
            smtp_port = int(os.getenv("SMTP_PORT", "465"))
            if sender and password:
                import smtplib
                from email.header import Header
                from email.mime.text import MIMEText
                from email.mime.multipart import MIMEMultipart
                
                msg = MIMEMultipart()
                msg["Subject"] = Header(f"🚨 SuTrAna Dead-Man's Switch: {message}", "utf-8")
                msg["From"] = sender
                msg["To"] = email_to
                body = f"""SuTrAna Health Watchdog Dead-Man's Switch Alert

Message: {message}
Time: {payload['timestamp']}
Details: {json.dumps(details, indent=2)}

This alert indicates the trading system may be hung or feed is stale.
Check the dashboard at http://127.0.0.1:8080/health
"""
                msg.attach(MIMEText(body, "plain"))
                
                with smtplib.SMTP_SSL(smtp_host, smtp_port, timeout=30) as server:
                    server.login(sender, password)
                    server.send_message(msg)
                logger.info("HEALTH_WATCHDOG", f"Dead-man's switch email sent to {email_to}: {message}")
        except Exception as exc:
            logger.warning("HEALTH_WATCHDOG", f"Dead-man's switch email failed: {exc}")


# ENH-21(d): freshness is only meaningful while the scheduler is expected to be producing data.
# (start, end, enforce_feed, enforce_interval) in IST, trading days only. The intraday window starts
# at 09:20 so the 09:02 run has finished; the overnight window covers the 08:45 PM run, where only
# the interval is checked (the feed is not refreshed again after the 04:30 PM run's pre-warm).
# Outside the windows only DB and bridge-file health are required, so the post-close and weekend
# stretches no longer produce "sustained unready" episodes (and, with ENABLE_AUTO_RESTART=true,
# restart attempts every cooldown).
ENFORCE_WINDOWS = (
    ("09:20", "16:45", True, True),
    ("20:50", "21:20", False, True),
)
_IST = timezone(timedelta(hours=5, minutes=30))


def _is_trading_day_ist(day) -> bool:
    """Weekday + holidays_YYYY.json check without importing the runner (which may be __main__)."""
    if day.weekday() >= 5:
        return False
    here = os.path.dirname(os.path.abspath(__file__))
    for name in (f"holidays_{day.year}.json", "holidays_2026.json"):
        path = os.path.join(here, name)
        if os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    holidays = (json.load(f) or {}).get("holidays", {})
                return day.strftime("%Y-%m-%d") not in holidays
            except (OSError, ValueError):
                break
    return True


def _enforcement(now: Optional[datetime] = None) -> Dict[str, bool]:
    """Which freshness checks apply at ``now`` (IST). Never raises."""
    try:
        now = (now or datetime.now(_IST))
        if not _is_trading_day_ist(now.date()):
            return {"session_active": False, "feed": False, "interval": False}
        hm = now.strftime("%H:%M")
        for start, end, feed, interval in ENFORCE_WINDOWS:
            if start <= hm <= end:
                return {"session_active": True, "feed": feed, "interval": interval}
        return {"session_active": False, "feed": False, "interval": False}
    except Exception:  # noqa: BLE001 - on any doubt, enforce (the old behaviour)
        return {"session_active": True, "feed": True, "interval": True}


def evaluate_health(db_path: Optional[str] = None, bridge_path: Optional[str] = None, interval_path: Optional[str] = None,
                    now: Optional[datetime] = None) -> Dict:
    """Return {"ready": bool, "checks": {...}, "circuits": {...}, "feed_age_sec": float, "interval_age_sec": float}."""
    checks: Dict[str, bool] = {}
    feed_age = None
    interval_age = None
    enforce = _enforcement(now)
    
    # DB check
    try:
        import sqlite3
        path = db_path or os.getenv("PORTFOLIO_DB_PATH", os.path.join(os.path.dirname(os.path.abspath(__file__)), "portfolio.db"))
        with sqlite3.connect(path, timeout=5) as conn:
            conn.execute("SELECT 1")
        checks["db"] = True
    except Exception:
        checks["db"] = False
    
    # Bridge file existence and validity
    try:
        bpath = bridge_path or os.path.join(os.path.dirname(os.path.abspath(__file__)), "mcp_live_feed.json")
        checks["bridge"] = os.path.exists(bpath)
        if checks["bridge"]:
            # Also validate content has required fields
            try:
                with open(bpath, "r") as f:
                    data = json.load(f)
                checks["bridge"] = bool(data.get("nifty_50") is not None and data.get("bank_nifty") is not None)
            except Exception:
                checks["bridge"] = False
    except Exception:
        checks["bridge"] = False
    
    # Feed age check (staleness)
    feed_age = _get_feed_age_seconds(bridge_path)
    if feed_age is not None:
        checks["feed_age_sec"] = feed_age
        # Stale if older than 15 minutes (900 sec) during market hours
        checks["feed_fresh"] = feed_age <= 900 or not enforce["feed"]
    else:
        checks["feed_fresh"] = not enforce["feed"]
    
    # Interval age check (scheduler progress)
    interval_age = _get_interval_age_seconds(interval_path)
    if interval_age is not None:
        checks["interval_age_sec"] = interval_age
        # Stale if no interval completed in 30 minutes (1800 sec) during market hours
        checks["interval_fresh"] = interval_age <= 1800 or not enforce["interval"]
    else:
        checks["interval_fresh"] = not enforce["interval"]
    
    # Circuit breakers
    circuits: Dict[str, str] = {}
    try:
        from circuit_breaker import KITE_CIRCUIT, MCP_CIRCUIT, NSE_CIRCUIT
        for name, cb in (("kite", KITE_CIRCUIT), ("nse", NSE_CIRCUIT), ("mcp", MCP_CIRCUIT)):
            circuits[name] = cb.state.value
    except Exception:
        logger.debug("HEALTH_WATCHDOG", "HEALTH_WATCHDOG circuit check skipped")
    
    # Overall readiness: DB + bridge + fresh feed + fresh interval
    ready = bool(checks.get("db") and checks.get("bridge") and checks.get("feed_fresh") and checks.get("interval_fresh"))
    
    # P6 A7: informational only; a restart gap does not make the process unready.
    missed_count = 0
    try:
        import missed_intervals
        today = (now or datetime.now(_IST)).strftime("%Y-%m-%d")
        missed_count = len(missed_intervals.load(today))
    except Exception:  # noqa: BLE001 - the probe must never fail on this
        logger.debug("HEALTH_WATCHDOG", "missed-interval count skipped")

    return {
        "missed_intervals": missed_count,
        "ready": ready,
        "checks": checks,
        "circuits": circuits,
        "feed_age_sec": feed_age,
        "interval_age_sec": interval_age,
        "session_active": enforce["session_active"],
    }
class HealthWatchdog:
    """Daemon thread: probe every interval; alert, optionally restart."""
    def __init__(self, interval_seconds: int = 300, fail_threshold: int = 3, restart_cooldown_seconds: int = 1800):
        self.interval = max(30, int(interval_seconds))
        self.fail_threshold = max(1, int(fail_threshold))
        self.cooldown = max(60, int(restart_cooldown_seconds))
        self._failures = 0
        self._last_restart = 0.0
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
    def start(self):
        if self._thread and self._thread.is_alive():
            return self._thread
        self._thread = threading.Thread(target=self._loop, daemon=True, name="health-watchdog")
        self._thread.start()
        logger.info("HEALTH_WATCHDOG", f"HEALTH_WATCHDOG started (interval={self.interval}s, " f"fail_threshold={self.fail_threshold}, " f"auto_restart={_env_true('ENABLE_AUTO_RESTART')})")
        return self._thread
    def stop(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)
    def _loop(self):
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception as exc:  # watchdog must never die loudly
                logger.warning("HEALTH_WATCHDOG", f"HEALTH_WATCHDOG tick error: {exc}")
            self._stop.wait(self.interval)
    def tick(self) -> Dict:
        health = evaluate_health()
        if health["ready"]:
            if self._failures:
                logger.info("HEALTH_WATCHDOG", "HEALTH_WATCHDOG recovered to ready")
            self._failures = 0
            self._alerted_episode = False
            # INFO tick every probe (closes 300s blind window that hid both incidents)
            feed_age = health.get('feed_age_sec')
            interval_age = health.get('interval_age_sec')
            logger.info("HEALTH_WATCHDOG", f"HEALTH_WATCHDOG ready feed_age={feed_age:.0f}s interval_age={interval_age:.0f}s" if feed_age is not None and interval_age is not None else f"HEALTH_WATCHDOG ready feed_age={feed_age} interval_age={interval_age}")
            return health
        self._failures += 1
        logger.warning("HEALTH_WATCHDOG", f"HEALTH_WATCHDOG not ready " f"({self._failures}/{self.fail_threshold}) " f"checks={health['checks']} circuits={health['circuits']}")
        if self._failures >= self.fail_threshold:
            # SA-19: alert ONCE per sustained episode, in BOTH modes. The
            # enabled branch previously re-entered _act() every tick, logging
            # the contradictory DISABLED -> execv -> suppressed triplet seen
            # on 15-Dec; cooldown retries are now spaced by the cooldown
            # itself (_act checks _last_restart), and once the cooldown
            # expires a fresh episode alert is allowed again.
            if getattr(self, "_alerted_episode", False):
                now = time.time()
                if not _env_true("ENABLE_AUTO_RESTART") or (now - self._last_restart < self.cooldown):
                    logger.info("HEALTH_WATCHDOG", "HEALTH_WATCHDOG still unready; episode already alerted (suppressed)")
                else:
                    self._act(health)
            else:
                self._alerted_episode = True
                # SA-31: Dead-man's switch external alert on first sustained unready episode
                _dead_mans_switch_alert(
                    "HEALTH_WATCHDOG sustained unready — feed/interval/scheduler may be hung",
                    {
                        "failures": self._failures,
                        "threshold": self.fail_threshold,
                        "checks": health["checks"],
                        "circuits": health["circuits"],
                        "feed_age_sec": health.get("feed_age_sec"),
                        "interval_age_sec": health.get("interval_age_sec"),
                    }
                )
                self._act(health)
        return health
    def _act(self, health: Dict):
        if not _env_true("ENABLE_AUTO_RESTART"):
            logger.error("HEALTH_WATCHDOG", "HEALTH_WATCHDOG sustained unready; " "auto-restart DISABLED (set ENABLE_AUTO_RESTART=true " "to enable) — manual intervention required")
            return
        now = time.time()
        if now - self._last_restart < self.cooldown:
            logger.warning("HEALTH_WATCHDOG", "HEALTH_WATCHDOG restart suppressed (cooldown)")
            return
        self._last_restart = now
        self._failures = 0
        logger.error("HEALTH_WATCHDOG", "HEALTH_WATCHDOG restarting process via subprocess.Popen + os._exit")
        sys.stdout.flush()
        sys.stderr.flush()
        # Use subprocess.Popen + os._exit instead of os.execv to avoid Windows
        # multithread execv AV footgun (access violation in ntdll).
        # The new process fully replaces this one; os._exit bypasses atexit/thread cleanup.
        try:
            subprocess.Popen([sys.executable] + sys.argv, close_fds=True)
        except Exception as exc:
            logger.error("HEALTH_WATCHDOG", f"Failed to spawn restart process: {exc}")
        os._exit(1)
_WATCHDOG: Optional[HealthWatchdog] = None
def start_health_watchdog(interval_seconds: int = 300, fail_threshold: int = 3) -> HealthWatchdog:
    global _WATCHDOG
    if _WATCHDOG is None:
        _WATCHDOG = HealthWatchdog(interval_seconds, fail_threshold)
    _WATCHDOG.start()
    return _WATCHDOG
