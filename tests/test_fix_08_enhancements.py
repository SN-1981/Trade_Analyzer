from datetime import date

import report_priority_layer as rpl


def _d(mn):
    return {"mn": mn, "day": date(2026, 12, 28), "opt": [["Nifty 25,550 CE", "29-Dec-2026"]]}


def test_banner():
    assert "Pre-open" in rpl._timing_notes(_d(9 * 60 + 2))[0]
    assert "Market closed" in rpl._timing_notes(_d(16 * 60))[0]
    assert rpl._timing_notes(_d(11 * 60)) == ["1 open option leg expires tomorrow (29-Dec-2026)."]
