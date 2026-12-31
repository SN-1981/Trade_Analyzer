import report_brief as rb
from trading_automation_engine import CanonicalReportAssembler as A


def _opt(name, gross):
    return {"leg_name": name, "entry_prem": 100.0, "exit_prem": 100.0 - gross / 65, "gross_pnl": gross,
            "close_reason": "ROLLED_CLOSED"}


SWING = {"ticker": "TCS", "entry_price": 100.0, "exit_price": 118.0, "stcg_tax": 374.4, "net_pnl": 1425.6,
         "close_reason": "TARGET_ACHIEVED_EXIT"}
KPIS = {"realized_options_trades": [_opt("Nifty 25,900 CE", 2000.0), _opt("Nifty 25,000 PE", -500.0)],
        "realized_swings": [SWING], "realized_fno_net": 1032.0}


def test_rows_and_totals_tie_to_booked_figures():
    rows, total = rb.closed_today_rows(KPIS)
    assert [r["book"] for r in rows] == ["Option", "Option", "Swing"]
    assert total["net"] == 1032.0 + 1425.6
    assert total["tax"] == 468.0 + 374.4
    html = rb.closed_today(KPIS)
    assert "Nifty 25,900 CE" in html and "TCS" in html and "TOTAL" in html
    assert "| TOTAL |" in rb.closed_today_md(KPIS)


def test_empty_day_shows_empty_state_and_old_json_shows_nothing():
    empty = {"realized_options_trades": [], "realized_swings": []}
    assert "Nothing closed today." in rb.closed_today(empty)
    assert "Nothing closed today." in rb.closed_today_md(empty)
    assert rb.closed_today({}) == ""


def test_full_report_ends_with_the_section():
    md, _push = A.assemble_report(
        timestamp_str="03:30 PM", interval_num=2, nifty_spot=25000.0, banknifty_spot=60000.0, options_legs=[],
        heavyweights=[], swing_assets=[], macro_indicators={}, realized_swings=[SWING])
    assert md.index("### CLOSED TODAY") > md.index("#### 6. FORECAST ACCURACY")
    assert "| TCS | Swing |" in md
