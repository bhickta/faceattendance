import importlib.util
from pathlib import Path

MODULE_PATH = Path(__file__).resolve().parents[1] / "ingest.py"
spec = importlib.util.spec_from_file_location("ingest", MODULE_PATH)
ingest = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ingest)

SNAPSHOT = {
    "device_id": "DEV-1",
    "branch_id": "BR-1",
    "gate_id": "GATE-1",
    "assignment_version": "1",
}


def valid_event(**overrides):
    event = {
        "event_id": "c3707a83-1901-4a67-bf89-cc335dd79f9b",
        "device_sequence": 1,
        "person_id": "P1",
        "device_id": "DEV-1",
        "branch_id": "BR-1",
        "gate_id": "GATE-1",
        "assignment_version": "1",
        "event_type": "IN",
        "captured_at": "2026-12-19T08:57:21+05:30",
        "boot_id": "boot-1",
        "timestamp_confidence": "TRUSTED",
        "match_score": 0.81,
        "liveness_score": 0.95,
        "model_version": "m1",
        "template_version": "t1",
        "roster_version": "r1",
    }
    event.update(overrides)
    return event


def test_valid_event_passes():
    assert ingest.validate_event(valid_event(), SNAPSHOT) == (True, None)


def test_missing_fields():
    event = valid_event()
    del event["person_id"]
    assert ingest.validate_event(event, SNAPSHOT) == (False, "missing_fields")


def test_bad_uuid():
    assert ingest.validate_event(valid_event(event_id="not-a-uuid"), SNAPSHOT) == (False, "bad_uuid")
    upper = valid_event(event_id="C3707A83-1901-4A67-BF89-CC335DD79F9B")
    ok, _ = ingest.validate_event(upper, SNAPSHOT)
    assert ok is True


def test_device_and_assignment_mismatch():
    assert ingest.validate_event(valid_event(device_id="OTHER"), SNAPSHOT) == (
        False,
        "device_mismatch",
    )
    assert ingest.validate_event(valid_event(branch_id="OTHER"), SNAPSHOT) == (
        False,
        "assignment_mismatch",
    )
    # A stale assignment does not block branch/gate mismatch validation.
    assert ingest.validate_event(valid_event(assignment_version="2", branch_id="OTHER"), SNAPSHOT)[0]


def test_event_type_sequence_and_scores():
    assert ingest.validate_event(valid_event(event_type="CHECK_IN"), SNAPSHOT) == (
        False,
        "bad_event_type",
    )
    assert ingest.validate_event(valid_event(device_sequence=0), SNAPSHOT) == (
        False,
        "bad_sequence",
    )
    assert ingest.validate_event(valid_event(match_score=1.2), SNAPSHOT) == (False, "bad_score")
    assert ingest.validate_event(valid_event(liveness_score=-0.1), SNAPSHOT) == (
        False,
        "bad_score",
    )


def test_field_lengths_and_timestamp():
    assert ingest.validate_event(valid_event(boot_id="x" * 141), SNAPSHOT) == (False, "bad_field")
    assert ingest.validate_event(valid_event(boot_id=" "), SNAPSHOT) == (False, "bad_field")
    assert ingest.validate_event(valid_event(captured_at="2026-12-19 08:00:00"), SNAPSHOT) == (
        False,
        "bad_timestamp",
    )
    assert ingest.validate_event(valid_event(captured_at="not-a-date"), SNAPSHOT) == (
        False,
        "bad_timestamp",
    )


def test_next_contiguous_handles_gaps_stored_and_rejected():
    assert ingest.next_contiguous(0, set(), set()) == 0
    assert ingest.next_contiguous(0, {1, 2}, set()) == 2
    assert ingest.next_contiguous(0, {1}, {2}) == 2
    assert ingest.next_contiguous(0, {1}, {2, 4}) == 2
    assert ingest.next_contiguous(0, {1, 3}, {2, 4}) == 4
    assert ingest.next_contiguous(3, {4}, {1, 2}) == 4


def test_classify_events_dedupes_and_rejects():
    events = [
        valid_event(),
        valid_event(),  # duplicate event id within the same batch
        valid_event(event_id="11111111-1111-4111-8111-111111111111", device_sequence=2, person_id="P2"),
        valid_event(event_id="22222222-2222-4222-8222-222222222222", device_sequence=1, person_id="P3"),
    ]
    results = ingest.classify_events(
        events,
        SNAPSHOT,
        existing_payload_hashes={},
        used_sequences=set(),
    )
    assert [action for _, action, _ in results] == ["insert", "rejected", "insert", "rejected"]
    assert results[1][2] == "event_id_reused"
    assert results[3][2] == "sequence_used"
    existing = {"c3707a83-1901-4a67-bf89-cc335dd79f9b": True}
    duplicate = ingest.classify_events([valid_event()], SNAPSHOT, existing, set())
    assert duplicate[0][1] == "duplicate"
    reused = ingest.classify_events(
        [valid_event()],
        SNAPSHOT,
        {"c3707a83-1901-4a67-bf89-cc335dd79f9b": False},
        set(),
    )
    assert reused[0][1:3] == ("rejected", "event_id_reused")


def test_reconcile_eligibility_skips_fresh_rows():
    from datetime import datetime, timedelta

    now = datetime(2026, 12, 19, 12, 0, 0)
    assert ingest.reconcile_eligible(now - timedelta(seconds=31), now) is True
    assert ingest.reconcile_eligible(now - timedelta(seconds=29), now) is False
    assert ingest.reconcile_eligible(None, now) is False
    assert ingest.reconcile_cutoff(now) == now - timedelta(seconds=30)


def test_rejected_sequence_recording_reasons():
    assert ingest.should_record_rejected_sequence("unknown_person") is True
    assert ingest.should_record_rejected_sequence("bad_score") is True
    assert ingest.should_record_rejected_sequence("event_id_reused") is False
    assert ingest.should_record_rejected_sequence("sequence_used") is False
