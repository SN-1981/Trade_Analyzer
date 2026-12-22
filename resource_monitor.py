#!/usr/bin/env python3
"""
Resource monitoring for SuTrAna.
Monitors memory, CPU, disk usage and provides alerts.
"""
import os
import psutil
import threading
import time
from typing import Dict, Any, Optional, Callable, List
from dataclasses import dataclass
from threading import Thread
from structured_logging import _logger as logger  # sweep: field/logging were unused
@dataclass
class ResourceThresholds:
    """Thresholds for resource alerts."""
    memory_mb: int = 512
    cpu_percent: float = 80.0
    disk_percent: float = 85.0
    memory_warning_mb: int = 400
    cpu_warning_percent: float = 60.0
    thread_warning_count: int = 100
@dataclass
class ResourceSnapshot:
    """Snapshot of current resource usage."""
    timestamp: float
    memory_mb: float
    memory_percent: float
    cpu_percent: float
    disk_percent: float
    threads: int
    open_files: int
class ResourceMonitor:
    """
    Monitors system resources and triggers alerts when thresholds exceeded.
    Runs in background thread, snapshots at configurable interval.
    """
    def __init__(self, thresholds: Optional[ResourceThresholds] = None, interval_seconds: int = 60, alert_callback: Optional[Callable[[str, Dict[str, Any]], None]] = None):
        self.thresholds = thresholds or ResourceThresholds()
        self.interval_seconds = interval_seconds
        self.alert_callback = alert_callback
        self._running = False
        self._thread: Optional[Thread] = None
        self._lock = threading.Lock()
        self._snapshots: List[Dict] = []
        self._max_snapshots = 1000
        self._alerted_critical = set()
        self._alerted_warning = set()
    def start(self):
        """Start the monitoring thread."""
        with self._lock:
            if self._running:
                return
            self._running = True
            self._thread = Thread(target=self._monitor_loop, daemon=True)
            self._thread.start()
            logger.info("RESOURCE_MONITOR", f"ResourceMonitor started (interval={self.interval_seconds}s)")
    def stop(self):
        """Stop the monitoring thread."""
        with self._lock:
            if not self._running:
                return
            self._running = False
        if self._thread:
            self._thread.join(timeout=5)
        logger.info("RESOURCE_MONITOR", "ResourceMonitor stopped")
    def _monitor_loop(self):
        """Main monitoring loop."""
        while self._running:
            try:
                snapshot = self._take_snapshot()
                self._check_thresholds(snapshot)
                self._store_snapshot(snapshot)
            except Exception as e:
                logger.error("RESOURCE_MONITOR", f"ResourceMonitor error: {e}")
            time.sleep(self.interval_seconds)
    def _take_snapshot(self) -> Dict[str, Any]:
        """Take a snapshot of current resource usage."""
        process = psutil.Process()
        # Memory
        mem_info = process.memory_info()
        memory_mb = mem_info.rss / (1024 * 1024)
        memory_percent = process.memory_percent()
        # CPU
        cpu_percent = process.cpu_percent(interval=0.1)
        # Disk
        disk_usage = psutil.disk_usage(os.path.dirname(__file__))
        disk_percent = (disk_usage.used / disk_usage.total) * 100
        # Other
        threads = process.num_threads()
        try:
            open_files = len(process.open_files())
        except (psutil.AccessDenied, psutil.NoSuchProcess):
            open_files = 0
        return {
            "timestamp": time.time(),
            "memory_mb": memory_mb,
            "memory_percent": memory_percent,
            "cpu_percent": cpu_percent,
            "disk_percent": disk_percent,
            "threads": threads,
            "open_files": open_files,
        }
    def _check_thresholds(self, snapshot: Dict[str, Any]):
        """Check if any thresholds exceeded and trigger alerts."""
        memory_mb = snapshot["memory_mb"]
        cpu_percent = snapshot["cpu_percent"]
        disk_percent = snapshot["disk_percent"]
        thread_count = snapshot["threads"]
        # Critical alerts
        if memory_mb >= self.thresholds.memory_mb:
            self._alert("CRITICAL", "Memory limit exceeded", { "memory_mb": memory_mb, "threshold_mb": self.thresholds.memory_mb, })
        if cpu_percent >= self.thresholds.cpu_percent:
            self._alert("CRITICAL", "CPU limit exceeded", { "cpu_percent": cpu_percent, "threshold_percent": self.thresholds.cpu_percent, })
        if disk_percent >= self.thresholds.disk_percent:
            self._alert("CRITICAL", "Disk space limit exceeded", { "disk_percent": disk_percent, "threshold_percent": self.thresholds.disk_percent, })
        # Warning alerts
        if memory_mb >= self.thresholds.memory_warning_mb:
            self._alert("WARNING", "Memory usage elevated", { "memory_mb": memory_mb, "warning_threshold_mb": self.thresholds.memory_warning_mb, })
        if cpu_percent >= self.thresholds.cpu_warning_percent:
            self._alert("WARNING", "CPU usage elevated", { "cpu_percent": cpu_percent, "warning_threshold_percent": self.thresholds.cpu_warning_percent, })
        # Thread count warning (early indicator of leaked worker threads from MCP subprocesses)
        if thread_count >= self.thresholds.thread_warning_count:
            self._alert("WARNING", "Thread count elevated — possible leaked MCP worker threads", { "thread_count": thread_count, "warning_threshold": self.thresholds.thread_warning_count, })
    def _alert(self, level: str, message: str, details: Dict[str, Any]):
        """Trigger alert if not already alerted for this condition."""
        alert_key = f"{level}:{message}"
        if level == "CRITICAL" and alert_key in self._alerted_critical:
            return
        if level == "WARNING" and alert_key in self._alerted_warning:
            return
        if level == "CRITICAL":
            self._alerted_critical.add(alert_key)
        else:
            self._alerted_warning.add(alert_key)
        # Log - StructuredLogger API is 2-arg: logger.info(category, message)
        level_method = getattr(logger, level.lower())
        level_method("RESOURCE_MONITOR", f"RESOURCE {level}: {message} | {details}")
        # Callback
        if self.alert_callback:
            try:
                self.alert_callback(level, { "message": message, "details": details, "timestamp": time.time(), })
            except Exception as e:
                logger.error("RESOURCE_MONITOR", f"Alert callback failed: {e}")
    def _store_snapshot(self, snapshot: Dict[str, Any]):
        """Store snapshot in rolling buffer."""
        with self._lock:
            self._snapshots.append(snapshot)
            if len(self._snapshots) > self._max_snapshots:
                self._snapshots = self._snapshots[-self._max_snapshots:]
    def get_current_usage(self) -> Dict[str, Any]:
        """Get current resource usage (blocking)."""
        return self._take_snapshot()
    def get_history(self, limit: int = 100) -> List[Dict[str, Any]]:
        """Get recent snapshots."""
        with self._lock:
            return self._snapshots[-limit:]
    def reset_alerts(self):
        """Reset alert state (e.g., after recovery)."""
        with self._lock:
            self._alerted_critical.clear()
            self._alerted_warning.clear()
    def update_thresholds(self, **kwargs):
        """Update thresholds dynamically."""
        for key, value in kwargs.items():
            if hasattr(self.thresholds, key):
                setattr(self.thresholds, key, value)
                logger.info("RESOURCE_MONITOR", f"ResourceMonitor threshold updated: {key} = {value}")
# Global resource monitor instance
DEFAULT_THRESHOLDS = ResourceThresholds()
RESOURCE_MONITOR = ResourceMonitor()
def start_resource_monitoring(interval_seconds: int = 60, thresholds: Optional[ResourceThresholds] = None):
    """Start the global resource monitor."""
    global RESOURCE_MONITOR
    if thresholds is None:
        thresholds = DEFAULT_THRESHOLDS
    RESOURCE_MONITOR = ResourceMonitor(thresholds=thresholds, interval_seconds=interval_seconds)
    RESOURCE_MONITOR.start()
    return RESOURCE_MONITOR
def stop_resource_monitoring():
    """Stop the global resource monitor."""
    global RESOURCE_MONITOR
    if RESOURCE_MONITOR:
        RESOURCE_MONITOR.stop()
