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
        self.logger.addHandler(handler)
        
        # File handler for daily logs
    
    def _setup_file_handler(self):
        """Set up daily rotating file handler."""
        if self._file_handler_added:
            return
        try:
            from mobile_desktop_runner import LOGS_BASE_DIR
            log_dir = LOGS_BASE_DIR
        except ImportError:
            log_dir = "logs"
        
        now = datetime.now(IST_OFFSET)
        date_str = now.strftime("%Y%m%d")
        year_str = now.strftime("%Y")
        month_str = now.strftime("%m")
        log_path = f"{log_dir}/{year_str}/{month_str}/{date_str}/telemetry_{date_str}.log"
        
        import os
        os.makedirs(os.path.dirname(log_path), exist_ok=True)
        
        file_handler = logging.FileHandler(log_path, encoding="utf-8")
        file_handler.setFormatter(JsonFormatter())
        self.logger.addHandler(file_handler)
        # FIX (2026-12-16): was never set, so EVERY _log() call added another
        # FileHandler -- after N calls each record was written N times
        # (observed 37,948 lines for 2,993 unique on 15-Dec).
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


class JsonFormatter(logging.Formatter):
    """JSON formatter for structured logs."""
    
    def format(self, record: logging.LogRecord) -> str:
        # The message is already JSON string from StructuredLogger
        return record.getMessage()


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