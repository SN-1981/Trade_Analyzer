"""ENH-22: archive-first decision rows (copy only, idempotent, watermark).

Hermetic: temp dirs only; nothing touches live logs/, reports/, portfolio.db or current_interval.json.
"""
import gzip
import json
import os
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

IST = timezone(timedelta(hours=5, minutes=30))
import csv
import random
import re


def _pm(tmp_path):
    from portfolio_manager import PortfolioManager
    return PortfolioManager(db_path=str(tmp_path / "t.db"))


def _seed(pm, dates, per_date=10):
    rows = [{"trading_date": d, "interval_id": i % 40, "ticker": f"T{i % 20}", "asset_type": "SWING",
             "composite_score": 1.0, "action_directive": "HOLD", "tech_score": 0.0, "deriv_score": 0.0,
             "floor_score": 0.0, "cushion_pct": 0.0, "rationale": "r"} for d in dates for i in range(per_date)]
    pm.record_stock_decisions(rows)


def _count(pm, where="1=1"):
    with pm._get_connection() as c:
        return c.execute(f"SELECT COUNT(*) FROM stock_decision_matrix WHERE {where}").fetchone()[0]


# ------------------------------------------------------------ archive first, delete later
def test_archive_copies_everything_and_deletes_nothing_and_is_idempotent(tmp_path):
    pm = _pm(tmp_path)
    _seed(pm, ["2026-11-30", "2026-12-01", "2026-12-02"])
    r1 = pm.archive_stock_decision_matrix()
    assert r1["archived"] == 30 and _count(pm) == 30                    # nothing deleted
    r2 = pm.archive_stock_decision_matrix()
    assert r2["archived"] == 0                                           # second call: nothing new, no duplicates
    _seed(pm, ["2026-12-03"])
    r3 = pm.archive_stock_decision_matrix()
    assert r3["archived"] == 10                                          # only the new rows
    nov = list(csv.DictReader(gzip.open(tmp_path / "archive/stock_decision_matrix/2026-11.csv.gz", "rt")))
    dec = list(csv.DictReader(gzip.open(tmp_path / "archive/stock_decision_matrix/2026-12.csv.gz", "rt")))
    assert len(nov) == 10 and len(dec) == 30                             # exactly once each, one header per file
    with pm._get_connection() as c:
        max_id = c.execute("SELECT MAX(id) FROM stock_decision_matrix").fetchone()[0]
    assert pm.get_decision_archive_watermark() == r3["last_id"] == max_id


def test_archive_failure_leaves_watermark_unchanged_and_retries_next_time(tmp_path, monkeypatch):
    pm = _pm(tmp_path)
    _seed(pm, ["2026-12-01", "2026-12-02"])
    real = pm._archive_decision_rows
    monkeypatch.setattr(pm, "_archive_decision_rows", lambda *a, **k: (_ for _ in ()).throw(OSError("disk full")))
    bad = pm.archive_stock_decision_matrix()
    assert bad["archived"] == 0 and "error" in bad and pm.get_decision_archive_watermark() == 0
    monkeypatch.setattr(pm, "_archive_decision_rows", real)
    assert pm.archive_stock_decision_matrix()["archived"] == 20          # nothing was lost


def test_watermark_ahead_of_table_means_recreated_db_and_rows_are_not_skipped(tmp_path):
    pm = _pm(tmp_path)
    _seed(pm, ["2026-12-01"])
    folder = tmp_path / "archive/stock_decision_matrix"
    folder.mkdir(parents=True)
    (folder / ".archive_state.json").write_text(json.dumps({"last_id": 999999}))
    assert pm.archive_stock_decision_matrix()["archived"] == 10          # re-archived rather than silently skipped


def test_prune_after_archive_deletes_only_archived_old_rows(tmp_path):
    pm = _pm(tmp_path)
    _seed(pm, [f"2026-12-{d:02d}" for d in range(1, 9)])
    res = pm.prune_stock_decision_matrix(keep_sessions=5)
    assert res["deleted"] == 30 and res["archived"] == 80 and _count(pm) == 50
    archived = list(csv.DictReader(gzip.open(res["archive_files"][0], "rt")))
    assert len(archived) == 80                                           # ALL rows archived, including the 50 kept
