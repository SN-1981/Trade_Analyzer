from report_view_model import build_view_model, _f


def test_leg_tax_sums_to_book_tax():
    legs = [{"name": "Nifty 25,550 CE", "entry_prem": 20, "curr_prem": 10, "lot_qty": 65},
            {"name": "Nifty 25,150 PE", "entry_prem": 10, "curr_prem": 15, "lot_qty": 65}]
    vm = build_view_model({"heavyweights": [], "options_legs": legs, "options_tax": 100.0})
    tax = [r[9] for r in vm["opt"]]
    assert "100" in tax[0] and tax[1].endswith("0") and "100" not in tax[1]
