import report_priority_layer as rpl


def test_losses_are_shown():
    out = rpl._ledger_line({"realized_mtd_net": -44344.0, "realized_cumulative_net": -39141.0})
    assert "44,344" in out and "39,141" in out
    assert rpl._ledger_line({}) == ""
