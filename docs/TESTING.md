# SuTrAna — Testing

## Test Suite
- File: `tests/test_sutrana.py`
- Run: `python -m unittest discover -s tests -p "test_*.py" -v`
- Current: 26 tests, 25 passing, 1 failing

## Test Coverage
| Test | Area |
|------|------|
| test_01 | Holiday calendar integrity |
| test_02 | IST trading days counter |
| test_03 | Lot sizes & P&L math |
| test_04 | Push alert byte ceiling |
| test_05 | Portfolio baskets capacity |
| test_06 | Options first-class schema |
| test_07 | MCP failover & staleness honesty |
| test_08 | Top-10 baskets table generation |
| test_09 | LLM telemetry logging |
| test_10 | Inter-interval feedback loop |
| test_11 | Startup seeding & afterhours tape (KNOWN FAIL: bridge None outside market hours) |
| test_12 | Email trigger criteria |
| test_13 | Index pillars, tax, options directives |
| test_14 | Technical indicators engine |
| test_15 | Options Greeks engine |
| test_16 | Report table totals & bottom appendix |
| test_17 | Derivatives engine & surface |
| test_18 | Adaptive thresholds Fibonacci |
| test_19 | Forecast engine & closed-loop learning |
| test_20 | SQLite zero-loss migration |
| test_25 | Proactive roll triggers & realized ledger |

## Known Failure
- `test_11_startup_seeding_and_afterhours_tape`: `bridge is None` — Kite/MCP unavailable outside market hours. Not a code bug; expected behavior.
'
