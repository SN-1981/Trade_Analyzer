# SuTrAna Task-Level Breakdown: SA-42 / SA-43 / SA-44 / Shell Integration Fixes

**Review window:** 20 Dec 2026 reviews (as captured in Trade_Analyzer_Code_Review_2026-12-20.md)  
**Commit:** `60436ca` - SA-44 outbox/retry integration; SA-42 ViewModel-first reporting consolidation; SA-43 exchange_specs thresholds fallback; shell integration fixes

---

## SA-42 - Consolidate one-minute report on canonical ViewModel (P1)

**Goal** - Make the typed ViewModel the sole contract for the one-minute report, retire the prototype HTML-scraping path, and add golden tests that verify parity between ViewModel and markdown output.

### What was done

| Item | Detail |
|------|--------|
| ViewModel-first logic | `report_priority_layer.render_priority_layer` builds a ViewModel via `build_view_model()` and overwrites `D[_k]` fields with VM values whenever they are non-empty/non-zero. VM is the source of truth for numeric KPI fields (`net`, `roi`, `cap`, `gross`, `tax`, `pil`, `sw`, `fno`, ...). |
| `report_view_model.py` - `build_view_model()` | Kept unchanged apart from import fallback (see SA-43). |
| Golden test file | `tests/test_golden_viewmodel_consolidation.py` (new) - 4 tests covering VM numeric override, empty/zero fall-through, no-VM markdown path, and VM flash override. |
| Import fix | `report_view_model.py` wraps `from exchange_specs import roll_threshold_nifty, roll_threshold_banknifty` in `try/except` with defaults 125.0 / 350.0 for legacy baseline. |
| Compilation | All 8 modified files compile cleanly; 0 ruff F821 errors. |

### Remaining / follow-up

- Full test suite still passes (`pytest --ignore=enhancements`: 311 passed, 2 pre-existing SA-43/SA-44 drifts).
- Add broader parity tests (HTML vs Markdown) as prototype renderer is retired.

---
