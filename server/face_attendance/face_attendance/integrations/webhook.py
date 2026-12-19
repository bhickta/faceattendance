import hashlib
import hmac
import ipaddress
import socket
import time
from datetime import timedelta
from urllib.parse import urlparse

import frappe
import requests
from frappe.utils import add_to_date, now_datetime

from face_attendance import jobs as job_helpers

MAX_DELIVERIES_PER_RUN = 100
CLAIM_CHUNK_SIZE = 200
TIME_BUDGET_SECONDS = 50
MAXIMUM_BATCH_SIZE = 100
REQUEST_TIMEOUT_SECONDS = (5, 20)


def validate_public_https_url(value):
    parsed = urlparse(str(value))
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("Destination must be a credential-free HTTPS URL")
    if parsed.port not in (None, 443):
        raise ValueError("Destination must use HTTPS port 443")
    addresses = {item[4][0] for item in socket.getaddrinfo(parsed.hostname, 443, type=socket.SOCK_STREAM)}
    if not addresses:
        raise ValueError("Destination hostname did not resolve")
    for address in addresses:
        ip = ipaddress.ip_address(address)
        if not ip.is_global:
            raise ValueError("Destination must resolve only to public IP addresses")
    return parsed


def create_deliveries(doc, method=None):
    if doc.disposition != "Accepted":
        return
    destinations = frappe.get_all("Integration Destination", filters={"enabled": 1}, pluck="name")
    for destination in destinations:
        if frappe.db.exists("Attendance Delivery", {"event": doc.name, "destination": destination}):
            continue
        frappe.get_doc({
            "doctype": "Attendance Delivery",
            "event": doc.name,
            "destination": destination,
            "status": "Pending",
            "next_attempt_at": now_datetime(),
        }).insert(ignore_permissions=True)


def _claim_chunk():
    pending = frappe.db.sql(
        """select name from `tabAttendance Delivery`
           where status in ('Pending', 'Retry') and next_attempt_at <= %s
           order by next_attempt_at asc
           limit %s""",
        (now_datetime(), CLAIM_CHUNK_SIZE),
        as_dict=True,
    )
    names = [row.name for row in pending]
    if not names:
        return []
    claim_time = now_datetime()
    placeholders = ", ".join(["%s"] * len(names))
    frappe.db.sql(
        f"""update `tabAttendance Delivery`
            set status = 'Processing', modified = %s
            where name in ({placeholders}) and status in ('Pending', 'Retry')""",
        (claim_time, *names),
    )
    claimed = frappe.db.sql(
        f"""select name, destination from `tabAttendance Delivery`
            where name in ({placeholders}) and status = 'Processing' and modified = %s""",
        (*names, claim_time),
        as_dict=True,
    )
    return claimed


def process_due_deliveries():
    _recover_stalled_deliveries()

    def step():
        claimed = _claim_chunk()
        if not claimed:
            return 0
        by_destination = {}
        for row in claimed:
            by_destination.setdefault(row.destination, []).append(row.name)
        for destination, names in by_destination.items():
            for chunk in job_helpers.claim_chunks(names, MAXIMUM_BATCH_SIZE):
                frappe.enqueue(
                    "face_attendance.integrations.webhook.deliver_chunk",
                    queue="short",
                    destination_name=destination,
                    delivery_names=chunk,
                    enqueue_after_commit=True,
                )
        return len(claimed)

    return job_helpers.time_boxed(TIME_BUDGET_SECONDS, step)


def deliver_chunk(destination_name, delivery_names):
    if not delivery_names:
        return
    destination = frappe.get_doc("Integration Destination", destination_name)
    if not destination.enabled:
        for delivery in _deliveries(delivery_names):
            _finish(delivery, "Failed", error="destination_disabled")
        return
    try:
        validate_public_https_url(destination.endpoint_url)
    except (OSError, ValueError) as error:
        for delivery in _deliveries(delivery_names):
            _retry(delivery, str(error))
        return

    batch_size = max(1, min(int(destination.batch_size or 1), MAXIMUM_BATCH_SIZE))
    deliveries = _deliveries(delivery_names)
    payloads = _payload_rows([delivery.event for delivery in deliveries])
    for start in range(0, len(deliveries), batch_size):
        chunk = deliveries[start : start + batch_size]
        rows = [payloads[delivery.event] for delivery in chunk if delivery.event in payloads]
        if len(rows) != len(chunk):
            missing = [delivery.name for delivery in chunk if delivery.event not in payloads]
            for delivery_name in missing:
                _finish(_delivery_by_name(delivery_name), "Failed", error="event_missing")
            chunk = [delivery for delivery in chunk if delivery.event in payloads]
            if not chunk:
                continue
        body = job_helpers.build_batch_payload(rows, 1)
        timestamp = str(int(time.time()))
        secret = destination.get_password("signing_secret").encode()
        signature = hmac.new(secret, timestamp.encode() + b"." + body, hashlib.sha256).hexdigest()
        idempotency_key = (
            chunk[0].event if len(chunk) == 1 else job_helpers.idempotency_key_for_batch(rows)
        )
        try:
            response = requests.post(
                destination.endpoint_url,
                data=body,
                headers={
                    "Content-Type": "application/json",
                    "X-Face-Attendance-Timestamp": timestamp,
                    "X-Face-Attendance-Signature": f"sha256={signature}",
                    "Idempotency-Key": idempotency_key,
                },
                timeout=REQUEST_TIMEOUT_SECONDS,
                allow_redirects=False,
            )
            if 200 <= response.status_code < 300:
                for delivery in chunk:
                    _finish(delivery, "Delivered", response_status=response.status_code)
            elif response.status_code == 429 or response.status_code >= 500:
                for delivery in chunk:
                    _retry(delivery, f"HTTP {response.status_code}", response.status_code)
            else:
                for delivery in chunk:
                    _finish(
                        delivery,
                        "Failed",
                        f"HTTP {response.status_code}",
                        response.status_code,
                    )
        except (requests.RequestException, OSError, ValueError) as error:
            for delivery in chunk:
                _retry(delivery, str(error))


def _deliveries(names):
    placeholders = ", ".join(["%s"] * len(names))
    return frappe.db.sql(
        f"""select name, event, destination, attempts from `tabAttendance Delivery`
            where name in ({placeholders}) and status = 'Processing'""",
        tuple(names),
        as_dict=True,
    )


def _delivery_by_name(name):
    return frappe.db.get_value(
        "Attendance Delivery", name, ["name", "event", "destination", "attempts"], as_dict=True
    )


def deliver(delivery_name):
    destination = frappe.db.get_value("Attendance Delivery", delivery_name, "destination")
    return deliver_chunk(destination, [delivery_name])


def _payload(event_name):
    rows = _payload_rows([event_name])
    row = rows.get(event_name)
    return job_helpers.build_batch_payload([row], 1) if row else b"{}"


def _payload_rows(event_names):
    if not event_names:
        return {}
    placeholders = ", ".join(["%s"] * len(event_names))
    rows = frappe.db.sql(
        f"""select e.name, e.event_id, emp.biometric_person_id,
                   e.employee as employee_id, e.device as device_id,
                   e.branch_id, e.gate_id, e.event_type, e.captured_at_iso,
                   e.received_at, e.timestamp_confidence
            from `tabFace Attendance Event` e
            left join `tabEmployee` emp on emp.name = e.employee
            where e.name in ({placeholders})""",
        tuple(event_names),
        as_dict=True,
    )
    result = {}
    for row in rows:
        result[row.name] = {
            "event_id": row.event_id,
            "person_id": row.biometric_person_id,
            "employee_id": row.employee_id,
            "device_id": row.device_id,
            "branch_id": row.branch_id,
            "gate_id": row.gate_id,
            "event_type": row.event_type,
            "captured_at": row.captured_at_iso,
            "received_at": str(row.received_at),
            "timestamp_confidence": row.timestamp_confidence,
        }
    return result


def _retry(delivery, error, response_status=None):
    attempts = int(delivery.attempts or 0) + 1
    maximum = int(frappe.db.get_value("Integration Destination", delivery.destination, "max_attempts") or 20)
    if attempts >= maximum:
        _finish(delivery, "Failed", error, response_status, attempts)
        return
    delay_seconds = min(3600, 30 * (2 ** min(attempts - 1, 7)))
    _finish(
        delivery,
        "Retry",
        error,
        response_status,
        attempts,
        add_to_date(now_datetime(), seconds=delay_seconds),
    )


def _finish(
    delivery,
    status,
    error=None,
    response_status=None,
    attempts=None,
    next_attempt_at=None,
):
    values = {
        "status": status,
        "attempts": attempts if attempts is not None else int(delivery.attempts or 0) + 1,
        "last_attempt_at": now_datetime(),
        "last_error": str(error or "")[:500],
        "response_status": response_status,
        "next_attempt_at": next_attempt_at,
    }
    if status == "Delivered":
        values["delivered_at"] = now_datetime()
    frappe.db.set_value("Attendance Delivery", delivery.name, values, update_modified=True)


def _recover_stalled_deliveries():
    cutoff = now_datetime() - timedelta(minutes=10)
    frappe.db.sql(
        """update `tabAttendance Delivery`
        set status = 'Retry', next_attempt_at = %s
        where status = 'Processing' and modified < %s""",
        (now_datetime(), cutoff),
    )
