import report_priority_layer as rpl


def test_market_strip_shows_both_indices():
    D = dict(opt=[], vix=13.06, date="d", time="04:30 PM", nifty=(0, 0), bank=(0, 0))
    out = rpl._sec_market(D, {"nifty_spot": 25274.85, "banknifty_spot": 62849.75,
                              "banknifty_change": "-542.00 pts (-0.86%) vs Prev Close"})
    assert "25,274.85" in out and "62,849.75" in out and "▼ 542.00" in out


def test_alert_age():
    hist, D = {}, dict(dt=("2026-12-29", 550), mn=550, time="09:10 AM")
    assert rpl._first_flagged(hist, D, "Sell all|X") == ""
    D.update(mn=570, time="09:30 AM")
    assert rpl._first_flagged(hist, D, "Sell all|X") == "09:10 AM"
