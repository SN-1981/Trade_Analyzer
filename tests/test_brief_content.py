import report_brief as rb
import report_priority_layer as rpl


def _kpis(severity="WARNING"):
    return {"inter_interval_feedback": {"options_directives": [{
        "leg": "Nifty 25,900 CE", "type": "PROACTIVE_CALL_DEFENSE", "severity": severity,
        "recommendation": "PROACTIVE DEFENSE: Cut/roll short Call. Do NOT wait for ITM breach."}]}}


def test_warning_directive_is_not_an_order():
    D = {"dirs": [("Nifty 25,900 CE", "PROACTIVE_CALL_DEFENSE", "why", "act")]}
    assert rb.split_advisories(D, _kpis())[0][0] == "Nifty 25,900 CE"
    assert D["dirs"] == []


def test_critical_directive_stays_an_order():
    D = {"dirs": [("Nifty 25,900 CE", "PROACTIVE_CALL_DEFENSE", "why", "act")]}
    assert rb.split_advisories(D, _kpis("CRITICAL")) == []
    assert len(D["dirs"]) == 1


def test_watch_badge_is_not_defend():
    row = ["Nifty 24,900 PE"] + [""] * 10 + ["WATCH_DEFENSE (Roll if Spot ≤ ₹25,025 / Δ≥0.35)"]
    d = dict(act=[], floor={}, opt=[row], paper=[], dirs=[], vixp=1, T="", theta=0, of=40, n=2, day=None)
    q, _ = rpl.build_actions(d, None, [])
    assert [x[1] for x in q] == ["Hold"]


def test_levels_ladder_is_ordered_high_to_low():
    row = ["Nifty 25,900 CE", "05-Jan-2027", "", "", "65", "₹20.85 → ₹19.80", "", "", "", "", "+₹48",
           "HOLD_DECAY (Roll if Spot ≥ ₹25,775 / Δ≥0.35)"]
    out = rb.levels(dict(opt=[row], x={}, nifty=(25399.55, 0), bank=(0, 0)), {})
    assert out.index("25,900") < out.index("25,775") < out.index("25,399.55")


def test_paper_card_uses_short_premium_mtm():
    out = rb.paper_book({"paper_horizon_book": [
        {"name": "Nifty 26,000 CE", "horizon_tag": "W1", "entry_prem": 100.0, "curr_prem": 60.0, "status": "PAPER_OPEN"}]})
    assert "+40.0%" in out and "PAPER OPEN" in out and "excluded from realized" in out
    assert rb.paper_book({}) == ""


def test_commentary_card_only_when_present():
    md = "# r\n\n### STRATEGIC DESK COMMENTARY (03:30 PM)\n* **Hold** <b>\n* **Model Audit:** `m1`\n"
    out = rb.commentary(md)
    assert "Desk commentary (model)" in out and "Model Audit: m1" in out and "&lt;b&gt;" in out
    assert rb.commentary("# r\n") == ""
