"""Regressions: NO_DATA technicals must not crash the HTML banner; config problems must be reported, not TypeError."""
import pytest

import config_validator
import report_html_renderer
import report_html_renderer_v2
from technical_indicators import technical_engine


@pytest.mark.parametrize("module", [report_html_renderer, report_html_renderer_v2])
def test_banner_renders_with_no_data_technicals(module):
    tech = technical_engine.evaluate_technical_direction("NIFTY 50", 24000.0, feed_stale=True)
    html = module.render_intelligence_banner({"nifty_spot": 24000.0, "technical_indicators": {"nifty": tech},
                                              "timestamp": "10:00 AM",
                                              "stock_decisions": [{"ticker": "X"}]})
    assert "RSI n/a" in html and "NO DATA (n/a)" in html


def _clear(monkeypatch):
    for key in config_validator.ConfigValidator.REQUIRED_VARS:
        if key != "LOGS_BASE_DIR":  # P11: optional, and clearing it sends telemetry to the live logs/
            monkeypatch.delenv(key, raising=False)


def test_missing_settings_raise_a_named_error(monkeypatch):
    _clear(monkeypatch)
    with pytest.raises(config_validator.ConfigValidationError, match="MAIL_SENDER"):
        config_validator.validate_config()


def test_warning_alone_does_not_stop_startup(monkeypatch):
    _clear(monkeypatch)
    for key, value in (("MAIL_SENDER", "a@example.com"), ("MAIL_PASSWORD", "x"),
                       ("TARGET_EMAIL", "b@example.com"), ("MAX_MEMORY_MB", "lots")):
        monkeypatch.setenv(key, value)
    assert config_validator.validate_config()["MAIL_SENDER"] == "a@example.com"
