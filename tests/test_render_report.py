"""Smoke tests for the new report-samples renderer (`docs/report-samples/render_report.py`).

Covers `parse()`, `track()`, `build()`, `render()`, and end-to-end generation of
the three sample report titles using real Dec 9 interval HTML inputs.
"""
import importlib.util
import os
import tempfile
from pathlib import Path

import pytest


def _load_render_module():
    here = Path(__file__).resolve().parent.parent
    path = here / "docs" / "report-samples" / "render_report.py"
    spec = importlib.util.spec_from_file_location("sutrana_render_report", str(path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _inputs(day: str):
    base = Path("c:/Users/sunil/OneDrive/trade-analysis/latest")
    d = base / "reports" / "2026" / "12" / day
    return sorted(d.glob("interval_*.html"))


def test_render_module_loads():
    mod = _load_render_module()
    assert hasattr(mod, "parse")
    assert hasattr(mod, "build")
    assert hasattr(mod, "render")
    assert hasattr(mod, "track")


def test_parse_keys_and_values():
    mod = _load_render_module()
    D = mod.parse("c:/Users/sunil/OneDrive/trade-analysis/latest/reports/2026/12/09122026/interval_0920.html")
    assert D["time"] == "09:20 AM"
    assert D["n"] == 2
    assert D["of"] == 25
    assert "EXIT ICICIBANK" in D["flash"]
    assert D["bank"][0] > 0
    assert D["nifty"][0] > 0
    assert isinstance(D["opt"], list)
    assert isinstance(D["dirs"], list)


def test_track_and_build():
    mod = _load_render_module()
    files = [
        "c:/Users/sunil/OneDrive/trade-analysis/latest/reports/2026/12/09122026/interval_0920.html",
        "c:/Users/sunil/OneDrive/trade-analysis/latest/reports/2026/12/09122026/interval_0930.html",
    ]
    Ds = [mod.parse(f) for f in files]
    for D in Ds:
        mod.track(D)
    H = mod.holdings(Ds[-1])
    Q, F = mod.build(Ds[-1], None, H)
    assert isinstance(Q, list)
    assert isinstance(F, list)
    # At least one holding/options group exists
    assert len(Ds[-1]["opt"]) > 0 or len(Ds[-1]["pill"]) > 0


def test_render_generates_html_for_opening_live_close():
    mod = _load_render_module()
    files = [
        "c:/Users/sunil/OneDrive/trade-analysis/latest/reports/2026/12/09122026/interval_0915.html",
        "c:/Users/sunil/OneDrive/trade-analysis/latest/reports/2026/12/09122026/interval_0920.html",
        "c:/Users/sunil/OneDrive/trade-analysis/latest/reports/2026/12/09122026/interval_0930.html",
    ]
    missing = [f for f in files if not os.path.exists(f)]
    if missing:
        pytest.skip(f"interval inputs not present: {missing}")
    Ds = [mod.parse(f) for f in files]
    for D in Ds:
        mod.track(D)
    out = os.path.join(tempfile.mkdtemp(prefix="render_report_test_"), "report_@.html")
    results = []
    for i, D in enumerate(Ds):
        if i >= 1:
            msg = mod.render(D, Ds[i - 1], out.replace("@", f"{i}"))
            results.append(msg)
    assert len(results) == 2
    html = open(out.replace("@", "1"), encoding="utf-8").read()
    assert "report" in html.lower() or "Live report" in html or "Opening report" in html
    assert "<html" in html.lower()
    assert "Data Flags" not in html  # no data-flag header in this renderer (it uses v-chip)


def test_sample_files_exist_with_expected_sizes():
    base = Path("c:/Users/sunil/OneDrive/trade-analysis/latest/docs/report-samples")
    expected = {
        "report_0920_opening.html": 82737,
        "report_0930_live.html": 80276,
        "report_1545_close.html": 80070,
    }
    for name, size in expected.items():
        p = base / name
        assert p.exists(), f"sample missing: {name}"
        assert p.stat().st_size == size, f"{name}: expected {size}, got {p.stat().st_size}"
