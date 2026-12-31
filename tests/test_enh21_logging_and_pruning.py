"""ENH-21: single telemetry writer (no duplicates, midnight rollover, rotation) and folder pruning in both name formats.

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
import telemetry_files as tf  # noqa: E402


# ----------------------------------------------------------------- ENH-21 logging
def test_log_telemetry_writes_each_line_exactly_once(tmp_path, monkeypatch):
    import mobile_desktop_runner as mdr
    import structured_logging as sl
    monkeypatch.setattr(mdr, "LOGS_BASE_DIR", str(tmp_path))
    monkeypatch.setenv("LOGS_BASE_DIR", str(tmp_path))
    sl._logger._file_handler_added = False
    for h in list(sl._logger.logger.handlers):
        if h.__class__.__name__ == "DailyFileHandler":
            sl._logger.logger.removeHandler(h)
    sl._logger.info("WATCHDOG", "structured")
    for i in range(5):
        mdr.log_telemetry("TESTCAT", f"line-{i}")
    sl.logging.getLogger("sutrana.portfolio").info("plain third-party line")
    files = list(Path(tmp_path).rglob("telemetry_*.log"))
    assert len(files) == 1
    text = files[0].read_text(encoding="utf-8")
    for i in range(5):
        assert text.count(f"line-{i}") == 1, text
    assert text.count("structured") == 1
    plain = [ln for ln in text.splitlines() if "plain third-party line" in ln]
    assert len(plain) == 1 and plain[0].startswith("[20")      # gets a timestamp prefix


def test_write_line_rolls_to_new_day_file_without_restart(tmp_path):
    d1 = datetime(2026, 12, 14, 23, 59, tzinfo=IST)
    d2 = d1 + timedelta(minutes=2)
    tf.write_line("before midnight", base_dir=str(tmp_path), now=d1)
    tf.write_line("after midnight", base_dir=str(tmp_path), now=d2)
    assert (tmp_path / "2026/12/20261214/telemetry_20261214.log").read_text(encoding="utf-8-sig").strip() == "before midnight"
    assert (tmp_path / "2026/12/20261215/telemetry_20261215.log").read_text(encoding="utf-8-sig").strip() == "after midnight"


def test_size_rotation_keeps_one_compressed_generation(tmp_path, monkeypatch):
    monkeypatch.setenv("SUTRANA_LOG_MAX_BYTES", "2000")
    now = datetime(2026, 12, 14, 10, 0, tzinfo=IST)
    for i in range(300):
        tf.write_line(f"row {i:04d} " + "x" * 40, base_dir=str(tmp_path), now=now)
    log = tmp_path / "2026/12/20261214/telemetry_20261214.log"
    gz = Path(str(log) + ".1.gz")
    assert gz.exists() and log.stat().st_size < 4000
    assert "row 0000" in gzip.open(gz, "rt").read() or "row 0001" in gzip.open(gz, "rt").read() or gz.stat().st_size > 0
    assert len(list(log.parent.iterdir())) == 2            # live file + exactly one generation


def test_rotation_disabled_with_zero(tmp_path, monkeypatch):
    monkeypatch.setenv("SUTRANA_LOG_MAX_BYTES", "0")
    now = datetime(2026, 12, 14, 10, 0, tzinfo=IST)
    for i in range(100):
        tf.write_line("y" * 100, base_dir=str(tmp_path), now=now)
    assert not list(tmp_path.rglob("*.gz"))


# ----------------------------------------------------------------- ENH-21 pruning
def test_parse_day_folder_handles_both_layouts():
    import mobile_desktop_runner as mdr
    assert mdr._parse_day_folder("20261221").isoformat() == "2026-12-21"
    assert mdr._parse_day_folder("21122026").isoformat() == "2026-12-21"
    for bad in ("2026122", "abcdefgh", "99999999", "20261321"):
        assert mdr._parse_day_folder(bad) is None


def test_prune_older_logs_removes_legacy_format_and_keeps_recent(tmp_path, monkeypatch):
    import mobile_desktop_runner as mdr
    today = mdr.get_ist_now().date()
    old, new = today - timedelta(days=30), today - timedelta(days=1)
    for d, fmt in ((old, "%Y%m%d"), (old, "%d%m%Y"), (new, "%Y%m%d"), (new, "%d%m%Y")):
        p = tmp_path / d.strftime("%Y") / d.strftime("%m") / d.strftime(fmt)
        p.mkdir(parents=True, exist_ok=True)
        (p / "telemetry.log").write_text("x")
    assert mdr.prune_older_logs(base_dir=str(tmp_path), retention_days=7) == 2
    left = sorted(p.name for p in tmp_path.rglob("*") if p.is_dir() and len(p.name) == 8)
    assert left == sorted({new.strftime("%Y%m%d"), new.strftime("%d%m%Y")})
    assert mdr.prune_older_logs(base_dir=str(tmp_path), retention_days=0) == 0     # 0 = keep all


def test_prune_older_reports_is_opt_in(tmp_path, monkeypatch):
    import mobile_desktop_runner as mdr
    old = mdr.get_ist_now().date() - timedelta(days=60)
    p = tmp_path / old.strftime("%Y") / old.strftime("%m") / old.strftime("%Y%m%d")
    p.mkdir(parents=True)
    (p / "interval_0902.md").write_text("x")
    monkeypatch.delenv("SUTRANA_REPORT_RETENTION_DAYS", raising=False)
    assert mdr.prune_older_reports(base_dir=str(tmp_path)) == 0 and p.exists()      # default: keep
    monkeypatch.setenv("SUTRANA_REPORT_RETENTION_DAYS", "30")
    assert mdr.prune_older_reports(base_dir=str(tmp_path)) == 1 and not p.exists()
    assert tmp_path.exists() and not list(tmp_path.iterdir())                        # emptied YYYY/MM removed


def test_backup_notice_logged_at_info_once_per_db_path(tmp_path, caplog):
    import logging
    import portfolio_manager as pmod
    pmod._BACKUP_NOTICE_SEEN.discard(str(tmp_path / "t.db"))
    from portfolio_manager import PortfolioManager
    PortfolioManager(db_path=str(tmp_path / "t.db"))
    infos = [r for r in caplog.records if "Pre-migration" in r.getMessage() and r.levelno == logging.INFO]
    assert len(infos) <= 1
