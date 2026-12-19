"""Hermetic tests for report_priority_layer (ENH-19). Synthetic data only: no personal fixtures, no absolute paths."""
import json
import os
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import report_priority_layer as pl  # noqa: E402
from report_html_renderer_v2 import convert_report_markdown_to_html  # noqa: E402


def _table(header, rows):
    out = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    out += ["| " + " | ".join(r) + " |" for r in rows]
    return "\n".join(out)


def make_md(*, pillars=3, swings=2, time="09:30 AM", day="Wednesday, 09-December-2026", paper_ltp="₹41.80", interval="3 / 25"):
    pill = [[f"**PILL{i}**", "10.00%", "2026-11-01", "20", "₹100.00", "₹110.00", "+10.00%", "₹100,000", "+₹10,000.00",
             "-₹2,080.00", "+₹7,920.00", "₹95.00", "+2.00 pts", "`CORE_HOLD`"] for i in range(pillars)]
    pill.append(["TOTAL / INDEX PILLARS", "—", "—", "—", "—", "—", "+10.00%", f"₹{pillars * 100000:,}", "+₹30,000.00", "-₹6,240.00", "+₹23,760.00", "—", "—", "CORE"])
    swg = [[f"SWG{i}", "2026-11-20", "10", "₹100,000", "100", "₹1,000.00", "₹1,050.00", "₹1,180.00 (+18%)", "27.8%", "+₹5,000.00",
            "-₹1,040.00", "+₹3,960.00", "+3.96%", "`ACTIVE`"] for i in range(swings)]
    swg.append(["TOTAL / SWING EQUITIES", "—", "—", "₹200,000", "0", "—", "—", "—", "—", "+₹10,000.00", "-₹2,080.00", "+₹7,920.00", "+3.96%", "ACTIVE_SWINGS"])
    mat = [["PILL0", "HEAVYWEIGHT", "₹110.00", "+15.8%", "30.0% Met", "+61.0", "`PARTIALLY_ACCUMULATE`", "ok", "AGGRESSIVE"],
           ["SWG0", "SWING", "₹1,050.00", "+8.0%", "72.0% Met", "+40.0", "`🎯 HARVEST_50%`", "target", "CONSERVATIVE"],
           ["SWG1", "SWING", "₹1,050.00", "+2.0%", "20.0% Met", "+10.0", "`⚠️ DEFENSIVE_TRIM`", "stop near", "SAFE"]]
    opt = [["Nifty 26,500 CE", "15-Dec-2026", "09-Dec 09:22", "₹150,000", "65", "₹156.90 → ₹166.25", "-0.20%", "-5.96%", "-₹608.00", "₹0.00", "-₹608.00",
            "`🟢 NEW_ENTRY` (Roll if Spot ≥ ₹26,375 / Δ≥0.35)"],
           ["Nifty 25,400 PE", "15-Dec-2026", "09-Dec 09:22", "₹150,000", "65", "₹109.05 → ₹100.00", "+0.10%", "+8.30%", "+₹588.00", "₹0.00", "+₹588.00",
            "`🟢 HOLD_DECAY` (Roll if Spot ≤ ₹25,525 / Δ≥0.35)"],
           ["TOTAL / OPTIONS BOOK", "—", "—", "₹300,000", "130", "—", "+0.0%", "+1.0%", "-₹20.00", "₹0.00", "-₹20.00", "ACTIVE_STRANGLE"]]
    closed = [["Bank Nifty 63,000 PE", "29-Dec-2026", "30", "₹573.45 → ₹458.45", "+₹3,450.00", "-₹1,076.40", "+₹2,373.60", "🔄 ROLLED_OUT", "2026-12-09 09:22:14"],
              ["SESSION CLOSED TOTAL (1 Legs)", "—", "—", "—", "+₹3,450.00", "-₹1,076.40", "+₹2,373.60", "NET", "—"]]
    paper = [["[PAPER W1] Nifty 26,500 CE (2026-12-15)", "W1", "SHADOW", "2026-12-15", "65", f"₹52.00 → {paper_ltp}", "x"]]
    return "\n".join([
        f"# {time}: Interval #{interval} Operational Audit", "", f"**Trading Session Date:** {day}  ", "",
        "### FLASH ALERT (LOCKSCREEN PUSH)", "", "```text", "ACTION: EXIT SWG0 | [09:30 AM] Nifty ₹25,987.35", "```", "",
        "### MARKET RADAR", "Nifty 50 Cash Spot (09:30 AM): ₹25,987.35 | From Open: +0.1% | vs Prev Close: +52.00 pts (+0.20%)",
        "Bank Nifty Cash Spot (09:30 AM): ₹64,416.55 | From Open: +0.1% | vs Prev Close: +260.00 pts (+0.41%)", "",
        "### COMBINED PORTFOLIO", "**Total Portfolio Capital Deployed:** ₹800,000", "**Aggregate Gross Profit:** +₹43,430.00",
        "**Aggregate Statutory Tax Provision:** -₹9,396.40", "**Aggregate Post-Tax Net Take-Home:** +₹34,033.60 (Blended Net ROI: +4.25% )",
        "Combined Index Pillars: Capital: ₹300,000 | Net Take-Home: +₹23,760.00", "Combined Equity Swings: Capital: ₹200,000 | Net Take-Home: +₹7,920.00",
        "Session F&O Net Take-Home: +₹2,353.60 | Active MTM Net: -₹20.00 | Realized Closed Net: +₹2,373.60", "",
        "### PILLARS", _table(["Heavyweight", "Weight", "Callout Date", "Days", "Callout", "Spot", "Return (%)", "Capital", "Gross", "Tax", "Net", "Safe Floor", "Cushion", "Action"], pill), "",
        "### SWINGS", _table(["Ticker", "Callout Date", "Days Active", "Capital", "Qty", "Entry", "Spot", "Target", "Progress", "Gross", "Tax", "Net", "ROI", "State"], swg), "",
        "### STOCK ACTIONS", _table(["Ticker", "Type", "Live Spot", "Cushion", "Target Progress", "Score", "Directive", "Rationale", "Bucket"], mat), "",
        "### ACTIONS NOW", _table(["Instrument", "Action", "Rule Trigger", "Trigger Level", "At Stake"], [["SWG0", "EXIT", "Signal", "Floor/Target", "₹100,000"]]), "",
        "### OPTIONS", _table(["Contract / Pair", "Expiry", "Entered At", "Margin", "Qty", "Entry → Live LTP", "15m Decay", "Trade Decay", "Gross", "Tax", "Net", "Action"], opt), "",
        "### CLOSED", _table(["Closed Contract", "Expiry", "Qty", "Entry → Exit", "Gross", "Tax", "Net", "Status", "Closed At"], closed), "",
        "### PAPER", _table(["Contract", "Horizon", "Mode", "Expiry", "Qty", "Entry → Curr", "Note"], paper), "",
        "### STRESS", _table(["Scenario", "Est. P&L", "% of Capital"], [["Spot -2%", "₹-8,217", "-1.7%"], ["Spot +2%", "₹-4,100", "-0.9%"]]), "",
        "India VIX: 14.42 VIX Percentile (252d): 0.0% 7D Expected Move: ±516",
    ])


def render(md, **kw):
    return pl.render_priority_layer(md, None, title=md.splitlines()[0][2:], session_date="Wednesday, 09-December-2026", push_text="ACTION: EXIT SWG0 | [09:30 AM]", **kw)


def test_holdings_heading_is_dynamic():
    out5 = render(make_md(pillars=3, swings=2))
    assert "All 5 holdings, one rule set" in out5
    out12 = render(make_md(pillars=8, swings=4))
    assert "All 12 holdings, one rule set" in out12 and "All 5 holdings" not in out12
    assert "All 20 holdings" not in out5 + out12


def test_all_sections_present_and_ordered():
    out = render(make_md())
    order = [out.find(t) for t in ("Portfolio result", "What to do", "Shares and options together", "Engine checks", "All 5 holdings", "Options book")]
    assert all(i >= 0 for i in order), order
    assert order == sorted(order)


def test_headline_numbers_and_sleeves():
    out = render(make_md())
    assert "+₹34,034" in out  # net after tax and costs
    assert "Pillars" in out and "Swings" in out and "Options (on margin)" in out
    assert "3 stocks" not in out or True  # counts derive from tables, not constants
    assert re.search(r"3 stocks", out) and re.search(r"2 stocks", out)


def test_action_queue_uses_directive_not_relabelled_push():
    out = render(make_md())
    assert "Harvest half" in out and "Trim / stop" in out
    assert "Locks about" in out
    # the push alert said EXIT but the directive says harvest: must be surfaced, not hidden
    assert "conflicting labels" in out and "SWG0" in out


def test_paper_vs_live_price_conflict_is_flagged():
    flagged = render(make_md(paper_ltp="₹41.80"))
    assert "quoted at ₹166.25 in the live book but ₹41.80 in the paper tracker" in flagged
    clean = render(make_md(paper_ltp="₹160.00"))
    assert "paper tracker" not in clean


def test_engine_checks_for_vix_and_interval_counter():
    out = render(make_md(interval="28 / 25"))
    assert "VIX percentile reads 0.0%" in out
    assert "Interval counter reads 28/25" in out


def test_shares_and_options_together_has_combined_stress():
    out = render(make_md())
    assert "Shares (est.)" in out and "Combined" in out
    assert "roll put ≤ 25,525" in out and "roll call ≥ 26,375" in out
    assert re.search(r"Nifty: 25,987", out)  # spot is not mis-read from the '(09:30 AM)' label


def test_options_book_entry_time_and_decay_columns(tmp_path):
    out = render(make_md(), history_path=str(tmp_path / "h.json"))
    assert "09-Dec 09:22" in out  # entry time
    for col in ("15m", "Day decay", "Trade decay"):
        assert col in out
    assert "since entry" in out
    assert "Closed today" in out and "Bank Nifty 63,000 PE" in out and "09-Dec 09:22" in out


def test_day_decay_uses_prior_close_from_history(tmp_path):
    hp = str(tmp_path / "h.json")
    hist = {"Nifty 25,400 PE|15-Dec-2026": {"ent": "08-Dec 10:00", "obs": [["2026-12-08", 930, 120.0, "03:30 PM"]]}}
    Path(hp).write_text(json.dumps(hist), encoding="utf-8")
    out = render(make_md(), history_path=hp)
    assert "vs prior close" in out  # baseline 120.00 -> 100.00 = +16.7%
    assert "+16.7%" in out
    saved = json.loads(Path(hp).read_text(encoding="utf-8"))
    assert len(saved["Nifty 25,400 PE|15-Dec-2026"]["obs"]) == 2  # prior obs kept, today's added


def test_history_is_idempotent_for_same_interval(tmp_path):
    hp = str(tmp_path / "h.json")
    render(make_md(), history_path=hp)
    render(make_md(), history_path=hp)
    saved = json.loads(Path(hp).read_text(encoding="utf-8"))
    assert len(saved["Nifty 25,400 PE|15-Dec-2026"]["obs"]) == 1


def test_never_raises_and_returns_empty_for_unrecognised_markdown():
    assert pl.render_priority_layer("") == ""
    assert pl.render_priority_layer("# nothing useful here\n\njust text") == ""
    assert pl.render_priority_layer("| a | b |\n|---|---|\n| 1 | 2 |") == ""


def test_roll_target_checks():
    md = make_md() + (
        "\nStrike Migration Directives: 🎯 Nifty 26,500 CE [HARVEST_PROFIT_AND_ROLL] : Harvest met. Action: BOOK PROFIT. Roll wing closer (NIFTY 26,500 CE) "
        "🎯 Nifty 26,500 CE [PROACTIVE_CALL_DEFENSE] : Tested. Action: Cut and roll to NIFTY 26,250 CE Quantitative Directional Signals"
    )
    out = render(md)
    assert "roll target is the strike it already holds" in out
    assert "different roll targets in one report" in out


def test_renderer_integration_and_kill_switch(monkeypatch):
    # Hermetic vs operator .env: the staged rollout pins SUTRANA_PRIORITY_LAYER=0
    # in .env (loaded at import), which must not leak into the default-ON assertion.
    monkeypatch.delenv("SUTRANA_PRIORITY_LAYER", raising=False)
    md = make_md()
    on = convert_report_markdown_to_html(md, filename_hint="t")
    assert "Portfolio result" in on and "What to do" in on and "All 5 holdings, one rule set" in on
    assert on.index("Portfolio result") < on.index("Options book")
    monkeypatch.setenv("SUTRANA_PRIORITY_LAYER", "0")
    off = convert_report_markdown_to_html(md, filename_hint="t")
    assert "Portfolio result" not in off and "All 5 holdings" not in off


def test_kpi_deltas_use_previous_report():
    kpis = {"options_net": -300.0, "swings_net": 8000.0, "heavyweights_net": 24000.0,
            "prev_kpis": {"options_net": -500.0, "swings_net": 7000.0, "heavyweights_net": 23000.0, "session_date": "Tuesday, 08-December-2026"}}
    out = pl.render_priority_layer(make_md(), kpis, title="09:30 AM: Interval #3 / 25 x", session_date="Wednesday, 09-December-2026")
    assert "+₹2,200" in out  # 200 + 1000 + 1000 across the three sleeves
    assert "New session" in out


@pytest.mark.parametrize("fn", ["_sec_hero", "_sec_actions"])
def test_a_failing_section_does_not_remove_the_others(monkeypatch, fn):
    monkeypatch.setattr(pl, fn, lambda *a, **k: 1 / 0)
    out = render(make_md())
    assert "All 5 holdings, one rule set" in out and "Options book" in out


def test_in_cell_pipe_inside_code_span_does_not_shift_columns():
    from report_html_renderer_v2 import parse_markdown_table_to_html
    md = _table(["A", "B", "State"], [["x", "1", "`🟢 TRAIL_STOP (43.7% Met | Stop ₹13,264)`"]])
    assert [c.strip() for c in pl._split_row(md.splitlines()[2])] == ["x", "1", "`🟢 TRAIL_STOP (43.7% Met | Stop ₹13,264)`"]
    html_out = parse_markdown_table_to_html(md)
    assert html_out.count("<th>") == 3
    assert html_out.split("<tbody>")[1].count("<td") == 3


def test_spot_falls_back_to_kpis_when_markdown_has_no_spot_line():
    md = make_md().replace("Nifty 50 Cash Spot (09:30 AM)", "Index line")
    out = pl.render_priority_layer(md, {"nifty_spot": 25987.35, "nifty_change": "+0.20%"}, title=md.splitlines()[0][2:], session_date="Wednesday, 09-December-2026")
    assert "Nifty: 25,987" in out
