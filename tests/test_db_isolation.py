"""P11: the test suite never touches the live DB and does not depend on collection order."""
import hashlib
import json
import os
import sqlite3
import subprocess
import sys

import pytest

import db_isolation_support as isolation
import portfolio_manager as pm
from trading_automation_engine import CanonicalReportAssembler

TEST_13 = ("tests/test_sutrana.py::TestSuTrAnaOperationalGuarantees::"
           "test_13_index_pillars_tax_and_options_directives")


def _pillar(db_path, ticker="RELIANCE"):
    conn = sqlite3.connect(db_path)
    try:
        return conn.execute("SELECT current_spot, safe_floor, status FROM stocks WHERE ticker=?",
                            (ticker,)).fetchone()
    finally:
        conn.close()


def _sha(path):
    if not os.path.exists(path):
        return None
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def test_binding_is_never_the_live_db():
    for path in (os.environ["PORTFOLIO_DB_PATH"], pm.DB_PATH, pm.get_portfolio().db_path):
        assert isolation._canon(path) not in isolation.PROTECTED_DBS


@pytest.mark.parametrize("value", [None, isolation.REAL_DB])
def test_unset_or_live_env_value_is_replaced(monkeypatch, value):
    monkeypatch.setattr(isolation, "_OWNED", isolation.owned_db())
    if value is None:
        monkeypatch.delenv("PORTFOLIO_DB_PATH")
    else:
        monkeypatch.setenv("PORTFOLIO_DB_PATH", value)
    assert isolation._canon(isolation.bind_test_db()) not in isolation.PROTECTED_DBS


def test_developer_value_wins(monkeypatch, tmp_path):
    monkeypatch.setenv("PORTFOLIO_DB_PATH", str(tmp_path / "mine.db"))
    assert isolation.bind_test_db() == str(tmp_path / "mine.db")


def test_proxy_rebind_moves_instance_writes(monkeypatch, golden_db, tmp_path):
    inst = pm.get_portfolio()
    before = _pillar(inst.db_path)
    copy = str(tmp_path / "copy.db")
    assert isolation.restore(golden_db, copy)
    old_path = inst.db_path
    monkeypatch.setattr(inst, "db_path", copy)
    pm.portfolio.update_spot("RELIANCE", 1300.0)
    assert _pillar(copy)[0] == 1300.0
    assert _pillar(old_path) == before


def test_restore_returns_the_pristine_seed(golden_db, tmp_path):
    db = str(tmp_path / "module.db")
    assert isolation.restore(golden_db, db)
    pristine = _pillar(db)
    manager = pm.PortfolioManager(db_path=db)
    manager.update_spot("RELIANCE", 1220.0)
    assert _pillar(db)[0] == 1220.0
    assert isolation.restore(golden_db, db)
    assert _pillar(db) == pristine
    assert pristine[0] > pristine[1] and pristine[2] == "INTACT"
    section = CanonicalReportAssembler._build_pre_removal_section(
        [], pm.PortfolioManager(db_path=db).get_heavyweights())
    assert "Index Pillars" in section


def test_broken_golden_is_skipped_and_target_kept(golden_db, tmp_path, caplog):
    db = str(tmp_path / "module.db")
    assert isolation.restore(golden_db, db)
    broken = tmp_path / "broken.db"
    broken.write_bytes(b"not a database")
    before = _sha(db)
    assert not isolation.restore(str(broken), db)
    assert not isolation.restore(str(tmp_path / "missing.db"), db)
    assert _sha(db) == before
    assert "restore skipped" in caplog.text


@pytest.mark.parametrize("target", [isolation.REAL_DB, f"file:{isolation.REAL_DB}?mode=ro"])
def test_guard_refuses_the_live_db(target):
    before = _sha(isolation.REAL_DB)
    with pytest.raises(PermissionError, match="P11"):
        sqlite3.connect(target, uri=target.startswith("file:"))
    assert _sha(isolation.REAL_DB) == before


def test_guard_refuses_writing_the_live_feed():
    before = _sha(isolation.REAL_FEED)
    with pytest.raises(PermissionError, match="P11"):
        open(isolation.REAL_FEED, "a", encoding="utf-8")
    assert _sha(isolation.REAL_FEED) == before


@pytest.mark.parametrize("selection", [
    ["tests/test_auto_settle.py"],
    ["tests/test_auto_settle.py", TEST_13],
    ["enhancements/test_round2.py", TEST_13],
    ["tests/test_sutrana.py", "-k", "test_13_index_pillars"],
], ids=["early-importer", "pairing", "enhancements-pairing", "k-subset"])
def test_every_invocation_style_stays_isolated(tmp_path, selection):
    out = tmp_path / "probe.jsonl"
    env = dict(os.environ, P11_PROBE_OUT=str(out))
    env.pop("PORTFOLIO_DB_PATH", None)  # the child must bind on its own
    env["PYTHONPATH"] = os.pathsep.join(
        filter(None, [os.path.join(isolation.REPO_ROOT, "tests"), env.get("PYTHONPATH")]))
    before = _sha(isolation.REAL_DB)
    run = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "db_probe_plugin", *selection],
                         cwd=isolation.REPO_ROOT, env=env, capture_output=True, text=True, timeout=240)
    assert run.returncode == 0, run.stdout[-2000:]
    rows = [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines()]
    assert rows
    for row in rows:
        for path in (row["db_path"], row["singleton"]):
            assert path is None or isolation._canon(path) not in isolation.PROTECTED_DBS, row
    assert _sha(isolation.REAL_DB) == before


def test_module_boundary_reseeds_the_shared_singleton():
    run = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "tests/db_boundary_mutate.py", "tests/db_boundary_check.py"],
        cwd=isolation.REPO_ROOT, capture_output=True, text=True, timeout=240)
    assert run.returncode == 0 and "2 passed" in run.stdout, run.stdout[-2000:]
