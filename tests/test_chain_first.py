"""P2: option chain is fetched first, reaches the roll gate, and starvation is loud."""
from datetime import timedelta

import pytest

import kite_mcp_server as kms
import mobile_desktop_runner as mdr
import roll_decision_gate as gate
from ist_clock import now_ist

EXP = (now_ist().date() + timedelta(days=5)).isoformat()
LEG = {"option_type": "CE", "strike_price": 25450, "expiry_date": EXP, "prev_prem": 20.0}


@pytest.fixture(autouse=True)
def _logs(tmp_path, monkeypatch):
    monkeypatch.setenv("SUTRANA_ROLL_GATE_LOG_DIR", str(tmp_path))


def _bridge_rows():
    """Rows exactly as fetch_index_option_chain_with_oi emits them: one per side."""
    return [{"strike": float(k), "option_type": side, "expiry": EXP, "oi": 100000.0,
             "ltp": max(1.0, 20.0 - (k - 25450) / 25), "change_oi": 0.0}
            for k in range(25200, 25901, 50) for side in ("CE", "PE")]


def _decide(rows):
    return gate.decide(LEG, 25100.0, rows, now_ist().isoformat(), 5.0, 0.15, False, 0.12, "leg")


def test_bridge_row_format_is_usable_by_gate():
    assert _decide(_bridge_rows())["action"] in ("HOLD", "ROLL", "EXIT")


def test_chains_fetched_first_with_reserved_budget(monkeypatch):
    calls = []
    monkeypatch.delenv("SUTRANA_BRIDGE_PARALLEL", raising=False)
    monkeypatch.delenv("SUTRANA_BRIDGE_CHAIN_BUDGET_SEC", raising=False)
    monkeypatch.setattr(kms, "fetch_nifty_option_chain_with_oi",
                        lambda *a, **k: calls.append(("nifty", k["budget_sec"])) or [])
    monkeypatch.setattr(kms, "fetch_index_option_chain_with_oi",
                        lambda *a, **k: calls.append(("bn", k["budget_sec"])) or [])
    monkeypatch.setattr(kms, "fetch_index_futures_quotes", lambda **k: calls.append(("futs", None)) or {})
    monkeypatch.setattr(kms, "fetch_stock_futures_derivatives", lambda *a, **k: calls.append(("stocks", None)) or {})
    mdr._bridge_fetch_derivatives_and_chain(25000.0, {"RELIANCE"}, {"RELIANCE": 1.0}, {}, lambda s: True, bnifty=55000.0)
    assert calls == [("nifty", 15.0), ("bn", 15.0), ("futs", None), ("stocks", None)]


def test_quote_call_only_gets_what_is_left_of_the_budget(monkeypatch):
    seen = {}
    meta = {"expiry": EXP, "strike_map": {25000.0: {"CE": {"instrument": "X"}}}}
    monkeypatch.setattr(kms, "fetch_option_chain_mcp", lambda *a, **k: seen.update(meta=k["timeout"]) or meta)
    monkeypatch.setattr(kms, "_query_kite_remote_mcp_raw", lambda m, i, timeout: seen.update(quote=timeout) or {})
    kms.fetch_index_option_chain_with_oi("NIFTY", 25000.0, budget_sec=10)
    assert seen["meta"] == 10 and 0 < seen["quote"] <= 10


def test_starvation_warns_once_and_demotes_leg_lines(monkeypatch):
    monkeypatch.setattr(gate, "now_ist", lambda: now_ist().replace(hour=11))
    out = [gate.note_outcome(_decide([])) for _ in range(9)]
    assert [lvl for lvl, _ in out] == ["INFO"] * 3 + ["DEBUG"] * 6
    assert [i for i, (_, w) in enumerate(out) if w] == [4]
    monkeypatch.setattr(gate, "now_ist", lambda: now_ist().replace(hour=15))
    assert gate.note_outcome(_decide([]))[1] and not gate.note_outcome(_decide([]))[1]


def test_usable_chain_resets_the_streak():
    for _ in range(4):
        gate.note_outcome(_decide([]))
    gate.note_outcome(_decide(_bridge_rows()))
    assert gate.note_outcome(_decide([])) == ("INFO", None)


def test_refresh_persists_chain_and_logs_counts(tmp_path, monkeypatch):
    import json
    order, lines = [], []
    monkeypatch.setattr(mdr, "MCP_BRIDGE_PATH", str(tmp_path / "feed.json"))
    monkeypatch.setattr(mdr, "log_telemetry", lambda cat, msg, level="INFO", **k: lines.append((cat, msg)))
    monkeypatch.setattr(mdr, "query_kite_remote_mcp",
                        lambda *a, **k: order.append("spot") or {"NSE:NIFTY 50": 25100.0, "NSE:NIFTY BANK": 55000.0})
    monkeypatch.setattr(kms, "fetch_nifty_option_chain_with_oi",
                        lambda *a, **k: order.append("nifty_chain") or _bridge_rows())
    monkeypatch.setattr(kms, "fetch_index_option_chain_with_oi", lambda *a, **k: order.append("bn_chain") or [])
    monkeypatch.setattr(kms, "query_kite_index_ohlc_mcp", lambda *a, **k: order.append("ohlc") or {})
    monkeypatch.setattr(kms, "fetch_index_futures_quotes", lambda **k: {})
    monkeypatch.setattr(kms, "fetch_stock_futures_derivatives", lambda *a, **k: {})
    monkeypatch.setattr(mdr, "_bridge_fetch_secondary_indices_and_stocks",
                        lambda n, b, no, bo, g, st, sl, fresh, *a, **k: (n, b, no, bo, g, fresh, None))
    assert mdr.refresh_mcp_bridge()
    assert order[:4] == ["spot", "nifty_chain", "bn_chain", "ohlc"]
    feed = json.loads((tmp_path / "feed.json").read_text(encoding="utf-8"))
    assert feed["section_timestamps"]["option_chain"] and len(feed["option_chain"]) == len(_bridge_rows())
    line = next(m for c, m in lines if c == "MCP_BRIDGE_REFRESH" and m.startswith("SUCCESS"))
    assert f"Nifty chain: {len(_bridge_rows())} rows (age " in line
    assert "BN chain: 0 rows |" in line and "Legs: " in line
