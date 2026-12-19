"""Event validation, sequence helpers and batch ingestion follow-up jobs.

Findings from reading Face Attendance Event and immutability before moving
follow-ups out of the request path:
- FaceAttendanceEvent.autoname sets name = event_id (no other naming side effect).
- Its validate() only checks immutable fields on existing documents; a new row
  has no validation side effects, so bulk_insert produces the same columns.
- hooks.py registered after_insert -> webhook.create_deliveries; this story
  removes that hook and calls process_followups after commit instead.
- before_cancel and on_trash call immutability.reject_mutation, which blocks
  non-System-Manager changes unless frappe.flags.face_attendance_maintenance
  is set; inserts are unaffected and the immutability guard is untouched.
- payload_hash is sha256 of canonical sorted compact JSON; sanitising fields
  later must happen after the hash is computed.
"""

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


PERMANENT_REJECTION_REASONS = {
    "unknown_person",
    "invalid_event",
    "bad_uuid",
    "device_mismatch",
    "assignment_mismatch",
    "bad_event_type",
    "bad_sequence",
    "bad_score",
    "bad_field",
    "bad_timestamp",
}


def should_record_rejected_sequence(reason):
    return reason in PERMANENT_REJECTION_REASONS


def reconcile_cutoff(now, grace_seconds=30):
    from datetime import timedelta

    return now - timedelta(seconds=grace_seconds)


def reconcile_eligible(creation, now, grace_seconds=30):
    return creation is not None and creation < reconcile_cutoff(now, grace_seconds)


def process_followups(event_ids):
    """Create webhook deliveries and Employee Checkins after the event commit."""
    import frappe

    if not event_ids:
        return
    from frappe.utils import now_datetime

    placeholders = ", ".join(["%s"] * len(event_ids))
    rows = frappe.db.sql(
        f"""select name, event_id, employee, device, event_type, captured_at,
                   disposition, employee_checkin
            from `tabFace Attendance Event`
            where name in ({placeholders}) and disposition = 'Accepted'""",
        tuple(event_ids),
        as_dict=True,
    )
    if not rows:
        return

    destinations = frappe.get_all("Integration Destination", filters={"enabled": 1}, pluck="name")
    if destinations:
        event_names = [row.name for row in rows]
        placeholders = ", ".join(["%s"] * len(event_names))
        existing = {
            (item.event, item.destination)
            for item in frappe.db.sql(
                f"""select event, destination from `tabAttendance Delivery`
                    where event in ({placeholders})""",
                tuple(event_names),
                as_dict=True,
            )
        }
        now = now_datetime()
        rows_to_insert = []
        for row in rows:
            for destination in destinations:
                if (row.name, destination) in existing:
                    continue
                rows_to_insert.append(
                    (
                        frappe.generate_hash(length=10),
                        row.name,
                        destination,
                        "Pending",
                        now,
                        now,
                        now,
                        "Administrator",
                        "Administrator",
                        0,
                        0,
                    )
                )
        if rows_to_insert:
            try:
                frappe.db.bulk_insert(
                    "Attendance Delivery",
                    fields=[
                        "name",
                        "event",
                        "destination",
                        "status",
                        "next_attempt_at",
                        "creation",
                        "modified",
                        "owner",
                        "modified_by",
                        "docstatus",
                        "idx",
                    ],
                    values=rows_to_insert,
                    ignore_duplicates=True,
                )
            except TypeError:
                frappe.db.bulk_insert(
                    "Attendance Delivery",
                    fields=[
                        "name",
                        "event",
                        "destination",
                        "status",
                        "next_attempt_at",
                        "creation",
                        "modified",
                        "owner",
                        "modified_by",
                        "docstatus",
                        "idx",
                    ],
                    values=rows_to_insert,
                )

    authority = frappe.db.get_single_value("Face Attendance Settings", "attendance_authority")
    if authority == "External Authority":
        return
    for row in rows:
        try:
            create_checkin(row)
        except Exception:
            frappe.log_error(frappe.get_traceback(), f"Face Attendance followup {row.name}")


def create_checkin(event):
    """Idempotently project one accepted event to Employee Checkin."""
    import frappe

    def value(field):
        if isinstance(event, dict):
            return event.get(field)
        return getattr(event, field, None)

    event_name = value("name") or value("event_id")
    event_id = value("event_id")
    existing = frappe.db.get_value(
        "Employee Checkin", {"face_attendance_event_id": event_id}, "name"
    )
    if existing:
        frappe.db.set_value(
            "Face Attendance Event",
            event_name,
            "employee_checkin",
            existing,
            update_modified=False,
        )
        return existing
    checkin = frappe.get_doc(
        {
            "doctype": "Employee Checkin",
            "employee": value("employee"),
            "time": value("captured_at"),
            "log_type": value("event_type"),
            "device_id": value("device"),
            "face_attendance_event_id": event_id,
        }
    ).insert(ignore_permissions=True)
    frappe.db.set_value(
        "Face Attendance Event",
        event_name,
        "employee_checkin",
        checkin.name,
        update_modified=False,
    )
    return checkin.name
