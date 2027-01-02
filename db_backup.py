"""P12: SQLite connection lifetime, WAL-safe backup/restore and checkpoint.

* ``connect()`` returns a connection that CLOSES when its ``with`` block exits. A plain
  ``sqlite3.Connection`` used as a context manager only commits/rolls back.
* Backups use SQLite's online backup API, not a file copy: committed rows still in ``-wal``
  are included and a concurrent writer cannot produce a torn copy.
"""
from __future__ import annotations

import logging
import os
import sqlite3
import time
from typing import Optional, Tuple

_logger = logging.getLogger(__name__)
_BACKUP_DEADLINE_SEC = 30.0
_CHECKPOINTED: dict = {}  # abs db path -> day of the last complete checkpoint


class ClosingConnection(sqlite3.Connection):
    """Same commit/rollback semantics as sqlite3.Connection, then close on scope exit."""

    def __exit__(self, exc_type, exc_value, traceback):
        try:
            return super().__exit__(exc_type, exc_value, traceback)
        finally:
            try:
                self.close()
            except sqlite3.Error as exc:  # never mask the block's own outcome
                _logger.debug("SQLite close failed: %s", exc)


def connect(path: str, **kwargs) -> sqlite3.Connection:
    return sqlite3.connect(path, factory=ClosingConnection, **kwargs)


def _online_copy(src_path: str, dst_path: str, single_file: bool = False) -> None:
    """Copy src into dst through the backup API. Gives up (OperationalError) if locked too long."""
    deadline = time.monotonic() + _BACKUP_DEADLINE_SEC

    def _progress(status, _remaining, _total):
        # A locked source reports remaining=0, so decide on the step status (101 = SQLITE_DONE)
        if status != 101 and time.monotonic() > deadline:
            raise sqlite3.OperationalError("backup timed out: database stayed locked")

    src = sqlite3.connect(src_path, timeout=5)
    try:
        dst = sqlite3.connect(dst_path, timeout=5)
        try:
            src.backup(dst, progress=_progress)
            if single_file:
                dst.execute("PRAGMA journal_mode=DELETE")  # self-contained: no -wal sidecar
        finally:
            dst.close()
    finally:
        src.close()


def _is_sound(path: str) -> bool:
    if not os.path.isfile(path) or os.path.getsize(path) == 0:
        return False
    try:
        conn = sqlite3.connect(path, timeout=5)
        try:
            return conn.execute("PRAGMA quick_check").fetchone()[0] == "ok"
        finally:
            conn.close()
    except sqlite3.Error:
        return False


def backup_database(src_path: str, dst_path: str) -> None:
    """Write a consistent snapshot of src to dst. dst appears only when complete.

    Raises OSError or sqlite3.Error; never leaves a partial file behind.
    """
    if not os.path.isfile(src_path):  # connect() would create an empty DB and "back it up"
        raise FileNotFoundError(src_path)
    tmp = dst_path + ".tmp"
    try:
        _online_copy(src_path, tmp, single_file=True)
        os.replace(tmp, dst_path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def restore_database(backup_path: str, db_path: str) -> bool:
    """Restore backup over db_path. Returns False (live files kept) when it cannot do so safely.

    A damaged database that cannot be written to is moved aside as ``<db>.corrupt-<ts>``
    (with its ``-wal``/``-shm``), never deleted.
    """
    if not _is_sound(backup_path):
        _logger.error("V-66: backup %s failed its integrity check; not restoring", backup_path)
        return False
    try:
        _online_copy(backup_path, db_path)
        if _is_sound(db_path):
            return True
    except sqlite3.OperationalError as exc:  # locked/busy: the file may be fine, leave it
        _logger.error("V-66: restore skipped, database is in use: %s", exc)
        return False
    except sqlite3.DatabaseError as exc:
        _logger.warning("V-66: cannot write into damaged database (%s); moving it aside", exc)

    aside = f"{db_path}.corrupt-{time.strftime('%Y%m%d_%H%M%S')}"
    moved = []
    try:
        for suffix in ("", "-wal", "-shm"):
            if os.path.exists(db_path + suffix):
                os.replace(db_path + suffix, aside + suffix)
                moved.append(suffix)
        backup_database(backup_path, db_path)
        _logger.warning("V-66: damaged database kept at %s", aside)
        return True
    except (OSError, sqlite3.Error) as exc:
        _logger.error("V-66: restore failed: %s", exc)
        for suffix in moved:
            try:
                os.replace(aside + suffix, db_path + suffix)
            except OSError as undo:
                _logger.error("V-66: could not move %s back: %s", aside + suffix, undo)
        return False


def checkpoint_wal(db_path: str) -> Tuple[int, int, int]:
    """PASSIVE checkpoint: never blocks readers or writers. Returns (busy, wal_pages, moved_pages)."""
    if not os.path.isfile(db_path):
        raise FileNotFoundError(db_path)
    conn = sqlite3.connect(db_path, timeout=5)
    try:
        return tuple(conn.execute("PRAGMA wal_checkpoint(PASSIVE)").fetchone())
    finally:
        conn.close()


def checkpoint_once_daily(db_path: str, day: str) -> Optional[Tuple[bool, str]]:
    """One complete checkpoint per day per process. None if already done, else (complete, detail).

    A partial or refused checkpoint is not recorded, so the next call retries.
    """
    key = os.path.abspath(db_path)
    if _CHECKPOINTED.get(key) == day:
        return None
    busy, wal_pages, moved = checkpoint_wal(db_path)
    complete = not busy and moved >= wal_pages
    if complete:
        _CHECKPOINTED[key] = day
    return complete, f"busy={busy} wal_pages={wal_pages} checkpointed={moved}"
