#!/usr/bin/env python3
"""Health watchdog (P3): periodic readiness probe with safe auto-restart.
Evaluates the same signals as GET /ready (DB + bridge file) plus circuit
states. On sustained un-readiness it logs WARN/ERROR via structured
logging. Actual process restart happens ONLY when
ENABLE_AUTO_RESTART=true (default off — alert-only is the safe default for a read-only desk monitor). Restart = os.execv re-exec of the same command,
guarded by a cooldown so a persistently broken env cannot loop-restart.
Never raises into the caller.
"""
import os
import sys
import threading
import time
from typing import Dict, Optional
from structured_logging import _logger as logger
def _env_true(name: str) -> bool:
    return os.getenv(name, "").strip().lower() in ("true", "1", "yes", "on")
def evaluate_health(db_path: Optional[str] = None, bridge_path: Optional[str] = None) -> Dict:
    """Return {"ready": bool, "checks": {...}, "circuits": {...}}."""
    checks: Dict[str, bool] = {}
    try:
        import sqlite3
        path = db_path or os.getenv( "PORTFOLIO_DB_PATH", os.path.join(os.path.dirname(os.path.abspath(__file__)), "portfolio.db"))
        with sqlite3.connect(path, timeout=5) as conn:
            conn.execute("SELECT 1")
        checks["db"] = True
    except Exception:
        checks["db"] = False
    try:
        bpath = bridge_path or os.path.join( os.path.dirname(os.path.abspath(__file__)), "mcp_live_feed.json")
        checks["bridge"] = os.path.exists(bpath)
    except Exception:
        checks["bridge"] = False
    circuits: Dict[str, str] = {}
    try:
        from circuit_breaker import KITE_CIRCUIT, MCP_CIRCUIT, NSE_CIRCUIT
        for name, cb in (("kite", KITE_CIRCUIT), ("nse", NSE_CIRCUIT), ("mcp", MCP_CIRCUIT)):
            circuits[name] = cb.state.value
    except Exception:
        logger.debug("HEALTH_WATCHDOG", "HEALTH_WATCHDOG circuit check skipped")
    ready = bool(checks.get("db") and checks.get("bridge"))
    return {"ready": ready, "checks": checks, "circuits": circuits}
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
        logger.error("HEALTH_WATCHDOG", "HEALTH_WATCHDOG restarting process via os.execv")
        sys.stdout.flush()
        sys.stderr.flush()
        os.execv(sys.executable, [sys.executable] + sys.argv)
_WATCHDOG: Optional[HealthWatchdog] = None
def start_health_watchdog(interval_seconds: int = 300, fail_threshold: int = 3) -> HealthWatchdog:
    global _WATCHDOG
    if _WATCHDOG is None:
        _WATCHDOG = HealthWatchdog(interval_seconds, fail_threshold)
    _WATCHDOG.start()
    return _WATCHDOG
