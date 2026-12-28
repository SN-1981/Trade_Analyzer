#!/usr/bin/env python3
"""
Structured logging with correlation IDs for SuTrAna.
JSON-formatted logs with correlation ID propagation through the interval pipeline.
"""
import json
import logging
import sys
import uuid
from datetime import datetime, timezone, timedelta
from typing import Optional  # sweep: threading/Dict/Any were unused
from contextvars import ContextVar
from functools import wraps

# Correlation ID context variable (thread-safe, async-safe)
correlation_id_var: ContextVar[Optional[str]] = ContextVar("correlation_id", default=None)

# IST timezone
IST_OFFSET = timezone(timedelta(hours=5, minutes=30))

class StructuredLogger:
    """JSON-structured logger with correlation ID support."""
    
    def __init__(self, name: str = "sutrana", level: int = logging.INFO):
        self.logger = logging.getLogger(name)
        self.logger.setLevel(level)
        self._file_handler_added = False
        
        # Remove existing handlers to avoid duplication
        self.logger.handlers.clear()
        
        # Console handler with JSON formatter
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(JsonFormatter())
        handler.addFilter(_SkipDirectWritten())
        self.logger.addHandler(handler)
        
        # File handler for daily logs
    
    def _setup_file_handler(self):
        """Attach the daily file handler (once).

        ENH-21: DailyFileHandler re-resolves logs/YYYY/MM/YYYYMMDD/telemetry_YYYYMMDD.log on every
        record, so a daemon that runs past midnight rolls to the new day's file (the previous
        FileHandler stayed pinned to the day the process started), and size rotation is shared
        with the runner's direct writer.
        """
        if self._file_handler_added:
            return
        try:
            from telemetry_files import DailyFileHandler
        except ImportError:  # pragma: no cover - module ships with the engine
            self._file_handler_added = True
            return
        file_handler = DailyFileHandler()
        file_handler.setFormatter(JsonFormatter())
        file_handler.addFilter(_SkipDirectWritten())
        self.logger.addHandler(file_handler)
        # FIX (2026-12-16): was never set, so EVERY _log() call added another handler.
        self._file_handler_added = True

    def _log(self, level: int, category: str, message: str, **kwargs):
        """Internal log method with correlation ID."""
        # Lazy file handler setup
        if not self._file_handler_added:
            self._setup_file_handler()
        corr_id = correlation_id_var.get()
        log_entry = {
            "timestamp": datetime.now(IST_OFFSET).isoformat(),
            "level": logging.getLevelName(level),
            "category": category,
            "message": message,
            "correlation_id": corr_id,
        }
        log_entry.update(kwargs)
        
        self.logger.log(level, json.dumps(log_entry, ensure_ascii=False))
    
    def info(self, category: str, message: str, **kwargs):
        self._log(logging.INFO, category, message, **kwargs)
    
    def warning(self, category: str, message: str, **kwargs):
        self._log(logging.WARNING, category, message, **kwargs)
    
    def error(self, category: str, message: str, **kwargs):
        self._log(logging.ERROR, category, message, **kwargs)
    
    def critical(self, category: str, message: str, **kwargs):
        self._log(logging.CRITICAL, category, message, **kwargs)

    def debug(self, category: str, message: str, **kwargs):
        """Debug level (added 2026-12-16: health_watchdog called this and
        would crash -- StructuredLogger previously had no .debug)."""
        self._log(logging.DEBUG, category, message, **kwargs)
    
    def log(self, level: int, category: str, message: str, **kwargs):
        self._log(level, category, message, **kwargs)


class _SkipDirectWritten(logging.Filter):
    """Drop records the runner already printed and appended itself (log_telemetry sets this flag).

    Without it every log_telemetry line reached the console and the file twice: once rich
    (timestamp, level) via the runner and once bare via the logger's handlers.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        return not getattr(record, "sutrana_direct", False)


class JsonFormatter(logging.Formatter):
    """JSON formatter for structured logs; plain third-party lines get a timestamp and level prefix."""

    def format(self, record: logging.LogRecord) -> str:
        msg = record.getMessage()
        if msg.startswith("{"):
            return msg  # already a JSON document from StructuredLogger
        ts = datetime.fromtimestamp(record.created, IST_OFFSET).strftime("%Y-%m-%d %H:%M:%S")
        return f"[{ts}] [{record.levelname}] {msg}"


# Global logger instance
_logger = StructuredLogger("sutrana")


def get_correlation_id() -> str:
    """Get current correlation ID or generate new one."""
    corr_id = correlation_id_var.get()
    if corr_id is None:
        corr_id = str(uuid.uuid4())[:8]
        correlation_id_var.set(corr_id)
    return corr_id


def set_correlation_id(corr_id: Optional[str] = None) -> str:
    """Set correlation ID for current context."""
    if corr_id is None:
        corr_id = str(uuid.uuid4())[:8]
    correlation_id_var.set(corr_id)
    return corr_id


def with_correlation_id(func):
    """Decorator to ensure correlation ID exists for function duration."""
    @wraps(func)
    def wrapper(*args, **kwargs):
        corr_id = correlation_id_var.get()
        if corr_id is None:
            corr_id = set_correlation_id()
        try:
            return func(*args, **kwargs)
        finally:
            # Restore previous correlation ID (or clear if we created it)
            pass
    return wrapper


def log_telemetry(category: str, message: str, level: str = "INFO", **kwargs):
    """
    Drop-in replacement for existing log_telemetry.
    Maintains backward compatibility while adding structured logging.
    """
    level_map = {
        "INFO": logging.INFO,
        "WARN": logging.WARNING,
        "WARNING": logging.WARNING,
        "ERROR": logging.ERROR,
        "CRITICAL": logging.CRITICAL,
        "SUCCESS": logging.INFO,
    }
    
    level_num = level_map.get(level.upper(), logging.INFO)
    _logger._log(level_num, category, message, **kwargs)
    
    # Also print to console for backward compatibility (human-readable)
    ist_str = datetime.now(IST_OFFSET).strftime("%Y-%m-%d %I:%M:%S %p IST")
    level_prefix = f"[{level.upper()}]" if level.upper() != "SUCCESS" else "[SUCCESS]"
    print(f"[{ist_str}] [{level_prefix}] [{category.upper()}] {message}", flush=True)


def new_correlation_context() -> str:
    """Create a new correlation context for a new interval/run."""
    return set_correlation_id(str(uuid.uuid4())[:8])


def get_current_correlation_id() -> Optional[str]:
    """Get current correlation ID without creating one."""
    return correlation_id_var.get()