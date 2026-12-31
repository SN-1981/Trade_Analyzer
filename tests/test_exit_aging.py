import json

import exit_aging
import mobile_desktop_runner as mdr
import report_priority_layer as rpl
from trading_automation_engine import CanonicalReportAssembler as A

RIL = [{"ticker": "RELIANCE", "action_directive": "EXIT", "cushion_pct": -2.4}]


def _push(aging, legs=None):
    push, _ = A._build_action_first_tiers(
        timestamp_str="10:00 AM", nifty_spot=25000.0, options_legs=legs or [], portfolio_greeks={},
        risk_scenarios={}, effective_stock_decisions=RIL, feedback={}, volatility_context={},
        rolling_forecast_metrics={}, data_health_md="", is_data_degraded=False, opt_sum={}, swing_sum={},
        push_summary_note="ok", exit_aging=aging)
    return push


def test_three_days_one_push_each_and_one_critical(tmp_path):
    sp = str(tmp_path / "s.json")
    pushes = []
    for day in ("2026-12-28", "2026-12-29", "2026-12-30", "2026-12-31"):
        for interval in range(3):
            aging = exit_aging.update(RIL, None, day, state_path=sp)
            assert aging["RELIANCE"]["full"] is (day == "2026-12-28")
            push = _push(aging)
            if push.startswith("PENDING:"):
                continue
            pushes.append(push.split(":")[0])
            assert exit_aging.mark_pushed(push, aging, day, state_path=sp) == ["RELIANCE"]
    assert pushes == ["ACTION", "ACTION", "CRITICAL", "ACTION"]


def test_first_run_takes_age_from_decision_history(tmp_path):
    interim = {"tickers": {"RELIANCE": {"since": "2026-12-28", "ret_pct": -1.2}}}
    info = exit_aging.update(RIL, interim, "2026-12-30", state_path=str(tmp_path / "s.json"))["RELIANCE"]
    assert info["day"] == 3 and info["escalate"]
    assert "since 28-Dec (day 3) · -1.2%" in exit_aging.age_text(info)


def test_flicker_keeps_age_and_sale_clears_it(tmp_path):
    sp = str(tmp_path / "s.json")
    aging = exit_aging.update(RIL, None, "2026-12-28", state_path=sp)
    exit_aging.mark_pushed(_push(aging), aging, "2026-12-28", state_path=sp)
    assert exit_aging.update([], None, "2026-12-28", state_path=sp) == {}
    assert exit_aging.update(RIL, None, "2026-12-28", state_path=sp)["RELIANCE"]["due"] is False
    exit_aging.update([], None, "2026-12-29", state_path=sp)
    exit_aging.update([], None, "2026-12-30", state_path=sp)
    assert json.load(open(sp))["exit_directives"] == {}


def test_read_only_run_writes_nothing(tmp_path):
    sp = tmp_path / "s.json"
    exit_aging.update(RIL, None, "2026-12-28", state_path=str(sp), write=False)
    assert not sp.exists()


def test_event_alerts_keep_the_aging_state(tmp_path):
    sp = str(tmp_path / "s.json")
    exit_aging.update(RIL, None, "2026-12-28", state_path=sp)
    mdr.evaluate_event_alerts(nifty_spot=25000.0, banknifty_spot=60000.0, state_path=sp, today_iso="2026-12-28")
    assert "RELIANCE" in json.load(open(sp))["exit_directives"]


def test_brief_compacts_after_first_day_with_one_sale_command():
    from test_priority_layer import make_md
    md = make_md().replace("`🎯 HARVEST_50%`", "`EXIT`")
    ticker = "SWG0"
    kpis = {"exit_aging": {ticker: {"directive": "EXIT", "since": "2026-12-07", "day": 3, "full": False}},
            "realized_options_trades": [], "realized_swings": []}
    out = rpl.render_priority_layer(md, kpis, brief=True)
    assert f"EXIT {ticker} — unresolved since 07-Dec (day 3)" in out
    assert out.count(f"remove --ticker {ticker}") == 1
    assert "Pending exits" not in out  # morning report
    assert "Nothing closed today." in out
