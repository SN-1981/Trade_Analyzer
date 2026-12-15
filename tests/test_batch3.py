"""SA-07 (VIX minimum-sample guard) + SA-13 (Action Risk rename) + V-31 template placeholder."""
import os
import unittest

from derivatives_engine import DerivativesEngine


class TestSA07VixMinimumSample(unittest.TestCase):
    def test_below_minimum_returns_none_not_fabricated(self):
        # 19 bars: a percentile from a handful of values is noise, not signal.
        hist = [10.0 + i * 0.5 for i in range(19)]
        r = DerivativesEngine.compute_iv_rank_and_percentile(16.0, hist)
        self.assertIsNone(r["iv_percentile"])
        self.assertIsNone(r["iv_rank"])
        self.assertEqual(r["sample_size"], 19)
        self.assertEqual(r["sample_status"], "INSUFFICIENT_SAMPLE")

    def test_at_minimum_computes(self):
        hist = [10.0 + i * 0.5 for i in range(20)]  # 10.0 .. 19.5
        r = DerivativesEngine.compute_iv_rank_and_percentile(16.0, hist)
        self.assertEqual(r["sample_status"], "OK")
        self.assertEqual(r["sample_size"], 20)
        # values <= 16.0: 10.0,10.5,...,16.0 -> 13 of 20 = 65.0%
        self.assertAlmostEqual(r["iv_percentile"], 65.0)

    def test_nonpositive_and_none_filtered_before_counting(self):
        hist = [10.0 + i * 0.5 for i in range(19)] + [0.0, -3.0, None]
        r = DerivativesEngine.compute_iv_rank_and_percentile(16.0, hist)
        self.assertEqual(r["sample_size"], 19)
        self.assertIsNone(r["iv_percentile"])

    def test_no_current_value_status(self):
        r = DerivativesEngine.compute_iv_rank_and_percentile(None, [10.0] * 30)
        self.assertIsNone(r["iv_percentile"])
        self.assertEqual(r["sample_status"], "NO_CURRENT_VALUE")

    def test_volatility_context_labels_gate(self):
        small = DerivativesEngine.compute_volatility_context(
            india_vix=15.0, vix_history=[10.0 + i * 0.5 for i in range(5)])
        self.assertIsNone(small["vix_iv_percentile"])
        self.assertEqual(small["vix_sample_status"], "INSUFFICIENT_SAMPLE")
        self.assertFalse(small["vix_percentile_validated"])

        big = DerivativesEngine.compute_volatility_context(
            india_vix=16.0, vix_history=[10.0 + i * 0.5 for i in range(25)])
        self.assertEqual(big["vix_sample_status"], "OK")
        self.assertTrue(big["vix_percentile_validated"])
        self.assertIsNotNone(big["vix_iv_percentile"])

    def test_macro_regime_fallback_is_marked_unvalidated_below_minimum(self):
        reg = DerivativesEngine.evaluate_macro_regime(
            india_vix=19.0, vix_history=[10.0 + i * 0.5 for i in range(10)])
        self.assertEqual(reg["regime_basis"], "STATIC_FALLBACK")
        self.assertFalse(reg["percentile_validated"])
        self.assertEqual(reg["sample_status"], "INSUFFICIENT_SAMPLE")
        self.assertEqual(reg["sample_size"], 10)
        # Level-only fallback still yields a regime (behaviour preserved).
        self.assertIn(reg["vix_regime"], (
            "EXTREME_VOLATILITY_EXPANSION", "ELEVATED_VEGA_EXPANSION",
            "LOW_VOLATILITY_COMPRESSION", "NORMAL_VOLATILITY_EQUILIBRIUM"))

    def test_macro_regime_above_minimum_validates(self):
        reg = DerivativesEngine.evaluate_macro_regime(
            india_vix=19.0, vix_history=[10.0 + i * 0.5 for i in range(25)])
        self.assertEqual(reg["regime_basis"], "VIX_PERCENTILE_252D")
        self.assertTrue(reg["percentile_validated"])
        self.assertEqual(reg["sample_status"], "OK")


class TestSA13ActionRiskLabel(unittest.TestCase):
    def test_decisions_table_header_is_action_risk(self):
        from stock_action_engine import StockActionEngine
        md = StockActionEngine.render_markdown_decisions_table([{
            "ticker": "RELIANCE", "asset_type": "HEAVYWEIGHT", "current_spot": 2500.0,
            "cushion_pct": 8.0, "target_progress_pct": 10.0, "composite_score": 40.0,
            "action_directive": "PARTIALLY_ACCUMULATE",
            "rationale": "Institutional Accumulation: Score +40.0/100",
        }])
        self.assertIn("Action Risk", md)
        self.assertNotIn("Risk Bucket", md)
        # value semantics unchanged: accumulate -> AGGRESSIVE action risk
        self.assertIn("AGGRESSIVE", md)


class TestV31TemplatePlaceholder(unittest.TestCase):
    def test_template_has_no_real_email(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        txt = open(os.path.join(root, "env_config_template.txt"), encoding="utf-8").read()
        self.assertIn("TARGET_EMAIL=you@example.com", txt)
        self.assertNotIn("@gmail.com", txt.split("TARGET_EMAIL=")[-1].splitlines()[0])


if __name__ == "__main__":
    unittest.main(verbosity=2)
