"""SA-12: ONE option-harvest decay threshold (OPTION_HARVEST_DECAY_PCT=50,
the execution rule) shared by the feedback directives, the runner's
symmetric profit-harvest, and the paper-book close -- replacing the
75%/30% directive tiers that disagreed with the 50% booking rule.
Asymmetric roll-up/down keeps its own 70% threshold by design."""
import os
import tempfile
import unittest

from interval_feedback_loop import (
    OPTION_ASYMMETRIC_ROLL_DECAY_PCT,
    OPTION_HARVEST_DECAY_PCT,
    InterIntervalFeedbackLoop,
)


def _leg(name, underlying, strike, opt_type, entry, curr):
    return {"name": name, "underlying": underlying, "strike_price": strike,
            "option_type": opt_type, "entry_prem": entry, "curr_prem": curr}


class TestSA12Constants(unittest.TestCase):
    def test_values(self):
        self.assertEqual(OPTION_HARVEST_DECAY_PCT, 50.0)          # execution rule
        self.assertEqual(OPTION_ASYMMETRIC_ROLL_DECAY_PCT, 70.0)  # distinct action

    def test_source_has_no_stale_tier_literals(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        fb = open(os.path.join(root, "interval_feedback_loop.py"), encoding="utf-8").read()
        self.assertNotIn("entry_p * 0.25", fb)   # old >=75% decay tier
        self.assertNotIn("entry_p * 0.70", fb)   # old >=30% decay tier
        self.assertNotIn("entry_p * 0.30", fb)   # old asymmetric literal
        runner = open(os.path.join(root, "mobile_desktop_runner.py"), encoding="utf-8").read()
        self.assertIn("OPTION_HARVEST_DECAY_PCT", runner)
        pm = open(os.path.join(root, "portfolio_manager.py"), encoding="utf-8").read()
        self.assertIn("OPTION_HARVEST_DECAY_PCT", pm)
        self.assertNotIn("new_p <= ep * 0.50", pm)


class TestSA12FeedbackDirectives(unittest.TestCase):
    def _directives(self, legs, regime=None):
        comp = {"regime": regime, "composite_score": 60.0 if regime else 0.0,
                "components": {"call_unwinding": False, "put_support_building": True}} if regime else None
        out, _ = InterIntervalFeedbackLoop._evaluate_leg_risk_directives(legs, 25514.0, 64000.0, None)
        if comp:
            out += InterIntervalFeedbackLoop._evaluate_regime_directives(comp, legs, 25514.0, 64000.0)
        return out

    def test_harvest_fires_at_exactly_50pct_decay(self):
        legs = [_leg("Nifty 25,250 PE", "NIFTY", 25250.0, "PE", 100.0, 50.0)]
        d = [x for x in self._directives(legs) if x["type"] == "HARVEST_PROFIT_AND_ROLL"]
        self.assertEqual(len(d), 1)
        self.assertIn("50.0% decay captured", d[0]["reason"])

    def test_harvest_silent_below_50pct_decay(self):
        # 40% decay: old tier-2 told the operator to harvest; execution never
        # booked it. Unified rule: no directive (matches booking).
        legs = [_leg("Nifty 25,250 PE", "NIFTY", 25250.0, "PE", 100.0, 60.0)]
        d = [x for x in self._directives(legs) if x["type"] == "HARVEST_PROFIT_AND_ROLL"]
        self.assertEqual(d, [])

    def test_harvest_fires_above_50pct_decay(self):
        legs = [_leg("Nifty 25,250 PE", "NIFTY", 25250.0, "PE", 100.0, 20.0)]
        d = [x for x in self._directives(legs) if x["type"] == "HARVEST_PROFIT_AND_ROLL"]
        self.assertEqual(len(d), 1)

    def test_asymmetric_put_rollup_uses_its_own_70pct(self):
        # Bearish-pressure regime (STRONG_BULLISH here fires CALL defense;
        # use the put side under STRONG_BULLISH_EXPANSION): PE at 70% decay
        # (curr <= 0.30*entry) -> asymmetric roll-up; at 60% decay -> nothing.
        legs70 = [_leg("Nifty 25,250 PE", "NIFTY", 25250.0, "PE", 100.0, 30.0)]
        d = self._directives(legs70, regime="STRONG_BULLISH_EXPANSION")
        asym = [x for x in d if x["type"] == "ASYMMETRIC_PUT_ROLL_UP"]
        self.assertEqual(len(asym), 1)
        legs60 = [_leg("Nifty 25,250 PE", "NIFTY", 25250.0, "PE", 100.0, 40.0)]
        d2 = self._directives(legs60, regime="STRONG_BULLISH_EXPANSION")
        self.assertEqual([x for x in d2 if x["type"] == "ASYMMETRIC_PUT_ROLL_UP"], [])


class TestSA12PaperBook(unittest.TestCase):
    def test_paper_close_at_shared_threshold(self):
        from portfolio_manager import PortfolioManager
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            pm = PortfolioManager(db_path=os.path.join(td, "sa12.db"))
            pm.open_paper_horizon_strangle(
                underlying="NIFTY", horizon_tag="W1", expiry_date="2026-12-22",
                ce_strike=26000.0, ce_prem=100.0, pe_strike=25250.0, pe_prem=100.0,
                ce_inst="NFO:A", pe_inst="NFO:B", now_str="2026-12-15 09:15:00",
            )
            # CE at 49% decay (51.0) stays open; PE at 50% decay (50.0) closes.
            closed = pm.mark_and_manage_paper_horizon_legs(
                quotes_by_inst={"NFO:A": 51.0, "NFO:B": 50.0}, now_str="2026-12-15 13:00:00")
            self.assertEqual(len(closed), 1)
            self.assertEqual(closed[0]["exit_reason"], "HARVEST_50_DECAY")
            self.assertIn("PE", closed[0]["name"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
