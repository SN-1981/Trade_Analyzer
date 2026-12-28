"""ENH-20: current_interval.json stays small (no snapshot chain, compact JSON).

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
import state_io  # noqa: E402


# ----------------------------------------------------------------- ENH-20
def _import_phase():
    import mobile_desktop_runner  # noqa: F401  (resolves the facade import cycle first)
    from mdr_phases import phase_render_and_dispatch as m
    return m


def test_snapshot_for_embedding_strips_nested_prev_and_does_not_mutate():
    m = _import_phase()
    prev = {"nifty_spot": 100.0, "prev_kpis": {"nifty_spot": 90.0, "prev_kpis": {"x": 1}}}
    out = m._snapshot_for_embedding(prev)
    assert out == {"nifty_spot": 100.0}
    assert "prev_kpis" in prev  # input untouched
    assert m._snapshot_for_embedding(None) is None
    assert m._snapshot_for_embedding({}) is None
    assert m._snapshot_for_embedding([1, 2]) is None


def test_chain_depth_and_size_are_bounded_over_many_intervals(tmp_path):
    """Simulates 120 intervals through the same read-strip-embed-write cycle the phase uses."""
    m = _import_phase()
    path = str(tmp_path / "current_interval.json")
    sizes = []
    for i in range(120):
        cur = {"nifty_spot": 25000.0 + i, "options_net": float(i), "blob": ["x" * 40] * 200}
        try:
            with open(path, encoding="utf-8") as f:
                prev_raw = json.load(f)
        except (OSError, ValueError):
            prev_raw = None
        prev = m._snapshot_for_embedding(prev_raw)
        if prev:
            cur.setdefault("prev_kpis", prev)
        assert state_io.atomic_write_json(path, cur, indent=None)
        sizes.append(os.path.getsize(path))
    doc = json.load(open(path, encoding="utf-8"))
    assert "prev_kpis" not in doc["prev_kpis"]                      # depth never exceeds 1
    assert doc["prev_kpis"]["nifty_spot"] == 25000.0 + 118            # consumers still get the scalar
    assert sizes[-1] <= sizes[2] * 1.05                               # no growth with age


def test_rendered_report_is_identical_with_nested_or_depth1_prev_kpis():
    """ENH-20 acceptance 3 (golden): the delta cards must not change when the chain is cut."""
    import mobile_desktop_runner as mdr
    md = (Path(__file__).resolve().parent / "fixtures" / "synthetic" / "interval_0930.md").read_text(encoding="utf-8")
    base = {"nifty_spot": 25100.0, "options_net": 1200.0, "swings_net": 300.0, "heavyweights_net": -50.0,
            "session_date": "14-December-2026"}
    prev = {"nifty_spot": 25000.0, "options_net": 1000.0, "swings_net": 250.0, "heavyweights_net": -80.0,
            "session_date": "14-December-2026"}
    deep = dict(prev, prev_kpis={"nifty_spot": 1.0, "prev_kpis": {"nifty_spot": 2.0}})

    def render(pk):
        k = dict(base)
        k["prev_kpis"] = pk
        return mdr.convert_report_markdown_to_html(md, filename_hint="t", kpis=k)

    assert render(deep) == render(prev)          # chain cut: identical output
    assert render(prev) != render(None)          # sensitivity: the test would notice lost deltas




def test_atomic_write_json_compact_vs_default(tmp_path):
    data = {"a": [1, 2, 3], "b": {"c": "d"}}
    pretty, compact = tmp_path / "p.json", tmp_path / "c.json"
    assert state_io.atomic_write_json(str(pretty), data)
    assert state_io.atomic_write_json(str(compact), data, indent=None)
    assert "\n" in pretty.read_text() and "\n" not in compact.read_text()
    assert json.loads(pretty.read_text()) == json.loads(compact.read_text()) == data
    assert compact.stat().st_size < pretty.stat().st_size
