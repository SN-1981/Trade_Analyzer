"""Test v2 fit_email_body matches original behavior"""
import re
import sys
sys.path.insert(0, 'C:/Users/sunil/OneDrive/trade-analysis/latest')

import report_html_renderer_v2 as v2

EMAIL_BODY_MAX_BYTES_DEFAULT = v2.EMAIL_BODY_MAX_BYTES_DEFAULT
fit_email_body = v2.fit_email_body


def _body(n_sections, section_kb=20):
    head = '<html><body><div id="priority">PRIORITY-LAYER</div>'
    secs = "".join(f"<details><summary>S{i}</summary>{'x' * (section_kb * 1024)}<details><summary>inner</summary>i</details></details>" for i in range(n_sections))
    return head + secs + '<div id="footer">FOOTER</div></body></html>'


def test_small_body_is_unchanged():
    html = _body(2, 5)
    assert fit_email_body(html) == html


def test_oversized_body_drops_trailing_sections():
    html = _body(8, 20)
    assert len(html.encode()) > 102_000
    out = fit_email_body(html)
    assert len(out.encode("utf-8")) <= EMAIL_BODY_MAX_BYTES_DEFAULT
    assert "PRIORITY-LAYER" in out and "FOOTER" in out
    assert "S0" in out and "S7" not in out
    assert "left out of this email body" in out and "attached" in out
    assert len(re.findall(r"<details\b", out, re.I)) == len(re.findall(r"</details>", out, re.I))


def test_budget_can_be_overridden():
    html = _body(4, 20)
    assert len(fit_email_body(html, max_bytes=50_000).encode()) <= 50_000
    assert fit_email_body(html, max_bytes=0) == html


def test_body_without_sections_is_returned_as_is():
    html = "<html><body>" + "y" * 150_000 + "</body></html>"
    assert fit_email_body(html) == html