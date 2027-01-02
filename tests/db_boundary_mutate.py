"""P11: run explicitly, before db_boundary_check.py, by test_db_isolation.py."""
import portfolio_manager as pm


def test_mutate_the_shared_db():
    pm.portfolio.update_spot("RELIANCE", 1220.0)
    assert pm.portfolio.db_path and any(
        s["ticker"] == "RELIANCE" and s["current_spot"] == 1220.0 for s in pm.portfolio.get_heavyweights())
