"""ENH-26 part 2: independent bridge sections can run concurrently (opt-in) with identical results."""
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

def _sleepy(name, sec, log):
    def fn():
        time.sleep(sec)
        log.append(name)
        return f"{name}-result"
    return (name, fn)


def test_parallel_sections_overlap_and_return_the_same_results():
    import mobile_desktop_runner as mdr
    secs_log = []
    sections = [_sleepy(n, 0.3, secs_log) for n in ("a", "b", "c", "d")]
    t0 = time.time()
    seq = mdr._run_bridge_sections(sections, parallel=False)
    t_seq = time.time() - t0
    t0 = time.time()
    par = mdr._run_bridge_sections(sections, parallel=True)
    t_par = time.time() - t0
    assert seq == par == {n: f"{n}-result" for n in "abcd"}
    assert t_seq >= 1.1 and t_par < 0.8                                   # four 0.3 s sections: ~1.2 s in order, ~0.3 s together


def test_a_failing_section_raises_after_the_others_finish_in_both_modes():
    import mobile_desktop_runner as mdr
    done = []

    def bad():
        raise RuntimeError("boom")

    def good():
        time.sleep(0.2)
        done.append(1)
        return 1
    for parallel in (False, True):
        done.clear()
        with pytest.raises(RuntimeError):
            mdr._run_bridge_sections([("bad", bad), ("good", good)], parallel=parallel)
    # parallel mode lets the healthy section finish; sequential stops at the first failure exactly as the old code did
    assert done == [1]


def test_bridge_derivatives_output_is_identical_in_both_modes(monkeypatch):
    import kite_mcp_server as k
    import mobile_desktop_runner as mdr
    monkeypatch.setattr(k, "fetch_nifty_option_chain_with_oi",
                        lambda *a, **kw: [{"strike": 25000, "option_type": "CE", "oi": 150.0}])
    monkeypatch.setattr(k, "fetch_index_option_chain_with_oi",
                        lambda *a, **kw: [{"strike": 55000, "option_type": "PE", "oi": 90.0}])
    monkeypatch.setattr(k, "fetch_index_futures_quotes", lambda *a, **kw: {"nifty_fut": 25030.0, "nifty_fut_oi": 1000.0})
    monkeypatch.setattr(k, "fetch_stock_futures_derivatives",
                        lambda tickers, ltp, **kw: {"RELIANCE": {"fut_oi": 500.0, "fut_ltp": 2510.0}})
    existing = {"option_chain": [{"strike": 25000, "option_type": "CE", "oi": 100.0}],
                "stock_derivatives": {"RELIANCE": {"fut_oi": 400.0}}, "timestamp": "2026-12-28T10:00:00"}

    def run():
        return mdr._bridge_fetch_derivatives_and_chain(25000.0, {"RELIANCE"}, {"RELIANCE": 2500.0}, existing,
                                                       lambda sec: True, bnifty=55000.0, deadline_t0=time.time())
    monkeypatch.delenv("SUTRANA_BRIDGE_PARALLEL", raising=False)
    sequential = run()
    monkeypatch.setenv("SUTRANA_BRIDGE_PARALLEL", "1")
    parallel = run()
    assert sequential == parallel
    chain, fresh_chain, sderiv, fresh_sderiv, bn_rows, fresh_bn, futs = parallel
    assert chain[0]["change_oi"] == 50.0 and sderiv["RELIANCE"]["fut_oi_delta"] == 100.0 and futs["nifty_fut"] == 25030.0
