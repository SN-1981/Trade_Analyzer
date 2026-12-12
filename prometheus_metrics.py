#!/usr/bin/env python3
"""Prometheus text-format metrics for SuTrAna (P3 observability).
Collects resource_monitor, rate_limiter and circuit_breaker state and
renders it at GET /metrics on the loopback dashboard server. No external
dependency (no prometheus_client) by design.
"""
import threading
import time
from typing import Callable, Dict
from structured_logging import _logger as logger
class PrometheusMetrics:
    """Thread-safe gauge store with periodic background collection."""
    def __init__(self, update_interval: int = 30):
        self._metrics: Dict[str, tuple] = {}  # key -> (value, labels, help)
        self._collectors: Dict[str, Callable] = {}
        self._lock = threading.RLock()
        self._interval = max(5, int(update_interval))
        self._running = False
        self._thread = None
        self.set_gauge("sutrana_info", 1, {"version": "1.0"}, "SuTrAna application info")
        self.set_gauge("sutrana_build_timestamp_seconds", time.time(), {}, "Build timestamp")
    @staticmethod
    def _key(name: str, labels: Dict[str, str]) -> str:
        if not labels:
            return name
        inner = ",".join(f'{k}="{v}"' for k, v in sorted(labels.items()))
        return f"{name}{{{inner}}}"
    def set_gauge(self, name, value, labels=None, help_text=""):
        with self._lock:
            self._metrics[self._key(name, labels or {})] = ( float(value), dict(labels or {}), help_text)
    def inc_counter(self, name, value=1.0, labels=None, help_text=""):
        key = self._key(name, labels or {})
        with self._lock:
            cur = self._metrics.get(key, (0.0, dict(labels or {}), help_text))[0]
            self._metrics[key] = (cur + float(value), dict(labels or {}), help_text)
    def register_collector(self, name: str, collector: Callable):
        with self._lock:
            self._collectors[name] = collector
    def start(self):
        with self._lock:
            if self._running:
                return
            self._running = True
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()
        logger.info("PROMETHEUS_METRICS", "PROMETHEUS_METRICS collector started")
    def stop(self):
        with self._lock:
            self._running = False
        if self._thread:
            self._thread.join(timeout=5)
    def _loop(self):
        while self._running:
            try:
                self.collect_now()
            except Exception as exc:  # never let collection kill the loop
                logger.error("PROMETHEUS_METRICS", f"PROMETHEUS_METRICS error: {exc}")
            time.sleep(self._interval)
    def collect_now(self):
        with self._lock:
            collectors = dict(self._collectors)
        for cname, collector in collectors.items():
            try:
                for mname, mdata in (collector() or {}).items():
                    if isinstance(mdata, dict):
                        self.set_gauge(mname, mdata.get("value", 0), mdata.get("labels", {}), mdata.get("help", ""))
                    else:
                        self.set_gauge(mname, mdata)
            except Exception as exc:
                logger.error("PROMETHEUS_METRICS", f"PROMETHEUS_METRICS collector {cname} failed: {exc}")
    def generate_metrics_text(self) -> str:
        with self._lock:
            snapshot = dict(self._metrics)
        by_name: Dict[str, list] = {}
        for key, (value, labels, help_text) in snapshot.items():
            base = key.split("{")[0]
            by_name.setdefault(base, []).append((key, value, help_text))
        lines = []
        for name in sorted(by_name):
            entries = by_name[name]
            lines.append(f"# HELP {name} {entries[0][2]}")
            lines.append(f"# TYPE {name} gauge")
            for key, value, _ in sorted(entries):
                lines.append(f"{key} {value}")
        return "\n".join(lines) + "\n"
    def get_all_metrics(self) -> Dict[str, float]:
        with self._lock:
            return {k: v[0] for k, v in self._metrics.items()}
def _collect_resources():
    try:
        from resource_monitor import RESOURCE_MONITOR
        u = RESOURCE_MONITOR.get_current_usage()
        return {
            "sutrana_memory_mb": {"value": u.get("memory_mb", 0), "help": "Process memory MB"},
            "sutrana_memory_percent": {"value": u.get("memory_percent", 0), "help": "Process memory %"},
            "sutrana_cpu_percent": {"value": u.get("cpu_percent", 0), "help": "Process CPU %"},
            "sutrana_disk_percent": {"value": u.get("disk_percent", 0), "help": "Disk usage %"},
            "sutrana_threads": {"value": u.get("threads", 0), "help": "Thread count"},
            "sutrana_open_files": {"value": u.get("open_files", 0), "help": "Open files"},
        }
    except Exception:
        return {}
def _collect_circuits():
    try:
        from circuit_breaker import KITE_CIRCUIT, MCP_CIRCUIT, NSE_CIRCUIT
        out = {}
        for svc, cb in (("kite", KITE_CIRCUIT), ("nse", NSE_CIRCUIT), ("mcp", MCP_CIRCUIT)):
            state = cb.state.value
            out[f"sutrana_circuit_breaker_{svc}_state"] = {
                "value": {"closed": 1, "half_open": 0.5}.get(state, 0),
                "labels": {"circuit": svc, "state": state},
                "help": "Circuit state (closed=1, half_open=0.5, open=0)",
            }
            out[f"sutrana_circuit_breaker_{svc}_failures"] = {
                "value": cb._failure_count,
                "labels": {"circuit": svc},
                "help": "Consecutive failures",
            }
        return out
    except Exception:
        return {}
def _collect_process():
    import os
    out = {"sutrana_process_pid": {"value": os.getpid(), "help": "Process ID"}}
    try:
        import psutil
        out["sutrana_process_uptime_seconds"] = {
            "value": time.time() - psutil.Process().create_time(),
            "help": "Process uptime seconds",
        }
    except Exception:
        logger.debug("PROMETHEUS_METRICS", "PROMETHEUS_METRICS psutil unavailable, uptime skipped")
    return out
PROMETHEUS_METRICS = PrometheusMetrics()
def init_prometheus_metrics(update_interval: int = 30) -> PrometheusMetrics:
    """Register default collectors on the global instance and start it."""
    PROMETHEUS_METRICS.register_collector("resources", _collect_resources)
    PROMETHEUS_METRICS.register_collector("circuits", _collect_circuits)
    PROMETHEUS_METRICS.register_collector("process", _collect_process)
    PROMETHEUS_METRICS.collect_now()
    PROMETHEUS_METRICS.start()
    return PROMETHEUS_METRICS
