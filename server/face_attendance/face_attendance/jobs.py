"""Pure helpers for time-boxed background jobs, backlog status and batching."""

from __future__ import annotations

import hashlib
import json
import time

DEFAULT_DELIVERY_AGE_SECONDS = 900
DEFAULT_CHECKIN_AGE_SECONDS = 300


def time_boxed(budget_seconds, step, clock=time.monotonic):
    """Call step() until it returns 0/falsy or the time budget is spent."""
    start = clock()
    total = 0
    while True:
        processed = step()
        if not processed:
            break
        total += int(processed)
        if clock() - start >= budget_seconds:
            break
    return total


def backlog_status(counts, thresholds=None):
    """Return "degraded" when any backlog metric is strictly over its threshold."""
    limits = {
        "oldest_pending_delivery_age_seconds": DEFAULT_DELIVERY_AGE_SECONDS,
        "events_awaiting_checkin_age_seconds": DEFAULT_CHECKIN_AGE_SECONDS,
    }
    if thresholds:
        limits.update(thresholds)
    for key, limit in limits.items():
        value = counts.get(key)
        if value is None:
            continue
        if float(value) > float(limit):
            return "degraded"
    return "ok"


def purge_backlog_threshold(events_last_day):
    return int(events_last_day or 0) * 3


def build_batch_payload(rows, schema_version=1):
    """Canonical JSON bytes; one row keeps today's single-event payload bytes."""
    if len(rows) == 1:
        payload = {"schema_version": schema_version, **rows[0]}
    else:
        payload = {"schema_version": schema_version, "events": list(rows)}
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()


def idempotency_key_for_batch(rows):
    return hashlib.sha256(build_batch_payload(rows)).hexdigest()


def claim_chunks(names, batch_size):
    size = max(1, int(batch_size))
    ordered = list(names)
    return [ordered[index : index + size] for index in range(0, len(ordered), size)]


def plan_purge_chunk(candidates, protected):
    protected_set = set(protected or ())
    return [name for name in candidates if name not in protected_set]
