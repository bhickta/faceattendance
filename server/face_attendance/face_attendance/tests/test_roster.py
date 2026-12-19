import importlib.util
from pathlib import Path

MODULE_PATH = Path(__file__).resolve().parents[1] / "roster.py"
spec = importlib.util.spec_from_file_location("roster", MODULE_PATH)
roster = importlib.util.module_from_spec(spec)
spec.loader.exec_module(roster)


def test_select_mode_unchanged_is_cheap_path():
    assert roster.select_roster_mode("3:2", 3, 2, 1, 1) == ("unchanged", "3:2")


def test_select_mode_full_for_unknown_or_too_old_version():
    assert roster.select_roster_mode(None, 3, 2, 0, 0) == ("full", "3:2")
    assert roster.select_roster_mode("legacy-sha", 3, 2, 0, 0) == ("full", "3:2")
    assert roster.select_roster_mode("1:2", 3, 2, 2, 0) == ("full", "3:2")
    assert roster.select_roster_mode("3:0", 3, 2, 0, 2) == ("full", "3:2")
    assert roster.select_roster_mode("9:2", 3, 2, 0, 0) == ("full", "3:2")


def test_select_mode_delta_when_version_within_log():
    assert roster.select_roster_mode("2:2", 3, 2, 2, 0) == ("delta", "3:2")
    assert roster.select_roster_mode("2:1", 3, 2, 2, 1) == ("delta", "3:2")


def test_page_slice_uses_limit_plus_one():
    rows = [{"name": f"T{i}"} for i in range(1, 7)]
    page, cursor = roster.page_slice(rows, 5)
    assert [row["name"] for row in page] == ["T1", "T2", "T3", "T4", "T5"]
    assert cursor == "T5"
    page, cursor = roster.page_slice(rows[:5], 5)
    assert len(page) == 5
    assert cursor is None


def test_latest_actions_keeps_last_action_per_person():
    assert roster.latest_actions(
        [
            {"person_id": "P1", "action": "Upsert"},
            {"person_id": "P1", "action": "Remove"},
            {"person_id": "P2", "action": "Upsert"},
        ]
    ) == {"P1": "Remove", "P2": "Upsert"}


def test_clamp_page_size():
    assert roster.clamp_page_size(None) == 500
    assert roster.clamp_page_size(0) == 1
    assert roster.clamp_page_size(9999) == 500


def test_roster_checksum_detects_drift_once():
    first = roster.roster_checksum("A", ["T2", "T1"])
    same = roster.roster_checksum("A", ["T1", "T2"])
    changed = roster.roster_checksum("A", ["T1"])
    assert first == same
    assert roster.needs_roster_bump(first, same) is False
    assert roster.needs_roster_bump(first, changed) is True
