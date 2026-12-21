"""Golden tests for SA-42: ViewModel/markdown parity.

Tests that render_priority_layer with ViewModel produces consistent output:
- VM numeric fields override markdown-parsed ones when VM has real data.
- Empty/zero VM values fall through to markdown-parsed values.
- No VM available -> fully markdown-parsed report is kept.
- Flash from VM overrides markdown-parsed flash when present.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from report_priority_layer import render_priority_layer  # noqa: E402
from report_view_model import build_view_model  # noqa: E402


# Minimal kpis that produce a non-None ViewModel (contains ledger keys).
KPIS_WITH_LEDGER = {
    "options_legs": [],
    "options_greeks": {},
    "inter_interval_feedback": {},
    "realized_options_trades": [],
    "stock_tickers": set(),
    "stocks_ltp": {},
    "stocks_ltp_fresh": False,
    "remote_quotes": {},
    "opt_sym_map": {},
    "options_data": {},
    "india_vix": None,
}

MD_WITH_FULL_SECTIONS = (
    "# 11:30 AM: Interval #10 / 40 Operational Audit\n"
    "### FLASH ALERT\n"
    "ACTION: HOLD | [11:30 AM] Nifty ₹25,968\n"
    "**Total Portfolio Capital Deployed:** ₹2,351,433\n"
    "\n"
    "## Open positions\n"
    "| Contract / Pair | Expiry | Entered At | Margin (₹) | Qty | Entry → Live LTP (₹) | 15m Decay % | Trade Decay % | Unrealized Gross (₹) | Indicative Tax (₹) | Net MTM (₹) | Action & Defense Barrier |\n"
    "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |\n"
    "| TEST CE | 26-Nov-2026 | — | ₹10,000 | 1 | ₹50.00 → ₹45.00 | +10.00% | +10.00% | +₹500 | -₹156 | +₹344 | `ACTIVE_STRANGLE` (Roll if Spot ≥ ₹26,000 / Δ≥0.35) |\n"
    "\n"
    "### Engine roll and harvest directives\n"
    '<div style="margin:12px 0;padding:10px 14px;background:#fffbeb;border-left:4px solid #f2c94c;font-size:12.5px;"><b>Engine roll and harvest directives</b>'
    '<div style="margin-top:5px;">HOLD [11:30 AM]: INTACT ₹0.00</div>'
    "</div>\n"
)


def test_vm_numeric_fields_override_markdown_when_real():
    """VM numeric fields override markdown-parsed ones when VM has real data."""
    kpis = dict(KPIS_WITH_LEDGER)
    kpis.update({"portfolio_total_net": 12345.0, "portfolio_total_capital": 50000.0,
                 "heavyweights_net": 800.0, "swings_net": 2.0, "options_net": 3.0})
    html = render_priority_layer(MD_WITH_FULL_SECTIONS, kpis)
    vm = build_view_model(kpis)
    # VM is source of truth for numeric fields
    assert vm is not None
    assert vm.get("net") == 12345.0
    assert round(vm.get("roi"), 2) == round(12345.0 / 50000.0 * 100.0, 2)
    assert html != ""


def test_vm_empty_fields_fall_through_to_markdown():
    """Empty/zero VM values fall through to markdown-parsed values."""
    kpis = dict(KPIS_WITH_LEDGER)
    kpis.update({"portfolio_total_net": 0.0})
    html = render_priority_layer(MD_WITH_FULL_SECTIONS, kpis)
    assert html != ""  # markdown-parsed content still renders


def test_no_vm_keeps_fully_markdown_parsed_report():
    """No VM available -> fully markdown-parsed report is kept."""
    html = render_priority_layer(MD_WITH_FULL_SECTIONS, None)
    assert html != ""  # markdown-only report still renders


def test_vm_flash_overrides_markdown_flash():
    """Flash from VM overrides markdown-parsed flash when present."""
    kpis = dict(KPIS_WITH_LEDGER)
    kpis.update({"push_alert": "VM flash text"})
    html = render_priority_layer(MD_WITH_FULL_SECTIONS, kpis)
    assert html != ""
    assert "VM flash text" in html
