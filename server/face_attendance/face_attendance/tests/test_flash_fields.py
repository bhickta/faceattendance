import importlib.util
from pathlib import Path

MODULE_PATH = Path(__file__).resolve().parents[1] / "flash_fields.py"
spec = importlib.util.spec_from_file_location("flash_fields", MODULE_PATH)
flash_fields = importlib.util.module_from_spec(spec)
spec.loader.exec_module(flash_fields)


def test_legacy_event_produces_empty_evidence_fields():
    result = flash_fields.sanitize_flash_fields({"event_id": "e1", "person_id": "P1"})
    assert set(result) == set(flash_fields.FLASH_FIELD_NAMES)
    assert all(value is None for value in result.values())


def test_valid_flash_fields_are_kept():
    group_id = "c3707a83-1901-4a67-bf89-cc335dd79f9b"
    result = flash_fields.sanitize_flash_fields(
        {
            "capture_mode": "flash",
            "capture_group_id": group_id,
            "group_size": 3,
            "track_age_ms": 1200,
            "frames_used": 4,
            "escalated": True,
            "direction_source": "toggle",
            "shadow_decision": "same",
        }
    )
    assert result == {
        "capture_mode": "FLASH",
        "capture_group_id": group_id,
        "group_size": 3,
        "track_age_ms": 1200,
        "frames_used": 4,
        "escalated": True,
        "direction_source": "TOGGLE",
        "shadow_decision": "SAME",
    }


def test_invalid_values_become_empty_without_raising():
    result = flash_fields.sanitize_flash_fields(
        {
            "capture_mode": "FAST",
            "capture_group_id": "not-a-uuid",
            "group_size": 99,
            "track_age_ms": -5,
            "frames_used": 0,
            "escalated": "yes",
            "direction_source": "GUESS",
        }
    )
    assert all(value is None for value in result.values())


def test_bounds_and_types():
    assert flash_fields.sanitize_flash_fields({"track_age_ms": 0})["track_age_ms"] == 0
    assert flash_fields.sanitize_flash_fields({"track_age_ms": 60_000})["track_age_ms"] == 60_000
    assert flash_fields.sanitize_flash_fields({"track_age_ms": 60_001})["track_age_ms"] is None
    assert flash_fields.sanitize_flash_fields({"group_size": 8})["group_size"] == 8
    assert flash_fields.sanitize_flash_fields({"group_size": 9})["group_size"] is None
    assert flash_fields.sanitize_flash_fields({"frames_used": 20})["frames_used"] == 20
    assert flash_fields.sanitize_flash_fields({"frames_used": "3"})["frames_used"] == 3
    assert flash_fields.sanitize_flash_fields({"frames_used": 3.5})["frames_used"] is None
    assert flash_fields.sanitize_flash_fields({"frames_used": True})["frames_used"] is None
    assert flash_fields.sanitize_flash_fields({"capture_group_id": "C3707A83-1901-4A67-BF89-CC335DD79F9B"})[
        "capture_group_id"
    ] == "c3707a83-1901-4a67-bf89-cc335dd79f9b"
