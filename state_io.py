"""Atomic JSON state-file writes to survive transient OneDrive locks.

Writes to a temp file in the same folder, fsyncs, then os.replace()s
into place. On OSError/PermissionError retries with backoff instead of
raising, so a blocked state write never kills the scheduler loop.
"""

from __future__ import annotations

import json
import os
import time
from typing import Any


def atomic_write_json(path: str, data: Any, retries: int = 3, backoff: float = 0.1) -> bool:
    """
    Atomically write ``data`` as JSON to ``path`` using temp file + os.replace.

    Returns True on success, False on failure (logs error).
    Retries up to ``retries`` times with backoff to survive transient locks
    (e.g. OneDrive sync holding the file).
    """
    tmp = path + ".tmp"
    for attempt in range(retries):
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, path)
            return True
        except (OSError, PermissionError) as e:
            wait = backoff * (2 ** attempt)
            try:
                import mobile_desktop_runner as _mdr
                _mdr.log_telemetry(
                    "STATE_WRITE_RETRY",
                    f"atomic_write_json retry {attempt + 1}/{retries} after {wait:.1f}s: {e}",
                    level="WARN",
                )
            except Exception:
                print(f"STATE_WRITE_RETRY {attempt+1}/{retries}: {e}")
            time.sleep(wait)
    try:
        import mobile_desktop_runner as _mdr
        _mdr.log_telemetry(
            "STATE_WRITE_FAILED",
            f"atomic_write_json FAILED after {retries} retries for {path}",
            level="ERROR",
        )
    except Exception:
        print(f"STATE_WRITE_FAILED after {retries} retries for {path}")
    return False