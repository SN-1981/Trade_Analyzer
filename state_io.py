"""Atomic JSON state-file writes to survive transient OneDrive locks.

Writes to a temp file in the same folder, fsyncs, then os.replace()s
into place. On OSError/PermissionError retries with backoff instead of
raising, so a blocked state write never kills the scheduler loop.
"""

from __future__ import annotations

import json
import logging
import os
import time
import uuid
from typing import Any, Callable, Optional

_logger = logging.getLogger("sutrana.state_io")


def atomic_write_json(path: str, data: Any, retries: int = 3, backoff: float = 0.1,
                      on_retry: Optional[Callable[[str, str, str], None]] = None,
                      indent: Optional[int] = 2) -> bool:
    """
    Atomically write ``data`` as JSON to ``path`` using temp file + os.replace.

    Returns True on success, False on failure (logs error).
    Retries up to ``retries`` times with backoff to survive transient locks
    (e.g. OneDrive sync holding the file).

    SA-16: decoupled from the runner — retry/failure notices go through the
    stdlib logger (or an injected ``on_retry(category, message, level)``
    callback, e.g. the runner's log_telemetry) instead of importing
    mobile_desktop_runner (which made state_io unusable standalone and risked
    import cycles). Temp names are unique per attempt (pid + uuid) so
    concurrent writers cannot clobber each other's temp file (was fixed .tmp).

    ENH-20: ``indent=None`` writes compact JSON (no whitespace). Pretty-printing
    inflated current_interval.json about 6x; large hot-path state files should
    pass ``indent=None``. The default stays 2 so every existing caller is unchanged.
    """
    def _notify(cat: str, msg: str, lvl: str) -> None:
        if on_retry is not None:
            try:
                on_retry(cat, msg, lvl)
                return
            except Exception as _cb_e:
                _logger.debug("state_io on_retry callback failed: %s", _cb_e)
        _logger.log(logging.WARNING if lvl == "WARN" else logging.ERROR, "[%s] %s", cat, msg)

    for attempt in range(retries):
        tmp = f"{path}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                if indent is None:
                    json.dump(data, f, separators=(",", ":"))
                else:
                    json.dump(data, f, indent=indent)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, path)
            return True
        except (OSError, PermissionError) as e:
            wait = backoff * (2 ** attempt)
            _notify("STATE_WRITE_RETRY", f"atomic_write_json retry {attempt + 1}/{retries} after {wait:.1f}s: {e}", "WARN")
            try:
                os.remove(tmp)
            except OSError:
                pass
            time.sleep(wait)
    _notify("STATE_WRITE_FAILED", f"atomic_write_json FAILED after {retries} retries for {path}", "ERROR")
    return False