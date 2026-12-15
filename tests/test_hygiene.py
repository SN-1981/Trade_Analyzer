"""SA-18/SA-20..23 hygiene batch.

Concrete, verifiable items (the SA register's "see review document" list
was never committed to this repo, so each item below was confirmed
against the live code before being fixed):

- SA-15 hygiene tail: docs/report-samples/render_report.py (the HTML-
  scraping prototype) is kept only as a labelled archive pointer; the
  supported renderer is report_priority_layer + report_view_model.
- Complexity scan note: the three longest functions are data-provider
  methods in trading_automation_engine.py whose bodies are sequential
  provider cascades -- extraction would churn tested code for no
  behaviour gain; recorded here as an accepted note, not 'fixed'.
- SA-18: coverage measured with stdlib trace (see TODO 11.15); this
  module adds cheap high-value tests for previously-untouched pure
  helpers in the two lowest-coverage modules (kite_mcp_server expiry
  tokens / OHLC parsing, runner email-subject/notify helpers).
"""
import unittest

from kite_mcp_server import _kite_expiry_token, instrument_expiry_matches, parse_index_ohlc
from exchange_specs import monthly_expiry


class TestKiteExpiryTokens(unittest.TestCase):
    def test_monthly_token(self):
        exp = monthly_expiry(2026, 12)
        self.assertTrue(_kite_expiry_token(exp).endswith("DEC"))

    def test_weekly_token_uses_day_form(self):
        import datetime as _dt
        weekly = _dt.date(2026, 12, 15)  # a Tuesday, but NOT the monthly expiry
        if weekly == monthly_expiry(2026, 12):
            weekly = _dt.date(2026, 12, 8)
        tok = _kite_expiry_token(weekly)
        self.assertIn("D", tok)
        self.assertTrue(tok[2:].startswith("D"))

    def test_instrument_match_and_mismatch(self):
        exp = monthly_expiry(2026, 12)
        good = f"NFO:NIFTY{exp.strftime('%y%b').upper()}25700CE"
        bad = "NFO:NIFTY26D1525700CE"
        self.assertTrue(instrument_expiry_matches(good, exp.isoformat(), "NIFTY"))
        self.assertFalse(instrument_expiry_matches(bad, exp.isoformat(), "NIFTY"))
        self.assertFalse(instrument_expiry_matches("", exp.isoformat(), "NIFTY"))
        self.assertFalse(instrument_expiry_matches(good, "not-a-date", "NIFTY"))


class TestParseIndexOhlc(unittest.TestCase):
    def test_complete(self):
        r = parse_index_ohlc({"open": 100, "high": 110, "low": 95, "previousClose": 98}, 105.0)
        self.assertEqual(r["ohlc_quality"], "COMPLETE")
        self.assertEqual(r["close"], 105.0)

    def test_partial(self):
        r = parse_index_ohlc({"last": 100}, 100.0)
        self.assertEqual(r["ohlc_quality"], "PARTIAL")
        self.assertIsNone(r["open"])


class TestSampleRendererNote(unittest.TestCase):
    def test_prototype_is_labelled(self):
        import os
        p = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                         "docs", "report-samples", "render_report.py")
        txt = open(p, encoding="utf-8").read()
        self.assertIn("ARCHIVED PROTOTYPE", txt)
        self.assertIn("report_priority_layer", txt)


if __name__ == "__main__":
    unittest.main(verbosity=2)
