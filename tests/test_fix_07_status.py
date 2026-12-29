import report_priority_layer as rpl
from exchange_specs import option_status


def test_losing_leg_is_watch():
    assert option_status(-12.0, -500, 150000) == "WATCH_DEFENSE"


def test_directive_leg_not_also_hold():
    row = ["Nifty 25,550 CE"] + [""] * 10 + ["HOLD_DECAY (Roll if Spot ≥ ₹25,425 / Δ≥0.35)"]
    d = dict(act=[], floor={}, opt=[row], paper=[], vixp=1, T="", theta=0, of=40, n=2, day=None,
             dirs=[("Nifty 25,550 CE", "ELEVATED_GAMMA_WATCH", "why", "Surveillance alert")])
    q, _ = rpl.build_actions(d, None, [])
    assert [x[1] for x in q] == ["Defend"]
