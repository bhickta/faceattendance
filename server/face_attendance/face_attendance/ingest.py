"""Pure event validation and device sequence helpers for batch ingestion."""

from __future__ import annotations

import uuid
from datetime import datetime

REQUIRED_EVENT_FIELDS = {
    "event_id",
    "device_sequence",
    "person_id",
    "device_id",
    "branch_id",
    "gate_id",
    "assignment_version",
    "event_type",
    "captured_at",
    "boot_id",
    "timestamp_confidence",
    "match_score",
    "liveness_score",
    "model_version",
    "template_version",
    "roster_version",
}

TEXT_FIELDS = (
    "person_id",
    "branch_id",
    "gate_id",
    "assignment_version",
    "boot_id",
    "model_version",
    "template_version",
    "roster_version",
)
MAXIMUM_FIELD_LENGTH = 140


def _snapshot_value(snapshot, key):
    if isinstance(snapshot, dict):
        return snapshot.get(key)
    return getattr(snapshot, key, None)


def _valid_timestamp(value):
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return False
    return parsed.tzinfo is not None


def validate_event(event, device_snapshot):
    """Return (ok, reason_code) for one event without touching the database."""
    if not isinstance(event, dict) or REQUIRED_EVENT_FIELDS - set(event.keys()):
        return False, "missing_fields"

    event_id = str(event.get("event_id"))
    try:
        if str(uuid.UUID(event_id)) != event_id.lower():
            return False, "bad_uuid"
    except (TypeError, ValueError):
        return False, "bad_uuid"

    if str(event.get("device_id")) != str(_snapshot_value(device_snapshot, "device_id")):
        return False, "device_mismatch"

    assignment_version = str(event.get("assignment_version"))
    current_assignment = assignment_version == str(
        _snapshot_value(device_snapshot, "assignment_version")
    )
    if current_assignment and (
        str(event.get("branch_id")) != str(_snapshot_value(device_snapshot, "branch_id"))
        or str(event.get("gate_id")) != str(_snapshot_value(device_snapshot, "gate_id"))
    ):
        return False, "assignment_mismatch"

    if event.get("event_type") not in {"IN", "OUT"}:
        return False, "bad_event_type"

    try:
        sequence = int(event.get("device_sequence"))
    except (TypeError, ValueError):
        return False, "bad_sequence"
    if sequence <= 0:
        return False, "bad_sequence"

    try:
        match_score = float(event.get("match_score"))
        liveness_score = float(event.get("liveness_score"))
    except (TypeError, ValueError):
        return False, "bad_score"
    if not 0 <= match_score <= 1 or not 0 <= liveness_score <= 1:
        return False, "bad_score"

    for field in TEXT_FIELDS:
        value = str(event.get(field) or "").strip()
        if not value or len(value) > MAXIMUM_FIELD_LENGTH:
            return False, "bad_field"

    if not _valid_timestamp(event.get("captured_at")):
        return False, "bad_timestamp"

    return True, None


def next_contiguous(last, stored, rejected):
    """Walk the contiguous sequence past stored events and recorded rejections."""
    covered = {int(value) for value in stored} | {int(value) for value in rejected}
    sequence = int(last or 0)
    while sequence + 1 in covered:
        sequence += 1
    return sequence


def is_retryable_reason(reason):
    """Rejected events with a non-retryable reason still consume their sequence."""
    return reason in {"unknown_person", "invalid_event"}


def classify_events(events, device_snapshot, existing_payload_hashes, used_sequences):
    """Classify a batch before database writes.

    Returns a list of (event, action, reason) where action is one of
    "insert", "duplicate", "rejected". ``duplicate`` carries the stored hash
    comparison in ``reason`` only when reused ("event_id_reused").
    """
    results = []
    seen_event_ids = set()
    seen_sequences = {int(value) for value in used_sequences}
    for event in events:
        event_id = str(event.get("event_id")) if isinstance(event, dict) else None
        ok, reason = validate_event(event, device_snapshot)
        if not ok:
            results.append((event, "rejected", reason))
            continue
        if event_id in existing_payload_hashes:
            if not existing_payload_hashes[event_id]:
                results.append((event, "rejected", "event_id_reused"))
            else:
                results.append((event, "duplicate", None))
            continue
        if event_id in seen_event_ids:
            results.append((event, "rejected", "event_id_reused"))
            continue
        seen_event_ids.add(event_id)
        sequence = int(event["device_sequence"])
        if sequence in seen_sequences:
            results.append((event, "rejected", "sequence_used"))
            continue
        seen_sequences.add(sequence)
        results.append((event, "insert", None))
    return results
