"""ENH-21: single, rotation-safe writer for the daily telemetry file.

logs/YYYY/MM/YYYYMMDD/telemetry_YYYYMMDD.log

Why a shared writer: two code paths used to append to the same file (the runner's
log_telemetry and the structured-logging FileHandler). The handler also froze its
path at first use, so a daemon started on day N kept writing JSON lines into day N's
file for days. One writer that re-resolves the path on every write fixes both, and
makes size-based rotation safe on Windows (no second long-lived handle to the file).
"""
from __future__ import annotations

import gzip
import logging
import os
import shutil
import threading
from datetime import datetime, timedelta, timezone
from typing import Optional

_IST = timezone(timedelta(hours=5, minutes=30))
_LOCK = threading.Lock()
_DIRS_MADE: set = set()


def max_bytes() -> int:
    """Rotation threshold (SUTRANA_LOG_MAX_BYTES, default 5 MiB; 0 disables rotation)."""
    try:
        return int(os.getenv("SUTRANA_LOG_MAX_BYTES", str(5 * 1024 * 1024)))
    except ValueError:
        return 5 * 1024 * 1024


def daily_path(base_dir: Optional[str] = None, now: Optional[datetime] = None) -> str:
    base = base_dir or os.getenv("LOGS_BASE_DIR", "logs")
    now = now or datetime.now(_IST)
    d = now.strftime("%Y%m%d")
    return os.path.join(base, now.strftime("%Y"), now.strftime("%m"), d, f"telemetry_{d}.log")


def _rotate(path: str) -> None:
    """Compress the current file to <path>.1.gz (replacing the previous generation), then truncate it."""
    gz = path + ".1.gz"
    tmp = gz + ".tmp"
    with open(path, "rb") as src, gzip.open(tmp, "wb") as dst:
        shutil.copyfileobj(src, dst)
    os.replace(tmp, gz)
    with open(path, "wb"):
        pass  # truncate in place


def write_line(text: str, base_dir: Optional[str] = None, now: Optional[datetime] = None) -> bool:
    """Append one line to today's telemetry file. Never raises; returns False on I/O failure."""
    path = daily_path(base_dir, now)
    try:
        with _LOCK:
            folder = os.path.dirname(path)
            if folder not in _DIRS_MADE:
                os.makedirs(folder, exist_ok=True)
                _DIRS_MADE.add(folder)
            limit = max_bytes()
            if limit > 0:
                try:
                    if os.path.getsize(path) >= limit:
                        _rotate(path)
                except FileNotFoundError:
                    pass
                except OSError:
                    pass  # e.g. OneDrive lock: skip rotation this time, still write
            # utf-8-sig writes a BOM only at the start of an empty file, so Windows
            # PowerShell 5.1 and older editors do not read ₹ / — as cp1252.
            with open(path, "a", encoding="utf-8-sig") as f:
                f.write(text.rstrip("\n") + "\n")
        return True
    except OSError:
        return False


class DailyFileHandler(logging.Handler):
    """logging.Handler that writes through write_line(), so the date is re-resolved on every record."""

    def emit(self, record: logging.LogRecord) -> None:
        try:
            write_line(self.format(record))
        except Exception:  # noqa: BLE001 - logging must never raise
            self.handleError(record)
