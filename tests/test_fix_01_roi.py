from report_view_model import build_view_model


def test_text_roi_is_parsed():
    vm = build_view_model({"heavyweights": [], "heavyweights_roi": "+3.45%", "swings_roi": "-1.20%"})
    assert vm["pt"][6] == "+3.45%"
    assert "1.20%" in vm["st"][12] and vm["st"][12] != "+1.20%"
