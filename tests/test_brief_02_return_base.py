import report_priority_layer as rpl


def test_closed_legs_do_not_lift_return():
    hist = {}
    a = dict(ot=["", "", "", "480000"], dt=("2026-12-29", 570), cap=2255633.0, net=66477.0, roi=2.95)
    rpl._apply_day_margin(hist, a)
    b = dict(ot=["", "", "", "0"], dt=("2026-12-29", 960), cap=1775633.0, net=62576.0, roi=3.52)
    rpl._apply_day_margin(hist, b)
    assert b["cap"] == 2255633.0 and round(b["roi"], 2) == 2.77
