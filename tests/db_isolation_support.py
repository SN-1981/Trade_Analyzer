"""P11: one place that keeps test runs away from the daemon's live files.

Used by the repo-root conftest.py (every pytest invocation) and by tests/test_sutrana.py
(so that a plain `python tests/test_sutrana.py`, which loads no conftest, is covered too).
"""
import atexit
import logging
import os
import shutil
import sqlite3
import sys
import tempfile

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REAL_DB = os.path.join(REPO_ROOT, "portfolio.db")
REAL_FEED = os.path.join(REPO_ROOT, "mcp_live_feed.json")

_log = logging.getLogger("sutrana.tests.isolation")


def _canon(path) -> str:
    return os.path.normcase(os.path.realpath(os.path.abspath(os.fsdecode(path))))


def _protected_dbs() -> set:
    """The repo DB, plus whatever .env names as the daemon's DB."""
    found = {_canon(REAL_DB)}
    try:
        from dotenv import dotenv_values
        configured = dotenv_values(os.path.join(REPO_ROOT, ".env")).get("PORTFOLIO_DB_PATH")
        if configured:
            found.add(_canon(os.path.join(REPO_ROOT, configured)))
    except ImportError:
        pass
    return found


PROTECTED_DBS = _protected_dbs()
_OWNED = None  # session DB created here (None while a developer-set value is in use)


def bind_test_db() -> str:
    """setdefault PORTFOLIO_DB_PATH to a temp DB. A developer value wins, unless it is the live DB."""
    global _OWNED
    current = os.environ.get("PORTFOLIO_DB_PATH")
    if current and _canon(current) not in PROTECTED_DBS:
        return current
    tmp = tempfile.mkdtemp(prefix="sutrana_test_db_")
    atexit.register(shutil.rmtree, tmp, True)
    _OWNED = os.path.join(tmp, "fixture_portfolio.db")
    os.environ["PORTFOLIO_DB_PATH"] = _OWNED
    return _OWNED


def owned_db():
    return _OWNED


def restore(golden: str, target: str) -> bool:
    """Overwrite `target` with the pristine seed. Fail-soft: never breaks a test run."""
    try:
        if not os.path.isfile(golden):  # connect() would create an empty DB and copy that
            raise FileNotFoundError(golden)
        src = sqlite3.connect(golden)
        try:
            src.execute("SELECT 1 FROM stocks LIMIT 1")
            dst = sqlite3.connect(target, timeout=10)
            try:
                src.backup(dst)
            finally:
                dst.close()
        finally:
            src.close()
        return True
    except (OSError, sqlite3.Error) as exc:
        _log.warning("P11: pristine DB restore skipped: %s", exc)
        return False


def _audit(event, args):
    """Last line of defence: refuse to open the live DB or to change the live feed."""
    path = None
    if event == "sqlite3.connect":
        raw = os.fsdecode(args[0])
        if raw.startswith("file:"):
            raw = raw[5:].split("?", 1)[0]
        if raw != ":memory:" and _canon(raw) in PROTECTED_DBS:
            path = raw
    elif event == "open" and isinstance(args[0], (str, bytes)):
        writing = args[2] & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND)
        name = os.fsdecode(args[0])
        if writing and name.endswith(("mcp_live_feed.json", ".db")):
            if _canon(name) == _canon(REAL_FEED) or _canon(name) in PROTECTED_DBS:
                path = name
    elif event == "os.rename" and args[3] == -1:
        name = os.fsdecode(args[1])
        if name.endswith(("mcp_live_feed.json", ".db")):
            if _canon(name) == _canon(REAL_FEED) or _canon(name) in PROTECTED_DBS:
                path = name
    if path is not None:
        raise PermissionError(f"P11: a test tried to touch a live file: {path}")


_GUARD_INSTALLED = False


def install_guard() -> None:
    global _GUARD_INSTALLED
    if not _GUARD_INSTALLED:  # audit hooks cannot be removed, so add only one
        sys.addaudithook(_audit)
        _GUARD_INSTALLED = True
