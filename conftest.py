"""P11: test isolation from the daemon's live files.

At the repo root, not in tests/, because pytest.ini also collects enhancements/, which never
loads tests/conftest.py. pytest imports this file before any test module, so the env vars are
in place before portfolio_manager freezes DB_PATH.
"""
import os
import sys
import tempfile

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "tests"))
import db_isolation_support as isolation  # noqa: E402

os.environ.setdefault("LOGS_BASE_DIR", tempfile.mkdtemp(prefix="sutrana_test_logs_"))
isolation.bind_test_db()
isolation.install_guard()


@pytest.fixture(scope="session")
def golden_db(tmp_path_factory):
    """Freshly seeded DB that no test writes to."""
    path = str(tmp_path_factory.mktemp("golden") / "golden_portfolio.db")
    try:
        from portfolio_manager import PortfolioManager
        PortfolioManager(db_path=path)
    except Exception as exc:  # fail-soft: restore() logs and skips a missing seed
        isolation._log.warning("P11: could not seed the golden DB: %s", exc)
    return path


@pytest.fixture(autouse=True, scope="module")
def _pristine_portfolio_db(golden_db, tmp_path_factory):
    """Each test module starts from the seed, whatever ran before it."""
    # Our own session DB is reset in place, so PortfolioManager() and the frozen DB_PATH
    # constants are pristine too. A developer-set DB is never overwritten.
    target = isolation.owned_db() or str(tmp_path_factory.mktemp("module_db") / "portfolio.db")
    if isolation.restore(golden_db, target):
        try:
            from portfolio_manager import get_portfolio
            get_portfolio().db_path = target  # on the resolved instance, not the lazy proxy
        except Exception as exc:
            isolation._log.warning("P11: singleton rebind skipped: %s", exc)
    yield


@pytest.fixture(autouse=True)
def _isolated_runtime_files(monkeypatch, tmp_path_factory):
    """The bridge feed, scheduler state and leg history the running daemon reads."""
    import kite_mcp_server
    import mobile_desktop_runner as mdr
    import sector_family

    live = tmp_path_factory.mktemp("runtime")
    # kite_mcp_server looks for the feed next to its own __file__
    monkeypatch.setattr(kite_mcp_server, "__file__", str(live / "kite_mcp_server.py"))
    monkeypatch.setattr(mdr, "MCP_BRIDGE_PATH", str(live / "mcp_live_feed.json"))
    monkeypatch.setattr(mdr, "STATE_DIR", str(live))
    monkeypatch.setattr(sector_family, "STATE_FILE", str(live / "sector_family.json"))
    monkeypatch.setenv("SUTRANA_LEG_HISTORY_PATH", str(live / "leg_history.json"))
    monkeypatch.setenv("SUTRANA_ROLL_GATE_LOG_DIR", str(live))
