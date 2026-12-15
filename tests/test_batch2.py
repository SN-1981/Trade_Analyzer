"""Batch-2 (SA-06/08/11/14/16/19 + E-class) regression tests. Hermetic."""
import inspect
import json
import os
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


# ------------------------------------------------------------------ SA-06
def test_sa06_payload_minimised(monkeypatch):
    from llm_market_analyst import LLMMarketAnalyst
    a = LLMMarketAnalyst(enabled=True)
    rows = "\n".join(f"| TICK{i} | row data with sensitive detail {i} |" for i in range(60))
    md = ("# 01:15 PM: Interval #18 / 40 Operational Audit\n"
          "### FLASH ALERT (<200 Bytes)\nACTION: HOLD | [01:15 PM] Nifty ₹25,968\n"
          "### MARKET RADAR\n* **Nifty 50 Cash Spot (01:15 PM):** ₹25,968.95\n"
          + rows + "\n**Total Portfolio Capital Deployed:** ₹2,351,433\n")
    monkeypatch.setenv("SUTRANA_LLM_PAYLOAD_MAX_CHARS", "800")
    out = a._minimize_llm_payload(md)
    assert len(out) <= 900
    assert "FLASH ALERT" in out and "Total Portfolio" in out
    assert "TICK59" not in out  # per-row detail dropped by cap/prefix rules
    # legacy escape hatch
    monkeypatch.setenv("SUTRANA_LLM_PAYLOAD_MAX_CHARS", "0")
    assert a._minimize_llm_payload(md) == md
    # never raises on junk
    assert a._minimize_llm_payload("") == ""


# ------------------------------------------------------------------ SA-08
def test_sa08_proxy_allowlist():
    from kite_mcp_server import ReadOnlyKiteConnectProxy
    fake = MagicMock()
    fake.ltp.return_value = {"ok": 1}
    p = ReadOnlyKiteConnectProxy(fake)
    assert p.ltp(["NSE:NIFTY 50"]) == {"ok": 1}
    for blocked in ("place_order", "modify_order", "exit_order", "convert_position",
                    "place_basket_orders", "some_future_mutation", "delete_gtt"):
        try:
            getattr(p, blocked)
            raise AssertionError(f"{blocked} should be blocked")
        except PermissionError:
            pass
    for allowed in ("quote", "ohlc", "historical", "margins", "positions"):
        getattr(p, allowed)  # resolves via fake without raising


# ------------------------------------------------------------------ SA-11
def test_sa11_denominator_and_labels():
    import mobile_desktop_runner as mdr
    assert mdr.DAY_INTERVAL_TOTAL == max(
        idx for _hm, idx, tag in mdr.MASTER_TIMETABLE if mdr.is_runnable_milestone(tag))
    assert mdr.DAY_INTERVAL_TOTAL == 40
    # description numbers now equal timetable idx (heartbeat == report numbering)
    assert "#18" in mdr.SCHEDULE_DESCRIPTIONS["13:15"]
    assert "#3" in mdr.SCHEDULE_DESCRIPTIONS["09:30"]
    assert "#26" in mdr.SCHEDULE_DESCRIPTIONS["15:15"]
    # no hard-coded /25 remains in render sites
    import trading_automation_engine as tae
    src = inspect.getsource(tae.CanonicalReportAssembler.assemble_report)
    assert "/ 25" not in src and "_day_total" in src


# ------------------------------------------------------------------ SA-14
def test_sa14_handler_guards_in_source():
    import mobile_desktop_runner as mdr
    src = inspect.getsource(mdr.start_local_dashboard)
    assert "_host_only not in" in src                      # Host validation
    assert '"/" + clean_name' in src                       # normalised prefix check
    assert "ThreadingHTTPServer" in src                    # threaded server
    assert "self.path.startswith" not in src               # raw-path check gone


# ------------------------------------------------------------------ SA-16
def test_sa16_state_io_decoupled_and_unique_tmp(tmp_path):
    import state_io
    src = inspect.getsource(state_io)
    assert "import mobile_desktop_runner" not in src
    assert "uuid" in src
    p = tmp_path / "s.json"
    assert state_io.atomic_write_json(str(p), {"a": 1}) is True
    assert json.loads(p.read_text(encoding="utf-8")) == {"a": 1}
    assert not list(tmp_path.glob("*.tmp"))  # no temp litter on success
    # callback path fires on failure (bad dir)
    calls = []
    ok = state_io.atomic_write_json(str(tmp_path / "nope" / "s.json"), {"a": 1},
                                    retries=2, backoff=0.01,
                                    on_retry=lambda c, m, l: calls.append((c, l)))
    assert ok is False and calls and calls[-1][0] == "STATE_WRITE_FAILED"
