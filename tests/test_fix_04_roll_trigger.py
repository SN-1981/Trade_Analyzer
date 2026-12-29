import report_view_model as vm
from exchange_specs import roll_trigger_level


def test_levels():
    assert roll_trigger_level("Nifty 25,550 CE", 25550, "CE") == 25425
    assert roll_trigger_level("Bank Nifty 61,800 PE", 61800, "PE") == 62150


def test_text_uses_strike_not_spot():
    assert "₹63,750" in vm._roll_trigger_text("Bank Nifty 64,100 CE", 0, "CE")
