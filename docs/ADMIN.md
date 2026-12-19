# Administrator runbook

## Install

```bash
bench get-app /path/to/server/face_attendance
bench --site your-site install-app hrms
bench --site your-site install-app face_attendance
bench --site your-site migrate
bench build --app face_attendance
```

The app requires Frappe 15, ERPNext and HRMS. Server-side photo enrolment additionally needs
`opencv-python-headless` (declared in `pyproject.toml`) and the `tzdata` package.

## Roles

- **System Manager** — configuration, deleting evidence, approving registrations.
- **HR Manager** — enrol employees, approve/reject registrations, run reports.
- Kiosk **device users** are ordinary users with no Desk/HR roles and only API credentials.

## Provisioning a kiosk

1. Create a dedicated enabled User for the kiosk (no Desk or HR roles).
2. Create an **Attendance Device** with that user, branch, gate and direction mode.
3. Save it and click **Issue Activation Token**, or POST
   `face_attendance.api.v1.create_provisioning_token` with `{"device_id": "..."}`.
4. Enter the site URL and token on the phone. Activation binds the device key and rotates its
   credentials automatically.

## Enrolling employees

- **Portal/Desk photo** — Employee → **Register Face from Photo**, or the profile picture option.
  One to ten photos; blank **Allowed Branches** distributes the employee to every device.
- **Employee self-service** — enable *Allow Employees to Self-Register from the Portal* in
  **Face Attendance Settings**; employees use `/face-registration`.
- **Kiosk self-registration** — an unknown person can register at a kiosk; HR approves from the
  **Face Attendance Registration** form or `/face-registrations`. A temporary employee is created and
  converted to a full employee on approval.

The server never stores raw photographs for enrolment; only the 256-float template is kept.

## Attendance model

Accepted events write an immutable **Face Attendance Event** and, in *Managed Attendance* mode, an
**Employee Checkin**. Quarantine reasons include `untrusted_timestamp`, `future_timestamp`,
`outside_offline_window` (older than 8 days) and `stale_assignment`. Devices work fully offline and
sync when connectivity returns; the authorization lease is 7 days, after which the kiosk must come
online once to renew.

## Reports

- **Daily Attendance Summary** — first in, last out, punches and gross hours per employee/day.
- **Missing Checkout** — employees with a check in but no check out that day.
- **Device Health** — freshness, activation and health per device.

## Duplicate check and enrollment

Enrollment compares probes against a per-worker float32 matrix rebuilt when the roster version
changes; it checks `Face Attendance Settings.duplicate_similarity_threshold` (default 0.72) and
records a score in `[duplicate_review_floor, threshold)` (default 0.60 to 0.72) as a
`possible_duplicate` warning for HR review instead of blocking. Enrollment checks and inserts hold
the named lock `face_attendance_enroll` (30 s); if the lock is unavailable the request fails with a
retry message and writes nothing. Memory is about 1 KB per enabled template per worker.

## Recognition thresholds and low-confidence review

Recognition bands are chosen by roster size (`Face Attendance Settings.recognition_bands`, empty
uses compiled defaults 0.72 score / 0.08 margin / 0.85 liveness) and delivered in `sync_state`;
the kiosk clamps values to safe bounds. The synthetic baseline in `docs/evaluation/2026-report.md`
could not meet the false-reject target at large rosters, so no band values were changed. To enable
low-confidence review, set `review_margin_below` (float, default `0` = off) to a margin value; punches
whose recorded `margin` is strictly below it are stored as `Quarantined / low_confidence` and create
no Employee Checkin. Old kiosk versions without `margin` are unaffected.

## Retention

`Face Attendance Settings.event_retention_days` (default 90) drives an hourly, time-boxed (50 s)
set-based purge (`face_attendance.tasks.purge_expired_events`) in chunks of 5,000 events. It keeps
Employee Checkins (clearing their event link), deletes only finished deliveries, and never deletes an
event that still has a Pending, Retry or Processing delivery. Set `0` to disable. Run the dry run as a
System Manager:

```bash
bench --site your-site execute face_attendance.tasks.purge_preview
```

## Integrations

- **Outbound**: configure an **Integration Destination** (public HTTPS URL + signing secret) to
  stream every accepted event, with HMAC signatures, idempotency keys and exponential retries.
- **Inbound**: use the read-only Integration API (`face_attendance.api.insights.*`) with a Frappe API
  key/secret to pull events or daily summaries into any HR/payroll system.

See `docs/API.md` for payloads and verification snippets.

## Flash evidence and quality report

Each punch can carry optional read-only evidence: `capture_mode` (`LEGACY`/`FLASH`),
`capture_group_id` (UUID shared by punches confirmed in the same 2 s group), `group_size`,
`track_age_ms` (first sight to confirmation), `frames_used`, `escalated` and `direction_source`
(`GATE`/`TOGGLE`/`BUTTON`). Legacy punches leave them empty. Invalid values are stored empty rather
than rejecting the punch. The new **Flash Quality** report (HR Manager / System Manager) shows counts
by branch, day and mode, escalation rate, median track age and a group-size mismatch column for
data-quality checks; date windows are capped at 92 days. Values worth reviewing include
`escalated = 1` with a low match margin.

## Flash and batch lane

The current quality gate report (`docs/evaluation/flash-report.md`) is **FAIL / UNPROVEN** because
real pilot and attack data were not collected; keep `flash_mode_enabled` off. After an owner-signed
PASS report, enabling flash for a device lets the kiosk show the hands-free lane instead of the
single-face buttons:

- **Direction**: `IN` and `OUT` gates work as configured. On `SELECT` devices the supervisor sets the
  always-visible IN/OUT toggle; it affects only later punches and is logged in `direction_source`.
- **Screen**: "Step up to the camera"; tracked faces show progress; confirmed row shows masked name
  plus direction/time (enable `show_full_name` only if the site requires it). The list keeps the last
  six outcomes newest first and sounds one short success tone, no tone for repeats, a different tone
  for "Look at the camera".
- **Escalation**: at 3 s the screen says "Look at the camera"; at 6 s the legacy Check in/Check out
  buttons and blink flow appear for that person. Below legacy liveness thresholds the existing
  refusal message is shown.
- **Repeats**: within the 30 s cooldown a repeat appears as a quiet "Already recorded HH:mm" row;
  lingering in front of the camera records one punch.
- **Turning it off**: set `Face Attendance Settings.flash_mode_enabled` off (global kill switch) or
  the device `flash_mode` to `Off`; devices apply it on next sync and within 24 hours worst case.
  The lane also falls back to legacy on empty roster, expired authorization, severe thermal status,
  three consecutive engine failures, or the kill switch.
- **Troubleshooting**: no recognition in bright backlight or from too far away escalates to the
  buttons; ask the person to step closer (face at least 140 px at 1280 x 720).

## Monitoring

- `face_attendance.api.insights.health` — status snapshot for dashboards/alerting.
- The kiosk header shows online/offline state, pending punches to sync and roster readiness.

## Scaling notes

- Events are unique on `(device, device_sequence)`; ingestion is idempotent and batched.
- Background jobs (Frappe scheduler):
  - `reconcile_pending_checkins` runs every minute, claims up to 1,000 accepted events older than
    30 s and exits early when none are waiting.
  - `face_attendance.integrations.webhook.process_due_deliveries` runs every minute for up to 50 s,
    claims chunks of 200 deliveries and enqueues `deliver_chunk` on the `short` queue. Recommended
    workers: one `short` worker (two for headroom) and one `default` worker for ingest follow-ups.
  - `purge_expired_events` runs hourly; `verify_roster_versions` and
    `prune_rejected_sequences` run daily.
- Webhook destinations accept `batch_size` 1 to 100 (default 1 keeps the existing single-event
  contract); batches send `{"schema_version":1,"events":[...]}` with a hash `Idempotency-Key`.
- `insights.health` reports `delivery_backlog`, `oldest_pending_delivery_age_seconds`,
  `events_awaiting_checkin_age_seconds` and `purge_backlog_rows`, and turns `degraded` when delivery
  age exceeds 900 s, check-in age exceeds 300 s or purge backlog exceeds three days of event volume.
- The employee roster sync is versioned per branch/global counter and sends unchanged, delta or
  500-template pages; the kiosk stores a binary v2 encrypted roster.
