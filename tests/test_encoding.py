"""P3 encoding integrity: telemetry bytes, email subjects, push-alert bodies."""
import email
import email.header
import logging
import smtplib
from email.mime.multipart import MIMEMultipart

import pytest

import mobile_desktop_runner as mdr
import telemetry_files
import trading_automation_engine as tae

KPI = "Net +₹70,084 (+3.1%) on ₹22.6 L deployed — HARVEST"
BOM = b"\xef\xbb\xbf"


def _read(tmp_path):
    with open(telemetry_files.daily_path(str(tmp_path)), "rb") as f:
        return f.read()


def test_telemetry_bytes_are_utf8_with_single_bom(tmp_path):
    assert telemetry_files.write_line(KPI, base_dir=str(tmp_path))
    assert telemetry_files.write_line(KPI, base_dir=str(tmp_path))
    raw = _read(tmp_path)
    assert raw.startswith(BOM) and raw.count(BOM) == 1
    assert b"\xe2\x82\xb9" in raw and b"\xe2\x80\x94" in raw
    assert raw.decode("utf-8-sig").splitlines() == [KPI, KPI]


def test_existing_file_is_not_given_a_bom(tmp_path):
    telemetry_files.write_line("first", base_dir=str(tmp_path))
    path = telemetry_files.daily_path(str(tmp_path))
    with open(path, "wb") as f:
        f.write(b"old line\n")
    telemetry_files.write_line(KPI, base_dir=str(tmp_path))
    assert BOM not in _read(tmp_path)


def test_handler_round_trip(tmp_path, monkeypatch):
    monkeypatch.setenv("LOGS_BASE_DIR", str(tmp_path))
    record = logging.LogRecord("t", logging.INFO, __file__, 1, KPI, None, None)
    telemetry_files.DailyFileHandler().emit(record)
    assert KPI.encode("utf-8") in _read(tmp_path)


class _CaptureSMTP(smtplib.SMTP):
    sent = []

    def __init__(self, *args, **kwargs):
        super().__init__()

    def __exit__(self, *args):
        return None

    def login(self, *args, **kwargs):
        return None

    def ehlo_or_helo_if_needed(self):
        return None

    def sendmail(self, from_addr, to_addrs, msg, *args, **kwargs):
        self.sent.append(msg)
        return {}


@pytest.mark.parametrize("subject", [KPI, "Interval 3 | Nifty 25,401 | HOLD"])
def test_subject_on_the_wire(monkeypatch, tmp_path, subject):
    _CaptureSMTP.sent = []
    monkeypatch.setattr(mdr.smtplib, "SMTP_SSL", _CaptureSMTP)
    monkeypatch.setattr(mdr, "LOGS_BASE_DIR", str(tmp_path / "logs"))
    for name, value in {
        "MAIL_SENDER": "from@example.com",
        "MAIL_PASSWORD": "x",
        "TARGET_EMAIL": "to@example.com",
        "SUTRANA_OUTBOX_DIR": str(tmp_path / "outbox"),
    }.items():
        monkeypatch.setenv(name, value)
    assert mdr.send_milestone_report(subject, "body", "<html><body>body</body></html>")
    wire = _CaptureSMTP.sent[0]
    parsed = email.message_from_bytes(wire)
    decoded = str(email.header.make_header(email.header.decode_header(parsed["Subject"])))
    assert " ".join(decoded.split()) == subject
    if subject.isascii():
        assert f"Subject: {subject}".encode() in wire
    else:
        assert b"Subject: =?utf-8?" in wire


@pytest.mark.parametrize("flag, expected", [("false", "Net +₹2,013"), ("true", "Net +Rs 2,013")])
def test_push_alert_transliteration(monkeypatch, caplog, flag, expected):
    pushed = []
    monkeypatch.setenv("SUTRANA_ALERT_ASCII_RUPEE", flag)
    monkeypatch.delenv("ANDROID_ROOT", raising=False)
    monkeypatch.setattr(tae.sys, "platform", "win32")
    monkeypatch.setattr(tae, "_send_external_push", lambda title, body: pushed.append(body))
    with caplog.at_level(logging.INFO, logger="sutrana"):
        tae.dispatch_native_alert("Net +₹2,013")
    assert pushed == [expected]
    assert "Net +₹2,013" in caplog.text
