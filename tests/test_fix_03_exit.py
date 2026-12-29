import report_priority_layer as rpl


def test_exit_is_an_action():
    h = dict(t="RELIANCE", dirv="EXIT", led="INTACT", cush=-2.2, prog=0, score=-9, bucket="Safe", net=-2145)
    d = dict(act=[], floor={}, opt=[], dirs=[], paper=[], vixp=1, T="", theta=0, of=40, n=2, day=None)
    q, _ = rpl.build_actions(d, None, [h])
    assert q[0][:3] == (0, "Exit", "RELIANCE")
