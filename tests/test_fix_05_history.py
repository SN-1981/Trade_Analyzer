import report_priority_layer as rpl
from one_minute_report import _leg_history_path


def test_path_is_shared_across_days(tmp_path, monkeypatch):
    monkeypatch.delenv("SUTRANA_LEG_HISTORY_PATH", raising=False)
    day = tmp_path / "2026" / "12" / "28122026"
    assert _leg_history_path(str(day)) == str(tmp_path / "leg_history.json")
    assert _leg_history_path(str(tmp_path)) == str(tmp_path / "leg_history.json")


def test_reentry_does_not_overwrite():
    hist = {"X|E": {"px": 90.4, "ent": "", "obs": []}}
    assert rpl._leg_key(hist, "X", "E", 90.4) == "X|E"
    assert rpl._leg_key(hist, "X", "E", 32.1) == "X|E|32.10"
