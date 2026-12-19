# Attendance punches upload quickly and reliably when thousands of kiosks sync

| | |
| --- | --- |
| Type | Improvement |
| Suggested priority | P0: punches are the product; a slow or stuck upload delays payroll evidence |
| Area | `server/face_attendance/face_attendance/api/v1.py` (`submit_events`, `_ingest_event`, `_validate_event`, `_authenticated_device`, `_advance_contiguous_sequence`, `_create_checkin`), `integrations/webhook.py::create_deliveries`, `tasks.py`, `app/.../sync/*` |
| Checked against | `main` @ `fd411c5`, 2026-12-19, code read only |

## Problem

When many kiosks upload at once, for example when a site's internet comes back or shifts start, each upload
can take several seconds and use many database queries. Slow uploads tie up the server, other kiosks time out
and retry, and punches show in the HR system late. A rejected punch can also stop the device's progress
marker forever.

## Evidence

- `api/v1.py::submit_events` loops events, each inside a savepoint, calling `_ingest_event`.
- Per event `_ingest_event` runs: `db.get_value` for existing event, `_validate_event` (`db.exists` for the
  device sequence), `db.get_value` Employee by `biometric_person_id`, `frappe.get_doc(...).insert()` of
  `Face Attendance Event` (full Frappe document lifecycle), the `after_insert` hook
  `webhook.create_deliveries` (one `get_all` of destinations, then `db.exists` + `insert` per destination),
  then `_create_checkin` (`db.get_value` plus `Employee Checkin` insert running HRMS validations, plus
  `event.db_set`). Query count per event is not measured; estimate 25 to 60.
- `_advance_contiguous_sequence` calls `frappe.db.exists` once per sequence number in a loop until a gap.
- Events rejected before insert (`unknown_person`, validation errors) never create a row, so their
  sequence number is a permanent gap: `last_received_sequence` stops advancing for that device.
- `_authenticated_device` loads the full `Attendance Device` document (including `public_key` Long Text) on each call.
- `AttendanceSyncWorker` runs every 15 minutes via `SyncScheduler.install` with no jitter; `MAX_BATCH_SIZE = 100`, and a backlog is drained one batch per run (`Result.retry()` while `pendingCount() > 0`).
- Failures inside one event call `frappe.log_error` and return `invalid_event` (no detail for the kiosk).
- Not verified: query counts, request wall time, gunicorn worker count and timeout in the deployment, HRMS `Employee Checkin` hooks.

## Decision (made on the owner's delegation)

1. The request path does only what must be durable before the acknowledgement: validate, dedupe, insert the
   `Face Attendance Event`. Creating the `Employee Checkin` and webhook deliveries moves to a background
   job. Reason: the event row is the evidence; checkin is a projection that `reconcile_pending_checkins`
   already rebuilds idempotently (`_create_checkin` checks `face_attendance_event_id` first).
2. Pre-fetch per batch: one query for existing event ids, one for employees by person id, one for used sequences. Reason: turns O(events) queries into O(1) per batch.
3. Bulk insert events with `frappe.db.bulk_insert` where it gives the same row as the document insert for this DocType, otherwise keep `insert()` but skip unneeded hooks. Needs verification in S3 (the DocType has `before_cancel`/`on_trash` hooks only; no validate logic was found in `face_attendance_event.py`, 19 lines, to be read in S3).
4. Events rejected for a permanent reason (for example `unknown_person`) are not stored as events, but their device sequence is recorded in a small child table `Rejected Sequence` (device, sequence, reason), pruned after 30 days, so `last_received_sequence` can advance past them. Reason: contiguity works without keeping the person's data.
5. Per-batch concurrency guard: take a row lock on the Attendance Device row (`select ... for update`) at the start of `submit_events`, so two parallel uploads from one device serialise. Reason: avoids duplicate-sequence errors and double work.
6. Kiosk: add jitter (0 to 120 s) once at install and `Retry-After` honouring; upload on a punch with a 10 s debounce (`SyncScheduler.requestNow` exists) so punches appear near real time without waiting 15 minutes. Reason: spreads load and cuts latency.
7. Gateway, not code, owns rate limits and request size limits; document recommended limits in `docs/ARCHITECTURE.md`.
8. Out of scope: the matcher, reports, webhook delivery speed (`background-jobs-capacity`).

## Proposed approach

| Stage | Today | After |
| --- | --- | --- |
| Auth | `get_doc` of device | `db.get_value` of 6 needed fields, cached 60 s in `frappe.cache` keyed by user |
| Dedupe | `get_value` per event | one `select name, payload_hash from tabFace Attendance Event where name in (...)` |
| Employee map | `get_value` per event | one query on `biometric_person_id in (...)` |
| Sequence check | `exists` per event | one query on device + sequence in (...), plus unique index backstop |
| Insert | document insert + 2 hooks + checkin | bulk insert of events; enqueue one job per batch `process_batch_followups(event_ids)` |
| Follow-ups | inline | job creates deliveries (bulk) and checkins (idempotent) |
| Sequence advance | exists loop | one query selecting sequences greater than the last, walk in Python |

Response shape is unchanged (`results[]` with `accepted|duplicate|quarantined|rejected`). `accepted` now
means "durably stored"; the checkin follows within the job SLA (target under 60 s, health shows the lag).

Complexity: queries per request O(1) (about 8) instead of O(events x 30); work O(events) CPU; idempotent on `event_id` and on unique (device, sequence).

## Acceptance criteria

1. A batch of 100 valid events executes at most 15 database queries in the request (query recorder), measured.
2. Resubmitting the same batch returns `duplicate` for all events and changes zero rows.
3. Resubmitting an event id with a different body returns `rejected / event_id_reused` and changes nothing.
4. After a batch, each accepted event gets exactly one `Employee Checkin` within 60 s, and the hourly reconcile finds nothing to fix. Killing the worker mid-batch and restarting leaves no duplicate checkin (unique `face_attendance_event_id`).
5. An unknown person's event is rejected with `unknown_person`, and the device's `last_received_sequence` still advances past it.
6. Two concurrent uploads from the same device both finish and the stored sequences contain no duplicates.
7. Failure path: a malformed event (missing field) is rejected with a specific reason code (`missing_fields`, `bad_uuid`, `bad_score`, `device_mismatch`, `bad_timestamp`), other events in the batch still succeed.
8. p95 of `submit_events` with 100 events is under 1.5 s on the load harness at 200 simultaneous devices (target to be adjusted by the measured baseline).
9. Old kiosk app versions keep working unchanged.

## Test plan

- Unit (pure): event validator returns reason codes; sequence-walk function (`next_contiguous(last, received_set, rejected_set)`); batching helper.
- Integration (bench site): ingest 100 events x 20 devices concurrently with the harness; count queries and rows; kill the worker once.
- End-to-end: kiosk debug build against a test site, offline for 10 minutes with 50 punches, reconnect, see all appear once.
- Data checks: `select count(*) from tabFace Attendance Event e left join tabEmployee Checkin c on c.face_attendance_event_id = e.event_id where e.disposition = 'Accepted' and c.name is null` is 0 after the job.
- Commands: `ruff check server/face_attendance`, `python -m pytest server/face_attendance -q`, `./gradlew testDebugUnitTest assembleDebug`.
- Expected pre-existing failures: none known.

## Back-of-envelope

| Item | Assumption (estimate) | Number | Consequence |
| --- | --- | --- | --- |
| Events | 50,000 employees x 2 punches | 100,000 a day, about 1.2 per second average | average load is small |
| Peak | 60 percent of IN punches in a 30 minute shift start | 30,000 / 1,800 s = 17 events per second, arriving in 15-minute batches | batches of up to 100 from many devices overlap |
| Requests | 2,000 devices / 900 s | 2.2 requests per second each of state, roster, submit | about 6.6 requests per second total |
| Query load today | 17 events/s x 40 queries | about 700 queries per second at peak, plus the checkin inserts | database CPU, row locks on Employee Checkin |
| Query load after | 17 events/s / 100 per batch x 15 + job batches | under 100 queries per second | 7x or more headroom |
| Request time today | 100 events x 40 queries x 1 ms | about 4 s, holding a worker | at 6 workers, 1.5 requests/s capacity per worker pool falls behind at peak |
| Storage | event row about 1 KB | 100 MB a day, 36 GB a year before purge | retention job must keep up (see sibling ticket) |

Estimates only; the baseline ticket measures them.

## Risks

- Acknowledging before the checkin exists: contained by the reconcile job, the lag metric in `insights.health`, and acceptance 4.
- Moving work to background jobs depends on a healthy worker and scheduler: `insights.health` already reports `scheduler_enabled`; add queue lag and alert at over 300 s.
- Bulk insert skipping document events: check `Face Attendance Event` for any `validate` or naming side effects (S3 reads `face_attendance_event.py` and `immutability.py` first).
- Hot files: `api/v1.py` (shared with roster and duplicate-check tickets). Land S2 to S5 as separate small commits and rebase often.

## Implementation stories

### S1. Pure validation and sequence logic
- Goal: testable core with no database.
- Depends on: none
- Files: `server/face_attendance/face_attendance/ingest.py` (new), `server/face_attendance/face_attendance/tests/test_ingest.py` (new)
- Steps: implement `validate_event(event, device_snapshot) -> (ok, reason_code)` mirroring `_validate_event` rules (UUID canonical, device id, assignment, type in IN/OUT, sequence positive, scores 0 to 1, field lengths up to 140); implement `next_contiguous(last, stored, rejected)`; no `frappe` import.
- Verify: `python -m pytest server/face_attendance -q` (needs `pytest`, added by the baseline ticket; else `pip install pytest` locally).
- Done when: tests cover each reason code and gap handling.
- If it fails: parity with old behaviour -> compare against `_validate_event` line by line.
- Stop and ask if: the rules in `_validate_event` and `_disposition` disagree with what kiosks send in `AttendanceApiClient.kt` -> block.
- Commit: `feat(server): add pure ingest validation and sequence logic`

### S2. Cheap device auth
- Goal: stop loading the whole device document per call.
- Depends on: none
- Files: `server/face_attendance/face_attendance/api/v1.py`
- Locate: `grep -n "_authenticated_device" server/face_attendance/face_attendance/api/v1.py`
- Steps: replace `get_doc` with `db.get_value(..., as_dict=True)` of `name, device_id, enabled, public_key, branch_id, gate_id, assignment_version, last_received_sequence`; return a light object with the same attribute names plus a `db_set` shim that updates by name; cache the public-key parse per `device.name` in `frappe.cache` for 60 s, invalidated on device save (`attendance_device.py`).
- Verify: existing endpoints still return the same JSON on the seeded site (`drive.py --scenario state`).
- Done when: `sync_state` does 2 queries or fewer after auth.
- If it fails: `device.get("app_version")` missing -> include `app_version` in the selected fields.
- Stop and ask if: a public key rotation test shows a 60 s window accepting an old key -> use fallback: no cache.
- Commit: `perf(server): authenticate devices without loading the full document`

### S3. Batch ingest with background follow-ups
- Goal: the main speed gain.
- Depends on: S1, S2
- Files: `server/face_attendance/face_attendance/api/v1.py`, `server/face_attendance/face_attendance/ingest.py`, `server/face_attendance/face_attendance/integrations/webhook.py`, `server/face_attendance/face_attendance/tasks.py`, `server/face_attendance/face_attendance/hooks.py`, `server/face_attendance/face_attendance/face_attendance/doctype/rejected_sequence/rejected_sequence.json` (new), `.../rejected_sequence/rejected_sequence.py` (new), `.../rejected_sequence/__init__.py` (new)
- Steps:
  1. Read `face_attendance_event.py` and `immutability.py`; write the findings as a comment block at the top of `ingest.py`.
  2. Lock the device row (`for update`), pre-fetch existing events, employees and sequences, run `validate_event` in Python per event, then insert accepted rows (bulk or `insert()` chosen in step 1).
  3. Remove the `after_insert` hook from `hooks.py` `doc_events` for this DocType only if the follow-up job covers deliveries (keep `before_cancel` and `on_trash`).
  4. `frappe.enqueue("face_attendance.ingest.process_followups", event_ids=[...], queue="default", enqueue_after_commit=True)` creating deliveries (bulk insert, existing unique `event + destination` constraint protects reruns) and checkins (`_create_checkin` stays the single implementation, move it to `ingest.py`, keep `v1._create_checkin` as an import alias for `tasks.py`).
  5. Insert `Rejected Sequence` rows for events with a sequence but rejected for non-retryable reasons so contiguity advances.
  6. Return the same response shape with specific reasons.
- Verify: `python -m pytest`, then harness `--scenario ingest --devices 200` and read the query counts and p95.
- Done when: acceptance 1 to 7 and 9 hold.
- If it fails: checkins duplicated -> `_create_checkin` was called from both request and job; remove the request call.
- Stop and ask if: HRMS `Employee Checkin` insert needs the request user context for a validation -> use fallback: run the job as the kiosk user is not allowed; use `ignore_permissions=True` as today.
- Commit: `perf(server): ingest events in batches and project checkins in the background`

### S4. Reconcile with a claim, run every minute
- Goal: the safety net matches the new design.
- Depends on: S3
- Files: `server/face_attendance/face_attendance/tasks.py`, `server/face_attendance/face_attendance/hooks.py`
- Steps: change `reconcile_pending_checkins` to cron `* * * * *`, process up to 1,000 per run ordered by `creation`, skip rows newer than 30 s (job still in flight), and exit early when none. Detail of capacity is in ticket `background-jobs-capacity`; if that ticket already changed this function, only adjust the age filter.
- Verify: unit test of the selection function; harness run shows backlog under 60 s.
- Done when: acceptance 4 holds.
- If it fails: duplicate checkin errors in the log -> unique field is doing its job; downgrade to info.
- Stop and ask if: the sibling ticket already rewrote this function differently -> use fallback: skip this story and say so.
- Commit: `perf(server): reconcile pending checkins every minute`

### S5. Kiosk upload cadence
- Goal: spread load and cut latency.
- Depends on: none
- Files: `app/src/main/java/com/bhickta/faceattendance/sync/SyncScheduler.kt`, `app/src/main/java/com/bhickta/faceattendance/sync/AttendanceSyncWorker.kt`, `app/src/main/java/com/bhickta/faceattendance/sync/AttendanceApiClient.kt`
- Steps: in `install` set an initial delay stored once (random 0 to 120 s) so devices do not align; on a recorded punch call `requestNow` with a 10 s delay (unique work `KEEP` already debounces); parse a `Retry-After` header into `ApiException` and use it as the backoff for 429 and 503; keep batches at 100 and loop within one run up to 5 batches when backlog remains.
- Verify: `./gradlew testDebugUnitTest assembleDebug`; unit test the backoff parser.
- Done when: a 250-event backlog drains in one run (3 batches) in a test with a fake client.
- If it fails: WorkManager ignores the delay for periodic work -> apply it with a one-time warm-up request instead.
- Stop and ask if: store policy or battery review forbids opportunistic sync -> skip story.
- Commit: `feat(app): jitter, debounce and drain batches in sync`

### S6. Document and measure
- Goal: record behaviour and numbers.
- Depends on: S3
- Files: `docs/API.md`, `docs/ARCHITECTURE.md`, `docs/capacity-baseline.md`
- Steps: document the meaning of `accepted`, the lag SLA, reason codes, recommended gateway rate limits and body size (`submit_events` 100 events about 60 KB); re-measure; replace estimate rows.
- Verify: harness numbers in the doc.
- Done when: docs and numbers match.
- If it fails: p95 over target -> record and open a follow-up.
- Stop and ask if: p95 over 3 s at 200 devices -> block.
- Commit: `docs: describe batch ingest and record measurements`
