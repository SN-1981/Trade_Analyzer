"""ENH-16 §7.1: tests for the one-minute shadow wrapper (`one_minute_report.py`).

Covers: flag-off no-op, shadow generation (attach stays off), attach gating,
first-interval (P=None), corrupt predecessor tolerance, oversize guard,
latest-file lookup, and email body-note / attachment gating.
"""
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

import pytest

# SA-04: repo-relative (was a hard-coded c:/Users/... absolute path)
BASE = Path(__file__).resolve().parent.parent
SRC_DIR = BASE / "reports" / "2026" / "12" / "09122026"
SRC_FILES = ["interval_0920.html", "interval_0930.html"]


def _seed(tmpdir: Path, files=SRC_FILES):
    for f in files:
        src = SRC_DIR / f
        if not src.exists():
            pytest.skip(f"fixture input missing: {src}")
        shutil.copy(src, tmpdir / f)
    return tmpdir


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for var in ("ENABLE_ONE_MINUTE_VIEW", "ENABLE_ONE_MINUTE_ATTACH", "ENABLE_ONE_MINUTE_PRIMARY"):
        monkeypatch.delenv(var, raising=False)
    yield


def test_flags_default_off():
    import one_minute_report as om
    assert om.one_minute_enabled() is False
    assert om.one_minute_attach_enabled() is False
    assert om.one_minute_primary_enabled() is False


def test_generate_disabled_is_noop(tmp_path):
    import one_minute_report as om
    _seed(tmp_path)
    result = om.generate_for_interval(str(tmp_path))
    assert result["ok"] is False
    assert "disabled" in result["reason"]
    assert not list(tmp_path.glob("*_one_minute.html"))


def test_shadow_generation_no_attach(tmp_path, monkeypatch):
    import one_minute_report as om
    _seed(tmp_path)
    monkeypatch.setenv("ENABLE_ONE_MINUTE_VIEW", "true")
    result = om.generate_for_interval(str(tmp_path))
    assert result["ok"] is True, result
    assert result["kind"] == "Live"
    assert result["coverage"] == 100.0
    assert result["attach"] is False  # shadow-only: never attaches
    assert result["html_path"] and os.path.exists(result["html_path"])
    assert result["html_path"].endswith("interval_0930_live_one_minute.html")
    html = Path(result["html_path"]).read_text(encoding="utf-8")
    assert "What to do" in html
    assert "Content-Security-Policy" in html
    sidecar = Path(result["sidecar_path"])
    assert sidecar.exists()
    data = json.loads(sidecar.read_text(encoding="utf-8"))
    assert data["ok"] is True and data["kind"] == "Live"


def test_attach_flag_marks_attachable(tmp_path, monkeypatch):
    import one_minute_report as om
    _seed(tmp_path)
    monkeypatch.setenv("ENABLE_ONE_MINUTE_ATTACH", "true")
    result = om.generate_for_interval(str(tmp_path))
    assert result["ok"] is True
    assert result["attach"] is True


def test_first_interval_only(tmp_path, monkeypatch):
    import one_minute_report as om
    _seed(tmp_path, files=["interval_0920.html"])
    monkeypatch.setenv("ENABLE_ONE_MINUTE_VIEW", "true")
    result = om.generate_for_interval(str(tmp_path))
    assert result["ok"] is True, result
    assert result["kind"] == "Opening"
    assert result["html_path"].endswith("interval_0920_opening_one_minute.html")


def test_corrupt_predecessor_tolerated(tmp_path, monkeypatch):
    import one_minute_report as om
    _seed(tmp_path)
    (tmp_path / "interval_0902.html").write_text("<html><body>garbage</body></html>", encoding="utf-8")
    monkeypatch.setenv("ENABLE_ONE_MINUTE_VIEW", "true")
    result = om.generate_for_interval(str(tmp_path))
    assert result["ok"] is True, result
    assert len(result["parse_errors"]) == 1


def test_missing_dir_never_raises(tmp_path):
    import one_minute_report as om
    result = om.render_latest_one_minute(str(tmp_path / "does-not-exist"))
    assert result["ok"] is False
    assert result["reason"]


def test_find_latest_one_minute(tmp_path, monkeypatch):
    import one_minute_report as om
    _seed(tmp_path)
    monkeypatch.setenv("ENABLE_ONE_MINUTE_VIEW", "true")
    om.generate_for_interval(str(tmp_path))
    found = om.find_latest_one_minute(str(tmp_path))
    assert found is not None and found.endswith("_one_minute.html")
    assert om.find_latest_one_minute(str(tmp_path / "nope")) is None


def _capture_email(monkeypatch, tmp_path):
    """Run send_milestone_report with SMTP captured; return (ok, msg, parts)."""
    import mobile_desktop_runner as mdr

    monkeypatch.setenv("TARGET_EMAIL", "you@example.com")
    monkeypatch.setenv("MAIL_SENDER", "sender@example.com")
    monkeypatch.setenv("MAIL_PASSWORD", "app-password")
    monkeypatch.setenv("SUTRANA_OUTBOX_DIR", str(tmp_path / "outbox"))

    captured = {}

    def fake_send(msg, recipients, sender, password, host, port, sleep_fn=None):
        captured["msg"] = msg
        return True

    with patch.object(mdr, "_send_mime_with_retries", side_effect=fake_send):
        ok = mdr.send_milestone_report(
            "Test Subject", "plain body", "<p>html body</p>",
            attachments=[], one_minute_attachment=str(tmp_path / "interval_0930_live_one_minute.html"),
            one_minute_primary=True,
        )
    return ok, captured.get("msg")


def _msg_text(msg):
    if msg is None:
        return ""
    chunks = []
    for part in msg.walk():
        try:
            if part.get_content_maintype() == "text":
                chunks.append(part.get_payload(decode=True).decode("utf-8", "replace"))
        except Exception:
            pass
        name = part.get_filename()
        if name:
            chunks.append(f"[ATTACH:{name}]")
    return "\n".join(chunks)


def _body_parts(msg):
    """Return (plain_text, html_text, attachment_filenames) from a captured MIME msg."""
    plain, html = "", ""
    names = []
    for part in msg.walk():
        ctype = part.get_content_type()
        if ctype == "text/plain":
            plain += part.get_payload(decode=True).decode("utf-8", "replace")
        elif ctype == "text/html":
            html += part.get_payload(decode=True).decode("utf-8", "replace")
        name = part.get_filename()
        if name:
            names.append(name)
    return plain, html, names


def test_email_primary_body_replaces_production_html(tmp_path, monkeypatch):
    """PRIMARY=true: one-minute HTML is the body; production HTML only attached;
    plain-text part keeps the full markdown report; footer points at attachments."""
    import one_minute_report as om
    _seed(tmp_path)
    monkeypatch.setenv("ENABLE_ONE_MINUTE_VIEW", "true")
    result = om.generate_for_interval(str(tmp_path))
    assert result["ok"] is True
    om_path = tmp_path / "interval_0930_live_one_minute.html"
    om_html = om_path.read_text(encoding="utf-8")
    (tmp_path / "interval_0930.md").write_text("# full production markdown", encoding="utf-8")
    (tmp_path / "interval_0930.html").write_text("<html><body>PRODUCTION-HTML-MARKER</body></html>", encoding="utf-8")

    import mobile_desktop_runner as mdr
    monkeypatch.setenv("TARGET_EMAIL", "you@example.com")
    monkeypatch.setenv("MAIL_SENDER", "sender@example.com")
    monkeypatch.setenv("MAIL_PASSWORD", "app-password")
    monkeypatch.setenv("SUTRANA_OUTBOX_DIR", str(tmp_path / "outbox"))
    captured = {}
    with patch.object(mdr, "_send_mime_with_retries", side_effect=lambda m, *a, **k: captured.update(msg=m) or True):
        ok = mdr.send_milestone_report(
            "Test Subject", "# full production markdown",
            "<html><body>PRODUCTION-HTML-MARKER</body></html>",
            attachments=[str(tmp_path / "interval_0930.md"), str(tmp_path / "interval_0930.html")],
            event_alerts=[{"severity": "CRITICAL", "title": "Stop hit", "detail": "RELIANCE"}],
            one_minute_attachment=str(om_path), one_minute_primary=True,
        )
    assert ok is True
    plain, html, names = _body_parts(captured["msg"])
    # Body is the one-minute document (its unique hero marker), not production HTML
    assert "PRODUCTION-HTML-MARKER" not in html
    assert om_html.split("<body", 1)[1].split(">", 1)[1][:60] in html or "interval_0930_live_one_minute.html" in html
    assert "One-Minute View (primary)" in html
    assert "[CRITICAL] Stop hit" in html                      # event alerts reach the body now
    assert "interval_0930.md" in html and "interval_0930.html" in html  # footer pointers
    # Plain text keeps the full report + note + alerts
    assert "# full production markdown" in plain
    assert "One-minute view: interval_0930_live_one_minute.html" in plain
    assert "[CRITICAL] Stop hit" in plain
    # Old format + one-minute both attached
    assert set(names) == {"interval_0930.md", "interval_0930.html", "interval_0930_live_one_minute.html"}


def test_email_primary_fallback_when_fragment(tmp_path, monkeypatch):
    """PRIMARY=true but file is a fragment/empty -> production body + banner, still sends."""
    import mobile_desktop_runner as mdr
    monkeypatch.setenv("TARGET_EMAIL", "you@example.com")
    monkeypatch.setenv("MAIL_SENDER", "sender@example.com")
    monkeypatch.setenv("MAIL_PASSWORD", "app-password")
    monkeypatch.setenv("SUTRANA_OUTBOX_DIR", str(tmp_path / "outbox"))
    frag = tmp_path / "interval_0930_live_one_minute.html"
    frag.write_text("<p>fragment only</p>", encoding="utf-8")
    captured = {}
    with patch.object(mdr, "_send_mime_with_retries", side_effect=lambda m, *a, **k: captured.update(msg=m) or True):
        ok = mdr.send_milestone_report(
            "Test Subject", "plain body", "<p>PRODUCTION-BODY-MARKER</p>",
            attachments=[], one_minute_attachment=str(frag), one_minute_primary=True,
        )
    assert ok is True
    plain, html, names = _body_parts(captured["msg"])
    assert "PRODUCTION-BODY-MARKER" in html
    assert "One-minute view (primary)" in html
    assert names == ["interval_0930_live_one_minute.html"]


def test_email_note_and_attachment_when_present(tmp_path, monkeypatch):
    import one_minute_report as om
    _seed(tmp_path)
    monkeypatch.setenv("ENABLE_ONE_MINUTE_VIEW", "true")
    result = om.generate_for_interval(str(tmp_path))
    assert result["ok"] is True
    ok, msg = _capture_email(monkeypatch, tmp_path)
    text = _msg_text(msg)
    assert ok is True
    assert "One-minute view: interval_0930_live_one_minute.html" in text
    assert "[ATTACH:interval_0930_live_one_minute.html]" in text
    # PRIMARY mode: one-minute document is the body, banner text lives in the footer.
    assert "One-Minute View (primary)" in text


def test_email_no_note_when_file_absent(tmp_path, monkeypatch):
    # No generation happened -> no file -> no note, no attachment, still sends.
    ok, msg = _capture_email(monkeypatch, tmp_path)
    text = _msg_text(msg)
    assert ok is True
    assert "One-minute view:" not in text
    assert "[ATTACH:" not in text


def test_dashboard_one_minute_route_and_view_param():
    dash = (BASE / "webapp_dashboard.html").read_text(encoding="utf-8")
    assert 'id="btnOneMinute"' in dash
    assert "/one_minute/latest.html" in dash
    assert "view=one-minute" in dash or "viewParam === 'one-minute'" in dash
    runner = (BASE / "mobile_desktop_runner.py").read_text(encoding="utf-8")
    assert "one_minute/latest.html" in runner
    assert "find_latest_one_minute" in runner


def test_distribute_reaches_send_milestone_report(tmp_path, monkeypatch):
    """Regression (9638413): _run_phase_distribute referenced an undefined
    `interval_kpis` name, raising NameError before any email was sent.
    This test executes the full distribute path with SMTP captured."""
    import mobile_desktop_runner as mdr

    monkeypatch.setenv("EMAIL_EVERY_INTERVAL", "true")
    monkeypatch.setattr(mdr.sys, "argv", [sys.argv[0]])
    sent = {}

    def fake_send(*args, **kwargs):
        sent["args"] = args
        sent["kwargs"] = kwargs
        return True

    with patch.object(mdr, "dispatch_native_alert", lambda *a, **k: None), \
         patch.object(mdr, "evaluate_event_alerts", return_value=[]), \
         patch.object(mdr, "send_milestone_report", side_effect=fake_send):
        mdr._run_phase_distribute(
            timestamp_str="10:00 AM",
            interval_num=5,
            nifty_spot=25943.90,
            banknifty_spot=64365.25,
            options_legs=[],
            swing_assets=[],
            heavyweights=[],
            data_source_label="KITE_REMOTE_MCP",
            current_date_str="2026-12-09",
            push_alert="NO ACTION",
            report_md="# test",
            html_content="<p>html</p>",
            out_md=str(tmp_path / "interval_1000.md"),
            out_html=str(tmp_path / "interval_1000.html"),
            latest_eval=None,
            latest_forecast=None,
            rolling_metrics=None,
            pre_market_audit=None,
            tech_bundle=None,
            stock_decisions=[],
            interval_kpis={
                "portfolio_total_net": 90861.64,
                "portfolio_total_capital": 2450783.0,
                "data_flags": [{"key": "VIX_STALE"}],
            },
        )
    assert "args" in sent, "send_milestone_report was never called (distribute aborted)"
    subject = sent["args"][0]
    assert "Net +₹90,862" in subject, subject
    assert "(+3.7%)" in subject and "%%" not in subject, subject
    assert "VIX_STALE" in subject, subject
