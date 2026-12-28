"""ENH-22: opt-in decision-matrix pruning (archives first).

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


# ----------------------------------------------------------------- ENH-22
def _make_pm(tmp_path):
    from portfolio_manager import PortfolioManager
    return PortfolioManager(db_path=str(tmp_path / "t.db"))


def _seed(pm, dates, per_date=40):
    rows = []
    for d in dates:
        for i in range(per_date):
            rows.append({"trading_date": d, "interval_id": i % 40, "ticker": f"T{i % 20}", "asset_type": "SWING",
                         "composite_score": 1.0, "action_directive": "HOLD", "tech_score": 0.0, "deriv_score": 0.0,
                         "floor_score": 0.0, "cushion_pct": 0.0, "rationale": "r" * 120})
    pm.record_stock_decisions(rows)


def _dates(pm):
    with pm._get_connection() as c:
        return [r[0] for r in c.execute("SELECT DISTINCT trading_date FROM stock_decision_matrix ORDER BY 1")]


def test_prune_stock_decision_matrix_keeps_newest_sessions_only(tmp_path):
    pm = _make_pm(tmp_path)
    days = [f"2026-12-{d:02d}" for d in range(1, 16)]
    _seed(pm, days)
    res = pm.prune_stock_decision_matrix(keep_sessions=10)
    assert res["deleted"] == 5 * 40 and res["after"] == 10 * 40 and res["vacuumed"] is True
    assert _dates(pm) == days[5:]
    # rows for kept sessions are readable through the real reader
    assert pm.get_latest_stock_decisions(trading_date="2026-12-15", interval_id=0)


def test_prune_stock_decision_matrix_floor_of_two_sessions_and_idempotent(tmp_path):
    pm = _make_pm(tmp_path)
    _seed(pm, ["2026-12-01", "2026-12-02", "2026-12-03"])
    assert pm.prune_stock_decision_matrix(keep_sessions=0)["after"] == 2 * 40   # floor
    again = pm.prune_stock_decision_matrix(keep_sessions=0)
    assert again["deleted"] == 0 and again["vacuumed"] is False


def test_prune_archives_rows_before_deleting_and_archive_is_readable(tmp_path):
    import csv
    import gzip
    pm = _make_pm(tmp_path)
    days = [f"2026-11-{d:02d}" for d in range(20, 31)] + [f"2026-12-{d:02d}" for d in range(1, 6)]
    _seed(pm, days, per_date=10)
    res = pm.prune_stock_decision_matrix(keep_sessions=5)
    assert res["deleted"] == 11 * 10 and res["archived"] == 16 * 10         # every row archived, old ones deleted
    assert sorted(os.path.basename(f) for f in res["archive_files"]) == ["2026-11.csv.gz", "2026-12.csv.gz"]
    nov = list(csv.DictReader(gzip.open(os.path.join(os.path.dirname(res["archive_files"][0]), "2026-11.csv.gz"), "rt", encoding="utf-8")))
    assert len(nov) == 110 and nov[0]["trading_date"] == "2026-11-20" and "rationale" in nov[0]
    # a later run appends only the new rows, without rewriting the month or repeating the header
    _seed(pm, ["2026-12-06", "2026-12-07"], per_date=10)
    res2 = pm.prune_stock_decision_matrix(keep_sessions=5)
    assert res2["archived"] == 2 * 10 and res2["deleted"] == 2 * 10
    dec = list(csv.DictReader(gzip.open(os.path.join(os.path.dirname(res["archive_files"][0]), "2026-12.csv.gz"), "rt", encoding="utf-8")))
    assert len(dec) == 7 * 10 and len({r["trading_date"] for r in dec}) == 7


def test_prune_never_deletes_when_archive_fails(tmp_path, monkeypatch):
    pm = _make_pm(tmp_path)
    _seed(pm, [f"2026-12-{d:02d}" for d in range(1, 9)], per_date=5)

    def boom(*a, **k):
        raise OSError("disk full")
    monkeypatch.setattr(pm, "_archive_decision_rows", boom)
    res = pm.prune_stock_decision_matrix(keep_sessions=5)
    assert res["deleted"] == 0 and res["skipped"] == "archive_failed" and len(_dates(pm)) == 8


def test_prune_archive_can_be_disabled(tmp_path):
    pm = _make_pm(tmp_path)
    _seed(pm, [f"2026-12-{d:02d}" for d in range(1, 9)], per_date=5)
    res = pm.prune_stock_decision_matrix(keep_sessions=5, archive=False)
    assert res["deleted"] == 15 and res["archived"] == 0 and not (tmp_path / "archive").exists()


def test_prune_shrinks_the_file(tmp_path):
    pm = _make_pm(tmp_path)
    _seed(pm, [f"2026-11-{d:02d}" for d in range(1, 29)], per_date=200)
    def _flushed_size():
        c = sqlite3.connect(pm.db_path)
        try:
            c.execute("PRAGMA wal_checkpoint(TRUNCATE)")   # WAL mode: main file only reflects data after a checkpoint
        finally:
            c.close()
        return os.path.getsize(pm.db_path)
    before = _flushed_size()
    pm.prune_stock_decision_matrix(keep_sessions=3)
    assert _flushed_size() < before * 0.5
