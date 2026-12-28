"""Post-close hook: archive by default, prune only when enabled, LEARNING_STATE line.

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


def test_post_close_housekeeping_archives_by_default_and_prunes_only_when_enabled(monkeypatch):
    import mobile_desktop_runner as mdr
    from mdr_phases import phase_execute_and_render as ph
    fake = MagicMock()
    fake.archive_stock_decision_matrix.return_value = {"archived": 3, "last_id": 3, "files": []}
    monkeypatch.setattr(mdr, "portfolio", fake)
    monkeypatch.setattr(sys, "argv", ["runner"])
    monkeypatch.delenv("SUTRANA_DECISION_PRUNE_ENABLED", raising=False)
    ph._post_close_housekeeping("10:00 AM")                       # wrong slot: nothing happens
    assert fake.archive_stock_decision_matrix.call_count == 0 and fake.prune_stock_decision_matrix.call_count == 0
    ph._post_close_housekeeping("08:45 PM")                       # default: archive only, NEVER prune
    assert fake.archive_stock_decision_matrix.call_count == 1 and fake.prune_stock_decision_matrix.call_count == 0
    monkeypatch.setenv("SUTRANA_DECISION_PRUNE_ENABLED", "true")  # explicit opt-in
    ph._post_close_housekeeping("08:45 PM")
    assert fake.prune_stock_decision_matrix.call_count == 1
    monkeypatch.setattr(sys, "argv", ["runner", "--test"])        # never under --test
    ph._post_close_housekeeping("08:45 PM")
    assert fake.archive_stock_decision_matrix.call_count == 1 and fake.prune_stock_decision_matrix.call_count == 1
    fake.archive_stock_decision_matrix.side_effect = RuntimeError("boom")
    fake.prune_stock_decision_matrix.side_effect = RuntimeError("boom")
    monkeypatch.setattr(sys, "argv", ["runner"])
    ph._post_close_housekeeping("08:45 PM")                       # must not raise




def test_post_close_housekeeping_logs_the_learning_state_line(tmp_path, monkeypatch):
    import mobile_desktop_runner as mdr
    from mdr_phases import phase_execute_and_render as ph
    from portfolio_manager import PortfolioManager
    pm = PortfolioManager(db_path=str(tmp_path / "t.db"))
    calls = []
    monkeypatch.setattr(mdr, "portfolio", pm)
    monkeypatch.setattr(mdr, "log_telemetry", lambda cat, msg, **k: calls.append((cat, msg)))
    monkeypatch.setattr(sys, "argv", ["runner"])
    monkeypatch.delenv("SUTRANA_DECISION_PRUNE_ENABLED", raising=False)
    ph._post_close_housekeeping("08:45 PM")
    cats = [c for c, _ in calls]
    assert {"DB_ARCHIVE", "OUTCOMES_SCORED", "LEARNING_STATE"} <= set(cats) and "DB_RETENTION" not in cats
    line = dict(calls)["LEARNING_STATE"]
    assert "bias_gate=closed(0/30)" in line and "outcomes_scored_h3=0" in line
