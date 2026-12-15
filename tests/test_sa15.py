"""SA-15: typed ViewModel (report_view_model) from interval JSON. Hermetic."""
import unittest

from report_priority_layer import render_priority_layer
from report_view_model import build_view_model


def _kpis():
    return {
        "timestamp": "11:30 AM", "session_date": "Wednesday, 09-December-2026",
        "interval_num": 10, "push_alert": "ACTION: HARVEST 50% SWG0 | [11:30 AM]",
        "nifty_spot": 25987.35, "nifty_change": 0.20,
        "banknifty_spot": 64416.55, "banknifty_change": 0.41,
        "portfolio_total_net": 34033.60, "portfolio_total_capital": 800000.0,
        "heavyweights_net": 23760.0, "heavyweights_gross": 30000.0,
        "heavyweights_tax": 6240.0, "heavyweights_capital": 300000.0, "heavyweights_roi": 7.92,
        "swings_net": 7920.0, "swings_gross": 10000.0, "swings_tax": 2080.0,
        "swings_capital": 200000.0, "swings_roi": 3.96,
        "options_net": 2353.60, "options_gross": 3430.0, "options_tax": 1076.40,
        "options_legs": [
            {"name": "Nifty 25,400 PE", "underlying": "NIFTY", "expiry_date": "2026-12-15",
             "strike_price": 25400.0, "option_type": "PE", "entry_prem": 109.05,
             "prev_prem": 100.0, "curr_prem": 100.0, "lot_qty": 65,
             "min_margin_inr": 150000.0, "status": "ACTIVE",
             "entered_at": "2026-12-09 09:22:14", "instrument_id": "NFO:NIFTY26D1525400PE"},
        ],
        "options_greeks": {
            "notional_delta_inr": 120000.0, "total_theta_daily_inr": 3100.0,
            "legs": [
                {"name": "Nifty 25,400 PE", "expiry_date": "2026-12-15", "strike": 25400.0,
                 "spot_ref": 25987.35, "iv_pct": 14.2, "breakeven_distance_pts": 587.0,
                 "prob_itm_expiry": 0.12, "prob_touch": 0.24, "contract_delta": -0.18,
                 "contract_gamma": 0.0004, "contract_theta_daily": 12.5,
                 "contract_vega_1pct": 8.0, "risk_badge": "🟢 SAFE"},
            ],
        },
        "heavyweights": [
            {"ticker": "PILL0", "asset_type": "HEAVYWEIGHT", "callout_date": "2026-11-01",
             "days_active": 20, "callout_price": 100.0, "entry_price": 100.0,
             "current_spot": 110.0, "capital_inr": 100000.0, "safe_floor": 95.0,
             "status": "INTACT"},
        ],
        "swing_assets": [
            {"ticker": "SWG0", "asset_type": "SWING", "callout_date": "2026-11-20",
             "days_active": 10, "entry_price": 1000.0, "current_spot": 1050.0,
             "capital_inr": 100000.0, "target_price": 1180.0, "safe_floor": 950.0,
             "status": "ACTIVE"},
        ],
        "stock_decisions": [
            {"ticker": "SWG0", "asset_type": "SWING", "current_spot": 1050.0,
             "cushion_pct": 8.0, "target_progress_pct": 72.0, "composite_score": 40.0,
             "action_directive": "PARTIALLY_EXIT", "rationale": "target",
             "risk_bucket": "CONSERVATIVE"},
        ],
        "inter_interval_feedback": {
            "composite_regime": {"composite_score": 25.0, "regime": "MILD_BULLISH_BIAS"},
            "options_directives": [
                {"leg": "Nifty 25,400 PE", "type": "HARVEST_PROFIT_AND_ROLL",
                 "severity": "OPPORTUNITY", "reason": "decay",
                 "recommendation": "BOOK REALIZED PROFIT. Roll to NIFTY 25,750 PE."},
            ],
        },
        "volatility_context": {"vix_iv_percentile": 42.0, "expected_move_pts": 410.0, "india_vix": 14.25},
        "macro_vix_regime": {"india_vix": 14.25, "vix_percentile": 42.0},
        "paper_horizon_book": [
            {"name": "[PAPER W1] Nifty 25,400 PE (2026-12-15)", "horizon_tag": "W1",
             "execution_mode": "PAPER", "expiry_date": "2026-12-15", "lot_qty": 65,
             "entry_prem": 109.05, "curr_prem": 100.0, "exit_reason": ""},
        ],
        "realized_options_trades": [
            {"leg_name": "Bank Nifty 63,000 PE", "expiry_date": "2026-12-29", "lot_qty": 30,
             "entry_prem": 573.45, "exit_prem": 458.45, "gross_pnl": 3450.0,
             "fno_tax": 1076.40, "net_pnl": 2373.60, "close_reason": "ROLLED_CLOSED",
             "closed_at": "2026-12-09 09:22:14"},
        ],
    }


MD = (
    "# 11:30 AM: Interval #10 / 40 Operational Audit\n\n"
    "**Trading Session Date:** Wednesday, 09-December-2026\n\n"
    "### MARKET RADAR\n"
    "Nifty 50 Cash Spot (11:30 AM): ₹25,987.35 | vs Prev Close: +52.00 pts (+0.20%)\n"
    "Bank Nifty Cash Spot (11:30 AM): ₹64,416.55 | vs Prev Close: +260.00 pts (+0.41%)\n"
)


class TestViewModelBuild(unittest.TestCase):
    def test_recognisable_payload_builds(self):
        vm = build_view_model(_kpis())
        self.assertIsNotNone(vm)
        self.assertEqual(vm["opt"][0][0], "Nifty 25,400 PE")
        self.assertEqual(vm["opt"][0][5], "₹109.05 → ₹100.00")
        self.assertEqual(vm["pill"][0][0], "PILL0")
        self.assertEqual(vm["swg"][0][0], "SWG0")
        self.assertEqual(vm["mat"]["SWG0"][8], "CONSERVATIVE")
        self.assertEqual(vm["dirs"][0][1], "HARVEST_PROFIT_AND_ROLL")
        self.assertEqual(vm["closed"][0][0], "Bank Nifty 63,000 PE")
        self.assertEqual(vm["greek"]["Nifty 25,400 PE"][3], "14.2%")

    def test_unrecognisable_returns_none(self):
        self.assertIsNone(build_view_model(None))
        self.assertIsNone(build_view_model({}))
        self.assertIsNone(build_view_model({"foo": 1}))
        self.assertIsNone(build_view_model("nope"))

    def test_never_raises_on_garbage_fields(self):
        bad = {"options_legs": [{"name": None, "entry_prem": "junk"}],
               "heavyweights": [None, {"ticker": "X"}], "swing_assets": "nope",
               "options_greeks": {"legs": [None, {"name": "A"}]}}
        vm = build_view_model(bad)  # must not raise
        self.assertIsNotNone(vm)


class TestViewModelPriorityLayer(unittest.TestCase):
    def test_vm_renders_without_markdown_tables(self):
        out = render_priority_layer(MD, _kpis(), title="11:30 AM: Interval #10 / 40 x",
                                    session_date="Wednesday, 09-December-2026",
                                    push_text="x")
        self.assertIn("Nifty 25,400 PE", out)
        self.assertIn("PILL0", out)
        self.assertIn("SWG0", out)
        self.assertIn("Bank Nifty 63,000 PE", out)

    def test_no_kpis_falls_back_to_markdown(self):
        self.assertEqual(render_priority_layer(MD, None, title="11:30 AM: Interval #10 / 40 x"), "")

    def test_thin_kpis_do_not_break_markdown_path(self):
        from tests.test_priority_layer import make_md
        md = make_md()
        out = render_priority_layer(md, {"nifty_spot": 25987.35},
                                    title=md.splitlines()[0][2:],
                                    session_date="Wednesday, 09-December-2026",
                                    push_text="ACTION: EXIT SWG0")
        self.assertIn("All 5 holdings", out)


if __name__ == "__main__":
    unittest.main(verbosity=2)

