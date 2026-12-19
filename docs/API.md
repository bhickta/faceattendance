# Face Attendance API

All endpoints live under `/api/method/face_attendance.api.<module>.<method>` on your Frappe site
and speak JSON. Authentication is either a Frappe **API key/secret token** or a signed-in session.

## Device API (`face_attendance.api.v1`)

Devices authenticate with the restricted kiosk user's API key/secret and sign the raw request body
with the P-256 key bound at activation (header `X-Device-Signature`). Every body carries
`schema_version: 1`.

| Endpoint | Method | Purpose |
| --- | --- | --- |
| `activate_device` | POST (guest) | Exchange a one-time activation token + public key for API credentials. |
| `sync_state` | POST | Lease, assignment (`branch`, `gate`, `direction mode`), recognition thresholds and server time; optional `flash_mode`/`flash_config` when enabled. |
| `sync_roster` | POST | Branch-scoped roster: unchanged, delta or paged full response (see below). |
| `submit_events` | POST | Idempotent batch of attendance events (max 100). |
| `submit_self_registration` | POST | Unknown person self-registration for HR approval. |

Signing: `signature = base64(ECDSA_SHA256(private_key, raw_body))`. Event ingestion is idempotent on
`event_id` and rejects reused device sequences.

`sync_state` and `activate_device` include `recognition_config` (`threshold`, `margin`,
`liveness_threshold`, `band_max_roster`). When `Face Attendance Settings.flash_mode_enabled` is on and
the device `flash_mode` is `Shadow` or `On`, the response also includes `flash_mode` and
`flash_config`; otherwise those keys are omitted (default off).

Optional additive flash/batch evidence keys in each event (all nullable, absent for legacy punches;
`schema_version` stays 1): `capture_mode` (`LEGACY` | `FLASH`), `capture_group_id` (UUID),
`group_size` (1-8), `track_age_ms` (0-60000), `frames_used` (1-20), `escalated` (bool) and
`direction_source` (`GATE` | `TOGGLE` | `BUTTON`). Invalid values are stored empty and the event is
still accepted; the payload hash still covers the exact submitted body. They are shown in the **Flash
Quality** report as counts, escalation rate, median track age and group-size mismatch checks.

`submit_events` returns `results[]` with `accepted`, `quarantined`, `duplicate` or `rejected` status.
`accepted` means the event row is durably stored; the `Employee Checkin` projection and webhook
deliveries follow in a background job (target under 60 s). Rejection reason codes are
`missing_fields`, `bad_uuid`, `device_mismatch`, `assignment_mismatch`, `bad_event_type`,
`bad_sequence`, `bad_score`, `bad_field`, `bad_timestamp`, `unknown_person`, `event_id_reused` and
`sequence_used`. Old app versions sending `schema_version: 1` keep working. Recommended gateway limits:
100 KB body, 10 requests/second per site, 100 events per `submit_events` (about 60 KB).

### Roster sync v2

A `Biometric Template` is visible to a branch kiosk only when it is enabled and either
`all_branches = 1` or one of its `Allowed Branch` rows matches the device branch. An empty branch list
means **no kiosk** unless `all_branches` is checked (default off). The migration patch preserves old
visibility by setting `all_branches = 1` on pre-existing templates that had no branches.

New kiosks send `roster_mode: "v2"`, `roster_version` from the last sync and optional `cursor` and
`page_size` (1 to 500).

| Response `mode` | Fields | Meaning |
| --- | --- | --- |
| `unchanged` | `changed: false`, `roster_version`, `model_version` | Server version matches; no embeddings read. |
| `delta` | `changed: true`, `roster_version`, `added_or_changed[]`, `removed[]` | Apply changes and set version atomically after the data. |
| `full` | `changed: true`, `roster_version`, `templates[]`, `next_cursor` | Page through with `cursor` until `next_cursor` is null, then swap the local roster. |

`roster_version` is `"<branch_version>:<global_version>"`. If the kiosk version is unknown or older
than the 30-day retained change log, the server returns `full`. When the visible roster exceeds
`Face Attendance Settings.max_roster_size` (default 5,000), the response includes a `warning` string.
Old app versions that send only `roster_version` still receive a valid single-response full roster
capped at `max_roster_size`. The OpenAPI contract is in `docs/openapi-device-v1.yaml`.

## Integration API (`face_attendance.api.insights`)

Read-only, role-checked (`System Manager` or `HR Manager`), paginated (`page`, `page_size` up to 1000).

| Endpoint | Returns |
| --- | --- |
| `health` | Status, device freshness, template/employee counts, pending registrations and deliveries. |
| `device_status` | Every device with `age_minutes`, `activated` and `healthy`. |
| `roster_status` | Enrolled vs missing employees, plus the branch list. |
| `attendance_events` | Raw events for a date range for external sync. |
| `attendance_summary` | Per employee/day first in, last out, punches, gross hours. |
| `my_attendance` | The signed-in employee's own summary (employee portal). |

Parameters for `attendance_summary` / `attendance_events`:
`from_date`, `to_date` (`YYYY-MM-DD`, default last 30 days, maximum window 92 days), `branch`,
`employee` (summary/events), `disposition` (events), `page`, `page_size`.

`attendance_events` supports keyset pagination with the opaque `cursor` parameter: follow
`next_cursor` while `has_more` is true, ordered by `(captured_at, name)`. Offset `page` still works
up to 10,000 rows; beyond that the API asks for a cursor. `attendance_summary` returns `has_more`
and a nullable `total` (`null` while more pages exist) and uses `limit + 1` instead of a full count.
See `docs/openapi-insights-v1.yaml`.

Example:

```bash
curl -H "Authorization: token <api_key>:<api_secret>" \
  "https://your-site/api/method/face_attendance.api.insights.attendance_summary?from_date=2026-09-01&to_date=2026-09-30&page_size=500"
```

## Outbound webhooks

Accepted events are queued per enabled `Integration Destination` and delivered with:

- `X-Face-Attendance-Timestamp`, `X-Face-Attendance-Signature: sha256=<hmac>`
  where `hmac = HMAC_SHA256(secret, timestamp + "." + raw_body)`
- `Idempotency-Key: <event_id>`

Retries use exponential backoff up to `max_attempts`; `429` and `5xx` are retried, other `4xx` fail
permanently. Destination URLs must be public HTTPS on port 443.

Verify on your side:

```python
expected = hmac.new(secret, timestamp.encode() + b"." + raw_body, hashlib.sha256).hexdigest()
assert hmac.compare_digest(expected, provided_signature)
```

## Roles

| Role | Access |
| --- | --- |
| System Manager | Everything, including deleting attendance evidence and approving registrations. |
| HR Manager | Enrolment, approvals, reports, integration API. |
| Employee | Own attendance via `/my-attendance` and `/face-registration`. |
| Kiosk device user | Only the signed device endpoints. |
