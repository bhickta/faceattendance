import importlib.util
import json
from pathlib import Path

MODULE_PATH = Path(__file__).resolve().parents[1] / "jobs.py"
spec = importlib.util.spec_from_file_location("jobs", MODULE_PATH)
jobs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(jobs)


def test_time_boxed_stops_on_zero():
    calls = []
    assert jobs.time_boxed(10, lambda: calls.append(1) or 0) == 0
    assert len(calls) == 1


def test_time_boxed_spends_until_budget():
    now = [0.0]

    def clock():
        return now[0]

    def step():
        now[0] += 3.0
        return 2

    assert jobs.time_boxed(10, step, clock=clock) == 8
    assert now[0] == 12.0


def test_time_boxed_injects_clock_and_handles_empty():
    assert jobs.time_boxed(5, lambda: 0) == 0


def test_backlog_status_thresholds_and_boundaries():
    assert jobs.backlog_status({}, {}) == "ok"
    assert jobs.backlog_status(
        {
            "delivery_backlog": 5,
            "oldest_pending_delivery_age_seconds": 900,
            "events_awaiting_checkin_age_seconds": 300,
            "purge_backlog_rows": 0,
        },
        {"purge_backlog_rows": 100},
    ) == "ok"
    assert jobs.backlog_status(
        {"oldest_pending_delivery_age_seconds": 901}, {"purge_backlog_rows": 100}
    ) == "degraded"
    assert jobs.backlog_status(
        {"events_awaiting_checkin_age_seconds": 301}, {"purge_backlog_rows": 100}
    ) == "degraded"
    assert jobs.backlog_status({"purge_backlog_rows": 101}, {"purge_backlog_rows": 100}) == "degraded"


def test_build_batch_payload_keeps_single_event_bytes():
    row = {
        "event_id": "e1",
        "person_id": "P1",
        "employee_id": "EMP1",
        "device_id": "D1",
        "branch_id": "B1",
        "gate_id": "G1",
        "event_type": "IN",
        "captured_at": "2026-01-01T08:00:00+00:00",
        "received_at": "2026-01-01 08:00:01",
        "timestamp_confidence": "TRUSTED",
    }
    legacy = json.dumps({"schema_version": 1, **row}, sort_keys=True, separators=(",", ":")).encode()
    assert jobs.build_batch_payload([row], 1) == legacy
    batch = json.loads(jobs.build_batch_payload([row, {**row, "event_id": "e2"}], 1))
    assert batch["schema_version"] == 1
    assert [item["event_id"] for item in batch["events"]] == ["e1", "e2"]


def test_golden_single_event_webhook_bytes_match_legacy_payload():
    row = {
        "event_id": "c3707a83-1901-4a67-bf89-cc335dd79f9b",
        "person_id": "EMP-1",
        "employee_id": "EMP001",
        "device_id": "KIOSK-1",
        "branch_id": "BR-1",
        "gate_id": "GATE-1",
        "event_type": "IN",
        "captured_at": "2026-12-19T08:57:21+05:30",
        "received_at": "2026-12-19 08:57:25",
        "timestamp_confidence": "TRUSTED",
    }
    legacy = json.dumps(
        {
            "schema_version": 1,
            "event_id": row["event_id"],
            "person_id": row["person_id"],
            "employee_id": row["employee_id"],
            "device_id": row["device_id"],
            "branch_id": row["branch_id"],
            "gate_id": row["gate_id"],
            "event_type": row["event_type"],
            "captured_at": row["captured_at"],
            "received_at": row["received_at"],
            "timestamp_confidence": row["timestamp_confidence"],
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    assert jobs.build_batch_payload([row], 1) == legacy
    assert len(jobs.idempotency_key_for_batch([row])) == 64


def test_purge_backlog_threshold_is_three_days_of_volume():
    assert jobs.purge_backlog_threshold(100) == 300
    assert jobs.purge_backlog_threshold(None) == 0
    assert jobs.backlog_status(
        {"purge_backlog_rows": 301}, {"purge_backlog_rows": jobs.purge_backlog_threshold(100)}
    ) == "degraded"


def test_claim_chunks_and_purge_planner():
    assert jobs.claim_chunks(["a", "b", "c", "d", "e"], 2) == [["a", "b"], ["c", "d"], ["e"]]
    assert jobs.claim_chunks([], 5) == []
    assert jobs.plan_purge_chunk(["a", "b", "c"], {"b"}) == ["a", "c"]
    assert jobs.plan_purge_chunk([], {"a"}) == []
    assert jobs.idempotency_key_for_batch([{"event_id": "e1"}]) == jobs.idempotency_key_for_batch(
        [{"event_id": "e1"}]
    )
