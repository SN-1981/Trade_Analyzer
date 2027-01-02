"""P11: loaded with `-p db_probe_plugin` in a child pytest to report where the DB got bound."""
import json
import os
import sys


def pytest_runtest_logreport(report):
    out = os.getenv("P11_PROBE_OUT")
    pm = sys.modules.get("portfolio_manager")
    if not out or pm is None or report.when != "call":
        return
    inst = pm.portfolio.__dict__.get("_instance")
    with open(out, "a", encoding="utf-8") as fh:
        row = {"test": report.nodeid, "db_path": pm.DB_PATH, "singleton": inst and inst.db_path}
        fh.write(json.dumps(row) + "\n")
