from report_view_model import build_view_model

K = {"heavyweights": [], "heavyweights_net": 34452.0, "swings_net": 33619.0, "options_net": 2013.0,
     "options_gross": 2926.0, "options_tax": 913.0, "portfolio_total_net": 70084.0,
     "portfolio_total_capital": 2255633.0}


def test_booked_loss_reaches_headline():
    vm = build_view_model(dict(K, options_combined_gross=180.0, options_combined_tax=913.0,
                               options_combined_net=-733.0, realized_fno_net=-2746.0))
    assert vm["fno"] == -733.0
    assert round(vm["net"]) == 67338


def test_old_json_still_renders_without_zero_closed_totals():
    vm = build_view_model(K)
    assert vm["net"] == 70084.0 and vm["fno"] == 2013.0 and vm["ct"] == []
