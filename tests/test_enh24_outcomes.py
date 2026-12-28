"""ENH-24 part 2: scoring stock decisions against later closes. Hermetic (temp dirs only)."""
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import decision_outcomes as do  # noqa: E402


def _pm(tmp_path):
    from portfolio_manager import PortfolioManager
    return PortfolioManager(db_path=str(tmp_path / "t.db"))


def _dec(ticker, directive, spot, day="2026-12-14", interval=1, score=50.0):
    from ist_clock import now_ist
    return {"spot_updated_at": now_ist().strftime("%Y-%m-%d %H:%M:%S"),   # fresh price (ENH-25)
            "trading_date": day, "interval_id": interval, "ticker": ticker, "asset_type": "SWING",
            "composite_score": score, "action_directive": directive, "tech_score": 0.0, "deriv_score": 0.0,
            "floor_score": 0.0, "cushion_pct": 0.0, "rationale": "r", "current_spot": spot}


def _nifty(pm, closes):
    with pm._get_connection() as c:
        for d, v in closes.items():
            c.execute("INSERT INTO daily_market_snapshot (trading_date, nifty_close, source, created_at, updated_at) "
                      "VALUES (?, ?, 'T', 'x', 'x')", (d, v))
        c.commit()


def _rows(pm, **where):
    with pm._get_connection() as c:
        return {(r[0], r[1]): r for r in c.execute(
            "SELECT ticker, horizon_days, ret_pct, nifty_ret_pct, excess_pct, hit_abs, hit_rel, directive FROM stock_decision_outcomes")}


# Monday 2026-12-14 decision; +1 = Tue 15, +3 = Thu 17, +5 = Mon 21
CLOSES = {"2026-12-15": 103.0, "2026-12-17": 110.0, "2026-12-21": 95.0}
NIFTY = {"2026-12-14": 25000.0, "2026-12-15": 25100.0, "2026-12-17": 25500.0, "2026-12-21": 25000.0}


def _seed(pm, decisions):
    pm.record_stock_decisions(decisions)
    for d, px in CLOSES.items():
        pm.record_stock_daily_closes(d, {"AAA": px, "BBB": px, "CCC": px})
    _nifty(pm, NIFTY)


# -------------------------------------------------------------- pure helpers
def test_directive_classes():
    assert [do.directive_class(x) for x in ("ENTRY", "partially_accumulate", "HOLD", "EXIT", "FULL_SETTLE",
                                            "DEFENSIVE_TRIM", "PARTIALLY_EXIT", "", None, "???")] == [
        "BULLISH", "BULLISH", "NEUTRAL", "PROTECTIVE", "PROTECTIVE", "PROTECTIVE", "PROTECTIVE", "NEUTRAL", "NEUTRAL", "NEUTRAL"]


def test_trading_day_arithmetic_skips_weekends_and_the_nse_holiday():
    assert do.add_trading_days(date(2026, 12, 14), 1) == date(2026, 12, 15)
    assert do.add_trading_days(date(2026, 12, 18), 1) == date(2026, 12, 21)    # Friday -> Monday
    assert do.add_trading_days(date(2026, 12, 14), 5) == date(2026, 12, 21)
    assert do.add_trading_days(date(2026, 12, 24), 1) == date(2026, 12, 28)    # 25 Dec is a market holiday


def test_wilson_interval():
    assert do.wilson_interval(0, 0) == (0.0, 1.0)
    lo, hi = do.wilson_interval(5, 10)
    assert 0.23 < lo < 0.25 and 0.75 < hi < 0.77
    lo, hi = do.wilson_interval(90, 100)
    assert lo > 0.82 and hi < 0.95


# -------------------------------------------------------------- scoring
def test_forward_returns_and_hit_rules_by_directive(tmp_path):
    pm = _pm(tmp_path)
    _seed(pm, [_dec("AAA", "ENTRY", 100.0), _dec("BBB", "EXIT", 100.0), _dec("CCC", "HOLD", 100.0)])
    res = do.score_pending_outcomes(pm, as_of=date(2026, 12, 22))
    assert res["scored"] == 9 and res["pending"] == 0 and res["missing_close"] == 0
    r = _rows(pm)
    # ENTRY (bullish): +3%, +10%, -5%
    assert abs(r[("AAA", 1)][2] - 3.0) < 1e-6 and abs(r[("AAA", 3)][2] - 10.0) < 1e-6 and abs(r[("AAA", 5)][2] + 5.0) < 1e-6
    assert [r[("AAA", h)][5] for h in (1, 3, 5)] == [1, 1, 0]
    # excess vs NIFTY: 3 - 0.4 = 2.6 ; 10 - 2.0 = 8.0 ; -5 - 0 = -5
    assert abs(r[("AAA", 1)][4] - 2.6) < 1e-3 and abs(r[("AAA", 3)][4] - 8.0) < 1e-3 and [r[("AAA", h)][6] for h in (1, 3, 5)] == [1, 1, 0]
    # EXIT (protective): a fall afterwards is a hit
    assert [r[("BBB", h)][5] for h in (1, 3, 5)] == [0, 0, 1]
    # HOLD is a baseline only
    assert [r[("CCC", h)][5] for h in (1, 3, 5)] == [None, None, None] and r[("CCC", 3)][2] == r[("AAA", 3)][2]


def test_is_idempotent_and_scores_horizons_as_their_closes_arrive(tmp_path):
    pm = _pm(tmp_path)
    pm.record_stock_decisions([_dec("AAA", "ENTRY", 100.0)])
    _nifty(pm, NIFTY)
    pm.record_stock_daily_closes("2026-12-15", {"AAA": 103.0})                 # only Tuesday's close exists so far
    early = do.score_pending_outcomes(pm, as_of=date(2026, 12, 15))
    assert early["scored"] == 1 and early["pending"] == 2 and early["missing_close"] == 0
    pm.record_stock_daily_closes("2026-12-17", {"AAA": 110.0})
    pm.record_stock_daily_closes("2026-12-21", {"AAA": 95.0})
    full = do.score_pending_outcomes(pm, as_of=date(2026, 12, 22))
    assert full["scored"] == 2                                                 # the +1 day row is not duplicated
    assert do.score_pending_outcomes(pm, as_of=date(2026, 12, 22))["scored"] == 0
    with pm._get_connection() as c:
        assert c.execute("SELECT COUNT(*) FROM stock_decision_outcomes").fetchone()[0] == 3


def test_unscorable_decisions_are_counted_not_guessed(tmp_path):
    pm = _pm(tmp_path)
    pm.record_stock_decisions([_dec("AAA", "ENTRY", None), _dec("ZZZ", "ENTRY", 50.0)])   # no price / no close ever captured
    pm.record_stock_daily_closes("2026-12-15", {"AAA": 1.0})
    res = do.score_pending_outcomes(pm, as_of=date(2026, 12, 30))
    assert res["scored"] == 0 and res["no_spot_skipped"] == 1 and res["missing_close"] == 3
    assert _rows(pm) == {}


def test_missing_nifty_data_leaves_relative_fields_null_but_still_scores(tmp_path):
    pm = _pm(tmp_path)
    pm.record_stock_decisions([_dec("AAA", "ENTRY", 100.0)])
    pm.record_stock_daily_closes("2026-12-15", {"AAA": 103.0})
    do.score_pending_outcomes(pm, as_of=date(2026, 12, 16))
    row = _rows(pm)[("AAA", 1)]
    assert row[3] is None and row[4] is None and row[5] == 1 and row[6] is None


def test_never_raises_on_a_broken_portfolio_object():
    res = do.score_pending_outcomes(object())
    assert res["scored"] == 0 and "error" in res
    assert do.summarize_outcomes(object())["ok"] is False
    assert "unavailable" in do.format_summary(do.summarize_outcomes(object()))


# -------------------------------------------------------------- summary
def test_summary_counts_one_observation_per_day_ticker_directive(tmp_path):
    pm = _pm(tmp_path)
    many = [_dec("AAA", "ENTRY", 100.0, interval=i) for i in range(1, 9)]            # 8 intervals, same call
    _seed(pm, many + [_dec("BBB", "ENTRY", 100.0, score=5.0)])
    do.score_pending_outcomes(pm, as_of=date(2026, 12, 22))
    s = do.summarize_outcomes(pm, horizon=3, min_n=1)
    assert s["n_raw"] == 9 and s["n_independent"] == 2                               # not 9
    cell = s["by_class"]["BULLISH"]
    assert cell["n"] == 2 and cell["hit_rate_abs"] == 1.0 and cell["reliable"] is True
    assert "BULLISH | score +40..+100" in s["by_bucket"] and "BULLISH | score -10..+10" in s["by_bucket"]


def test_small_samples_are_labelled_unreliable(tmp_path):
    pm = _pm(tmp_path)
    _seed(pm, [_dec("AAA", "ENTRY", 100.0)])
    do.score_pending_outcomes(pm, as_of=date(2026, 12, 22))
    s = do.summarize_outcomes(pm, horizon=3, min_n=30)
    assert s["by_class"]["BULLISH"]["reliable"] is False
    text = do.format_summary(s)
    assert "UNRELIABLE" in text and "BULLISH" in text and "hit%" in text


def test_cli_prints_a_summary(tmp_path, capsys):
    pm = _pm(tmp_path)
    _seed(pm, [_dec("AAA", "ENTRY", 100.0)])
    assert do._main(["--db", str(tmp_path / "t.db"), "--score-now"]) == 0
    out = capsys.readouterr().out
    assert "scored:" in out and "Stock decision outcomes" in out


def test_state_line_fragment(tmp_path):
    pm = _pm(tmp_path)
    assert do.format_state_line(pm) == "outcomes_scored_h3=0 close_days=0"
