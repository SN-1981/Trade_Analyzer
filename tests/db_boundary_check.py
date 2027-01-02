"""P11: run explicitly, after db_boundary_mutate.py, by test_db_isolation.py."""
import portfolio_manager as pm


def test_next_module_sees_the_seed():
    row = next(s for s in pm.portfolio.get_heavyweights() if s["ticker"] == "RELIANCE")
    assert row["current_spot"] > row["safe_floor"] and row["status"] == "INTACT"
