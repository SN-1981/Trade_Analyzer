"""P12: connections close on scope exit; backup/restore/checkpoint are WAL-safe. Hermetic."""
import ast
import glob
import logging
import os
import sqlite3
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import db_backup  # noqa: E402
from portfolio_manager import PortfolioManager  # noqa: E402


@pytest.fixture
def pm(tmp_path):
    return PortfolioManager(db_path=str(tmp_path / "p.db"))


def _closed(conn):
    with pytest.raises(sqlite3.ProgrammingError):
        conn.execute("SELECT 1")
    return True


def _rows(path):
    with db_backup.connect(path) as c:
        return [r[0] for r in c.execute("SELECT x FROM t ORDER BY x")]


def _wal_db(path):
    """WAL database with one committed, NOT yet checkpointed row; returns the open writer."""
    writer = sqlite3.connect(path)
    writer.execute("PRAGMA journal_mode=WAL")
    writer.execute("PRAGMA wal_autocheckpoint=0")
    writer.execute("CREATE TABLE t(x)")
    writer.execute("INSERT INTO t VALUES (1)")
    writer.commit()
    return writer


def test_commit_then_close(pm):
    with pm._get_connection() as c:
        c.execute("CREATE TABLE t(x)")
        c.execute("INSERT INTO t VALUES (1)")
    assert _closed(c)
    c.close()  # second close is a no-op
    assert _rows(pm.db_path) == [1]


def test_exception_rolls_back_and_closes(pm):
    with pm._get_connection() as c:
        c.execute("CREATE TABLE t(x)")
    with pytest.raises(KeyError):
        with pm._get_connection() as c:
            c.execute("INSERT INTO t VALUES (1)")
            raise KeyError("boom")
    assert _closed(c)
    assert _rows(pm.db_path) == []


def test_transaction_helper_closes(pm):
    with pm.transaction() as c:
        c.execute("SELECT 1")
    assert _closed(c)


@pytest.mark.skipif(not os.path.isdir("/proc/self/fd"), reason="needs /proc")
def test_no_handle_accumulation(pm):
    import gc

    def handles():
        real = os.path.realpath(pm.db_path)
        return sum(os.path.realpath(f"/proc/self/fd/{f}") == real for f in os.listdir("/proc/self/fd"))

    gc.collect()
    gc.disable()
    try:
        before = handles()
        for _ in range(50):
            pm.get_daily_market_snapshots(limit=1)
        assert handles() <= before
    finally:
        gc.enable()


def test_shared_conn_stays_open_for_inner_method(pm):
    with pm._get_connection() as c:
        pm.upgrade_lot_sizes(conn=c)
        c.execute("SELECT 1")  # inner method must not close the caller's handle
    assert _closed(c)


def test_backup_includes_uncheckpointed_wal_rows(tmp_path):
    src, dst = str(tmp_path / "a.db"), str(tmp_path / "b.db")
    writer = _wal_db(src)
    try:
        db_backup.backup_database(src, dst)
    finally:
        writer.close()
    assert _rows(dst) == [1]
    assert not os.path.exists(dst + "-wal") and not os.path.exists(dst + ".tmp")


def test_backup_of_locked_source_leaves_nothing(tmp_path, monkeypatch):
    src, dst = str(tmp_path / "a.db"), str(tmp_path / "b.db")
    holder = sqlite3.connect(src, isolation_level=None)
    holder.execute("CREATE TABLE t(x)")
    holder.execute("BEGIN EXCLUSIVE")
    holder.execute("INSERT INTO t VALUES (1)")
    monkeypatch.setattr(db_backup, "_BACKUP_DEADLINE_SEC", 0.0)
    real = sqlite3.connect
    monkeypatch.setattr(db_backup.sqlite3, "connect", lambda p, **k: real(p, **{**k, "timeout": 0.1}))
    try:
        with pytest.raises(sqlite3.Error):
            db_backup.backup_database(src, dst)
    finally:
        holder.close()
    assert not os.path.exists(dst) and not os.path.exists(dst + ".tmp")


def test_missing_source_is_not_fabricated(tmp_path):
    with pytest.raises(FileNotFoundError):
        db_backup.backup_database(str(tmp_path / "none.db"), str(tmp_path / "b.db"))
    assert os.listdir(tmp_path) == []


def test_restore_over_live_wal(tmp_path):
    good, live = str(tmp_path / "good.db"), str(tmp_path / "live.db")
    writer = _wal_db(live)
    db_backup.backup_database(live, good)
    writer.execute("INSERT INTO t VALUES (2)")
    writer.commit()
    try:
        assert db_backup.restore_database(good, live) is True
        assert _rows(live) == [1]  # the newer -wal frames must not resurface
    finally:
        writer.close()
    assert _rows(live) == [1]


def test_restore_moves_garbage_aside(tmp_path):
    good, live = str(tmp_path / "good.db"), str(tmp_path / "live.db")
    _wal_db(live).close()
    db_backup.backup_database(live, good)
    with open(live, "wb") as f:
        f.write(b"garbage" * 1000)
    assert db_backup.restore_database(good, live) is True
    assert _rows(live) == [1]
    assert [n for n in os.listdir(tmp_path) if n.startswith("live.db.corrupt-")]


def test_restore_refuses_bad_backup(tmp_path):
    bad, live = str(tmp_path / "bad.db"), str(tmp_path / "live.db")
    _wal_db(live).close()
    with open(bad, "wb") as f:
        f.write(b"garbage" * 1000)
    assert db_backup.restore_database(bad, live) is False
    assert _rows(live) == [1]


def test_checkpoint_once_a_day_and_retry_when_blocked(tmp_path):
    path = str(tmp_path / "a.db")
    writer = _wal_db(path)
    reader = sqlite3.connect(path, isolation_level=None)
    reader.execute("BEGIN")
    reader.execute("SELECT * FROM t").fetchall()  # pins the WAL at one row
    writer.execute("INSERT INTO t VALUES (2)")
    writer.commit()
    try:
        assert db_backup.checkpoint_once_daily(path, "2027-01-04")[0] is False
        reader.execute("COMMIT")
        assert db_backup.checkpoint_once_daily(path, "2027-01-04")[0] is True
        assert db_backup.checkpoint_once_daily(path, "2027-01-04") is None
    finally:
        reader.close()
        writer.close()


def test_housekeeping_emits_checkpoint_once(pm, monkeypatch):
    import types

    from mdr_phases import phase_execute_and_render as phase

    seen = []
    fake = types.SimpleNamespace(portfolio=pm, log_telemetry=lambda cat, msg, **k: seen.append(cat),
                                 prune_older_reports=lambda: 0)
    monkeypatch.setitem(sys.modules, "mobile_desktop_runner", fake)
    monkeypatch.setattr(sys, "argv", ["runner"])
    phase._post_close_housekeeping("08:45 PM")
    phase._post_close_housekeeping("08:45 PM")
    assert seen.count("WAL_CHECKPOINT") == 1 and "WAL_CHECKPOINT_BUSY" not in seen


def _production_trees():
    for path in glob.glob(os.path.join(ROOT, "**", "*.py"), recursive=True):
        rel = os.path.relpath(path, ROOT).replace(os.sep, "/")
        if rel.split("/")[0] in ("tests", "scratch", "backups", ".kilo", "venv", ".venv"):
            continue
        with open(path, encoding="utf-8") as f:
            yield rel, ast.parse(f.read())


def test_static_audit_no_unscoped_or_raw_connections():
    problems = []
    for rel, tree in _production_trees():
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and rel != "db_backup.py":
                name = ast.unparse(node.func)
                if name in ("sqlite3.connect", "_sqlite3.connect"):
                    problems.append(f"{rel}:{node.lineno} raw connect")
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Call) \
                    and ast.unparse(node.value.func).endswith("_get_connection"):
                problems.append(f"{rel}:{node.lineno} chained _get_connection().{node.attr}")
            if isinstance(node, ast.With):  # `with c:` on a shared handle would close it early
                for item in node.items:
                    if isinstance(item.context_expr, ast.Name) and item.context_expr.id in ("c", "conn", "_conn"):
                        problems.append(f"{rel}:{node.lineno} with on a shared connection")
    assert problems == []
