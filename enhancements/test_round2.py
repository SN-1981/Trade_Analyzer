"""Round 2 improvements: email size budget, first-failure alerts, live-only dashboard. Hermetic, synthetic data only."""
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import mobile_desktop_runner as mdr  # noqa: E402
from report_html_renderer_v2 import EMAIL_BODY_MAX_BYTES_DEFAULT, fit_email_body  # noqa: E402


def _body(n_sections, section_kb=20):
    head = '<html><body><div id="priority">PRIORITY-LAYER</div>'
    secs = "".join(f"<details><summary>S{i}</summary>{'x' * (section_kb * 1024)}<details><summary>inner</summary>i</details></details>" for i in range(n_sections))
    return head + secs + '<div id="footer">FOOTER</div></body></html>'


def test_small_body_is_unchanged():
    html = _body(2, 5)
    assert fit_email_body(html) == html


def test_oversized_body_drops_trailing_sections_but_keeps_priority_layer_and_footer():
    html = _body(8, 20)  # about 160 KB
    assert len(html.encode()) > 102_000
    out = fit_email_body(html)
    assert len(out.encode("utf-8")) <= EMAIL_BODY_MAX_BYTES_DEFAULT
    assert "PRIORITY-LAYER" in out and "FOOTER" in out
    assert "S0" in out and "S7" not in out          # earliest sections kept, latest dropped
    assert "left out of this email body" in out and "attached" in out
    assert len(re.findall(r"<details\b", out, re.I)) == len(re.findall(r"</details>", out, re.I))  # balanced markup


def test_budget_can_be_overridden_and_disabled(monkeypatch):
    html = _body(4, 20)
    assert len(fit_email_body(html, max_bytes=50_000).encode()) <= 50_000
    assert fit_email_body(html, max_bytes=0) == html
    monkeypatch.setenv("SUTRANA_EMAIL_BODY_MAX_BYTES", "60000")
    assert len(fit_email_body(html).encode()) <= 60_000
    monkeypatch.setenv("SUTRANA_EMAIL_BODY_MAX_BYTES", "not-a-number")
    assert len(fit_email_body(html).encode()) <= EMAIL_BODY_MAX_BYTES_DEFAULT or len(html.encode()) <= EMAIL_BODY_MAX_BYTES_DEFAULT


def test_body_without_sections_is_returned_as_is():
    html = "<html><body>" + "y" * 150_000 + "</body></html>"
    assert fit_email_body(html) == html


@pytest.mark.parametrize("tag,failures,expected", [
    ("09:20 AM", 1, True), ("03:30 PM", 1, True), ("04:30 PM", 1, True), ("08:45 PM", 1, True),
    ("10:15 AM", 1, False), ("10:15 AM", 2, True), ("11:30 AM", 3, True)])
def test_first_failure_alert_rule(tag, failures, expected):
    assert mdr._should_alert_failure(tag, failures) is expected


def test_failure_alert_tags_exist_in_the_timetable():
    tags = {t for _, _, t in mdr.MASTER_TIMETABLE}
    assert mdr.FIRST_FAILURE_ALERT_TAGS <= tags


DASH = (ROOT / "webapp_dashboard.html").read_text(encoding="utf-8")


def test_dashboard_embeds_no_sample_positions():
    for marker in ("TRENT (Realized)", "DIXON", "Nifty 25,550 CE", "Bank Nifty 61,800 CE", "intervalsData = {\n      1:"):
        assert marker not in DASH, f"embedded sample data found: {marker}"
    assert "Swings Net +₹41,460" not in DASH


def test_dashboard_escapes_data_and_clears_on_empty_lists():
    assert "const esc = " in DASH
    assert "esc(o.name)" in DASH and "esc(s.ticker)" in DASH and "esc(h.ticker)" in DASH
    for key in ("options_legs", "swing_assets", "heavyweights"):
        assert f"Array.isArray(data.{key}) && data.{key}.length > 0" not in DASH  # an empty list from the engine must clear the table


def test_dashboard_has_no_hard_coded_tax_rates_or_invented_defaults():
    assert "0.312" not in DASH and "0.208" not in DASH
    for invented in ("|| 60000", "|| 75)", "|| 100000", "* 1.18"):
        assert invented not in DASH
    assert "CLEAR (Zero Structural Safe Floor Breaches)" not in DASH  # probation status is computed from live rows
