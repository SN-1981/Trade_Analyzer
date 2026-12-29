import report_priority_layer as rpl


def test_partial_exit_is_not_full_exit():
    assert rpl._category("PARTIALLY_EXIT") == "PARTIAL"
    assert rpl._category("EXIT") == "EXIT"
    assert rpl._category("PARTIALLY_ACCUMULATE") == "HOLD"
