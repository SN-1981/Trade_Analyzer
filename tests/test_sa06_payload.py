"""SA-06 payload minimisation: KPI JSON, markdown extractor, guard, cache. Hermetic."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import llm_market_analyst as lma  # noqa: E402
import llm_payload  # noqa: E402

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "synthetic"


def _analyst(logs=None):
    logs = [] if logs is None else logs
    return lma.LLMMarketAnalyst(enabled=True, logger=lambda c, m, level="INFO": logs.append((c, level, m)))


def _kpis(**over):
    k = {
        "timestamp": "09:30 AM", "interval_num": 6, "session_date": "Wednesday, 09-December-2026",
        "push_alert": "ACTION: HOLD | [09:30 AM] Nifty ₹25,100", "data_source": "KITE", "data_is_stale": False,
        "nifty_spot": 25100.0, "banknifty_spot": 52000.0, "portfolio_total_net": 50000.0,
        "portfolio_total_capital": 1000000.0, "options_net": 3000.0, "options_combined_net": 4000.0,
        "realized_fno_net": 1000.0, "swings_net": 20000.0, "heavyweights_net": 27000.0,
        "options_legs": [
            {"name": "Nifty 26000 CE", "strike_price": 26000, "option_type": "CE", "entry_prem": 100, "curr_prem": 80},
            {"name": "Nifty 24900 PE", "strike_price": 24900, "option_type": "PE", "entry_prem": 90, "curr_prem": 95},
        ],
        "heavyweights": [{"ticker": "AAA", "current_spot": 110, "entry_price": 100, "safe_floor": 90}],
        "swing_assets": [{"ticker": "BBB", "current_spot": 80, "entry_price": 100, "safe_floor": 79}],
        "options_greeks": {"net_delta": -4.0, "notional_delta_inr": -100400.0, "total_theta_daily_inr": 685.0,
                           "total_gamma": -0.4, "total_vega_inr": -900.0, "gamma_verdict": "STABLE_THETA_HARVEST"},
        "inter_interval_feedback": {
            "composite_regime": {"regime": "MILD_BULLISH_BIAS", "composite_score": 25.0,
                                 "components": {"call_wall": 25500, "put_wall": 24800, "heavyweights_score": 30}},
            "options_directives": [{"leg": "Nifty 24900 PE", "severity": "CRITICAL", "type": "X",
                                    "recommendation": "HOLD Nifty 24900 PE: put writers adding."}],
        },
        "derivatives_snapshot": {"pcr_oi": 0.91, "max_pain_strike": 25100},
        "macro_vix_regime": {"india_vix": 12.4},
        "technical_indicators": {"nifty": {"rsi": 55.0, "bias_badge": "BULL", "heikin_ashi": {"signal": "NEUTRAL"},
                                           "bollinger": {"percent_b": 0.6}, "vwap": {"diff_pct": 0.2}}},
    }
    k.update(over)
    return k


def _doc(payload):
    return json.loads(payload.split("\n")[1])


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    for name in ("SUTRANA_LLM_PAYLOAD_MAX_CHARS", "SUTRANA_LLM_PAYLOAD_MODE", "SUTRANA_LLM_CACHE"):
        monkeypatch.delenv(name, raising=False)


def test_kpi_payload_carries_every_aggregate_the_prompt_asks_for():
    d = _doc(_analyst()._minimize_llm_payload("report", _kpis()))
    assert d["technicals"]["nifty"]["rsi"] == 55.0
    assert d["technicals"]["nifty"]["vwap_spread_pct"] == 0.2
    g = d["greeks"]
    assert (g["net_delta_shares"], g["theta_per_day_inr"], g["gamma"], g["vega_per_vol_point_inr"]) == (-4.0, 685.0, -0.4, -900.0)
    assert d["cushion"]["pillars"]["thinnest_cushion_pct"]["AAA"] == pytest.approx(18.18)
    assert d["pnl"]["combined"]["net"] == 51000.0  # open + booked F&O, as the HTML report shows
    m = d["market"]
    assert (m["nifty_pcr"], m["nifty_max_pain"], m["nifty_call_wall"], m["nifty_put_wall"], m["india_vix"]) == (0.91, 25100, 25500, 24800, 12.4)
    assert d["actions"]["options"][0]["do"].startswith("HOLD")


def test_default_pcr_and_max_pain_are_withheld_without_an_option_chain():
    k = _kpis()
    k["inter_interval_feedback"]["composite_regime"]["components"].update(call_wall=0.0, put_wall=0.0)
    m = _doc(_analyst()._minimize_llm_payload("r", k))["market"]
    assert m["option_chain"] == "unavailable"
    assert "nifty_pcr" not in m and "nifty_max_pain" not in m


def test_since_previous_line_and_exemplars():
    prev = _kpis(timestamp="09:20 AM", options_greeks={"net_delta": -5.0, "notional_delta_inr": -104520.0,
                                                       "total_theta_daily_inr": 600.0})
    d = _doc(_analyst()._minimize_llm_payload("r", _kpis(prev_kpis=prev)))
    assert d["since_prev"].startswith("vs 09:20 AM:")
    assert "notional Δ +₹4,120" in d["since_prev"] and "Theta +₹85.00/day" in d["since_prev"]
    assert len(d["exemplars"]) == 3
    assert d["exemplars"][0].startswith("Nifty 24900 PE")  # nearest to its roll trigger
    assert d["exemplars"][2].startswith("BBB")             # biggest mover
    other_day = dict(prev, session_date="Tuesday, 08-December-2026")
    assert "since_prev" not in _doc(_analyst()._minimize_llm_payload("r", _kpis(prev_kpis=other_day)))


def test_small_cap_drops_whole_sections_and_names_them(monkeypatch):
    logs = []
    monkeypatch.setenv("SUTRANA_LLM_PAYLOAD_MAX_CHARS", "1100")
    out = _analyst(logs)._minimize_llm_payload("r", _kpis())
    _doc(out)  # still valid JSON
    assert llm_payload.est_tokens(out.rsplit("\n", 1)[0]) <= 275
    assert "dropped: " in out
    tele = [m for c, _, m in logs if c == "LLM_PAYLOAD_MINIMISED"][0]
    assert "kept=headline:" in tele and "dropped=" in tele


@pytest.mark.parametrize("bad", [None, {}, {"options_legs": []}, "junk"])
def test_unusable_kpis_fall_back_to_markdown(bad):
    md = (FIXTURES / "interval_0930.md").read_text(encoding="utf-8")
    out = _analyst()._minimize_llm_payload(md, bad)
    assert "PORTFOLIO GREEKS" in out and "Interval KPIs" not in out


def test_mode_markdown_reverts(monkeypatch):
    monkeypatch.setenv("SUTRANA_LLM_PAYLOAD_MODE", "markdown")
    md = (FIXTURES / "interval_0930.md").read_text(encoding="utf-8")
    assert "Interval KPIs" not in _analyst()._minimize_llm_payload(md, _kpis())


@pytest.mark.parametrize("name", ["interval_0920.md", "interval_0930.md"])
def test_golden_markdown_extraction(name):
    logs = []
    md = (FIXTURES / name).read_text(encoding="utf-8")
    out = _analyst(logs)._minimize_llm_payload(md)
    for needed in ("### FLASH ALERT", "ACTION: ", "Net Delta Exposure", "Net Vega Exposure",
                   "| Heavyweight |", "| **TOTAL / INDEX PILLARS**", "| **TOTAL / SWING EQUITIES**",
                   "| Contract / Pair |", "| **TOTAL / OPTIONS BOOK**", "Aggregate Post-Tax", "ACTIONS NOW", "RISK NOW",
                   "| **NIFTY 50**", "Gamma Curvature"):
        assert needed in out, needed
    for row in ("| **ZZRELC** |", "| **TRENT** |", "[PAPER"):
        assert row not in out, row
    assert not [c for c, *_ in logs if c == "LLM_PAYLOAD_GUARD"]
    body = out.rsplit("\n", 1)[0]
    assert llm_payload.est_tokens(body) <= 1500
    assert set(body.splitlines()) <= set(md.splitlines())  # no line is ever cut


def test_live_renderer_output_is_still_extractable():
    """Guards against a renderer format change silently emptying the extractor."""
    from options_greeks import options_greeks_engine
    from trading_automation_engine import CanonicalReportAssembler
    legs = [{"name": "Nifty 26000 CE", "underlying": "NIFTY", "strike_price": 26000, "option_type": "CE",
             "entry_prem": 100.0, "curr_prem": 80.0, "prev_prem": 85.0, "lot_qty": 65,
             "expiry_date": "2026-12-29", "min_margin_inr": 150000.0}]
    stocks = [{"ticker": "AAA", "current_spot": 110.0, "entry_price": 100.0, "callout_price": 100.0,
               "safe_floor": 90.0, "capital_inr": 100000.0}]
    md, _ = CanonicalReportAssembler.assemble_report(
        timestamp_str="09:30 AM", interval_num=2, nifty_spot=25100.0, banknifty_spot=52000.0,
        options_legs=legs, heavyweights=stocks, swing_assets=stocks, macro_indicators={"india_vix": "12.4"},
        push_summary_note="OK", data_source_label="TEST")
    md += "\n" + options_greeks_engine.render_markdown_greeks_table(
        options_greeks_engine.evaluate_portfolio_greeks(legs, 25100.0, 52000.0, default_vix=12.4))
    out, cov = llm_payload.extract_markdown(md, 100000)
    assert llm_payload.missing_essentials(out, md) == []
    for unit in ("flash", "greeks", "total / index pillars", "total / swing equities", "total / options book"):
        assert unit in cov["kept"], unit


def test_guard_warns_and_sends_capped_full_report(monkeypatch):
    logs = []
    monkeypatch.setenv("SUTRANA_LLM_PAYLOAD_MAX_CHARS", "400")
    md = "\n".join(f"renamed format line {i}" for i in range(200))
    out = _analyst(logs)._minimize_llm_payload(md)
    assert out.startswith("renamed format line 0\n") and "capped full report" in out
    assert any(c == "LLM_PAYLOAD_GUARD" and lvl == "WARN" for c, lvl, _ in logs)
    assert set(out.splitlines()[:-1]) <= set(md.splitlines())


def test_never_raises_when_the_builder_breaks(monkeypatch):
    monkeypatch.setattr(llm_payload, "build_kpi_payload", lambda *a: 1 / 0)
    assert _analyst()._minimize_llm_payload("short", _kpis()) == "short"


def test_identical_inputs_reuse_commentary(monkeypatch):
    calls = []
    monkeypatch.setenv("LLM_PROVIDER", "openrouter")
    monkeypatch.setenv("OPENROUTER_API_KEY", "x")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setattr(lma.LLMMarketAnalyst, "_query_openrouter_model",
                        lambda self, model, prompt: calls.append(prompt) or f"commentary {len(calls)}")
    a = _analyst()
    a.synthesize_interval("r", "04:00 PM", "Since 03:50 PM: flat.", kpis=_kpis(timestamp="04:00 PM", interval_num=30))
    again = a.synthesize_interval("r", "04:10 PM", "Since 04:00 PM: flat.", kpis=_kpis(timestamp="04:10 PM", interval_num=31))
    assert len(calls) == 1
    assert "commentary 1" in again and "reused from 04:00 PM" in again and "(04:10 PM)" in again
    a.synthesize_interval("r", "04:20 PM", None, kpis=_kpis(nifty_spot=25150.0))
    assert len(calls) == 2
    monkeypatch.setenv("SUTRANA_LLM_CACHE", "0")
    a.synthesize_interval("r", "04:30 PM", None, kpis=_kpis(nifty_spot=25150.0))
    assert len(calls) == 3


def test_feedback_summary_is_capped(monkeypatch):
    seen = []
    monkeypatch.setenv("SUTRANA_LLM_PAYLOAD_MAX_CHARS", "2000")
    monkeypatch.setenv("LLM_PROVIDER", "openrouter")
    monkeypatch.setenv("OPENROUTER_API_KEY", "x")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setattr(lma.LLMMarketAnalyst, "_query_openrouter_model",
                        lambda self, model, prompt: seen.append(prompt) or "ok")
    _analyst().synthesize_interval("r", "10:00 AM", "drift " * 2000, kpis=_kpis())
    assert "feedback truncated" in seen[0] and len(seen[0]) < 5000
