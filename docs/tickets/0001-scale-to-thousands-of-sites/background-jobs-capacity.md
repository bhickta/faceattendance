# Background jobs keep up with 100,000 punches a day

| | |
| --- | --- |
| Type | Bug fix |
| Suggested priority | P1: at target volume three jobs fall behind forever, so data piles up and deliveries never finish |
| Area | `server/face_attendance/face_attendance/integrations/webhook.py` (`process_due_deliveries`, `deliver`, `_payload`), `.../tasks.py` (`reconcile_pending_checkins`, `purge_expired_events`, `expire_provisioning_tokens`), `.../hooks.py` (`scheduler_events`), `.../api/insights.py::health` |
| Checked against | `main` @ `fd411c5`, 2026-12-19, code read only |

## Problem

At company scale the nightly cleanup deletes far fewer records than the day creates, the outbound webhook
sends fewer records than arrive, and missed attendance projections are repaired slowly. The result: the
database grows without limit, customer systems receive attendance hours late or never, and HR sees
"awaiting check-in" that never clears.

## Evidence (code arithmetic; nothing was run)

- `tasks.py::purge_expired_events(limit=2000)` runs daily (`hooks.py`: `"daily"`), deleting at most 2,000
  events a day, one `frappe.delete_doc` call each (a loop with force delete). Creation estimate: 100,000 a day.
- `webhook.py::process_due_deliveries` runs on cron `*/5 * * * *` and selects at most `MAX_DELIVERIES_PER_RUN = 100`:
  288 runs x 100 = 28,800 deliveries a day maximum, with one destination. With 2 destinations the need is
  200,000 a day.
- `deliver` claims by `select ... for update`, sets `Processing`, commits, then loads three documents
  (`Attendance Delivery`, `Integration Destination`, then `Face Attendance Event` in `_payload`) and one
  `Employee` value, then `requests.post` with timeout (5, 20) s. Queue `short`.
- `tasks.py::reconcile_pending_checkins` runs hourly and processes `limit_page_length=500`: at most 12,000 a day.
- `_recover_stalled_deliveries` updates rows with `status = 'Processing' and modified < cutoff` with no index
  on `(status, modified)` (no indexes declared; see ticket `baseline-load-harness-and-indexes`).
- `purge_expired_events` runs `frappe.db.sql("update tabEmployee Checkin set face_attendance_event_id = null ...")`
  with `in %(names)s` and then deletes events: the checkin loses its link to the evidence.
- Not verified: worker counts, queue config (`common_site_config.json`), actual webhook latency.

## Decision (made on the owner's delegation)

1. Every periodic job processes a time-boxed loop (up to 50 s) of chunks until there is no work or time is
   up, instead of one fixed small batch. Reason: throughput scales with the cron frequency and job speed, not a magic number.
2. Webhook delivery batches multiple events into one HTTP request when the destination opts in
   (`Integration Destination.batch_size`, default 1 to keep today's contract, max 100). Reason: cuts
   requests 100x for customers who support it; default keeps the documented payload.
3. Delivery rows reference event data; `_payload` is built from one joined query for a chunk, not
   document loads. Reason: removes 3 document loads per delivery.
4. Purge uses set-based SQL in chunks of 5,000 inside one transaction per chunk, children first, with the
   immutability guard flag; it stops when the 50 s budget ends. Reason: 100,000 deletes a day must fit in minutes.
5. Purge keeps the link integrity rule as today: events older than retention are deleted, the checkin remains
   with `face_attendance_event_id` cleared. Retention default stays as the setting says (0 = keep forever).
6. Add a capacity guard in `insights.health`: report `delivery_backlog`, `oldest_pending_delivery_age_seconds`,
   `events_awaiting_checkin_age_seconds`, `purge_backlog_rows`; status turns `degraded` over thresholds
   (delivery age over 900 s, checkin age over 300 s, purge backlog over 3 days of volume). Reason: this is
   how the team learns a job is behind before customers do.
7. Out of scope: retry policy semantics (`_retry` backoff stays), event ingest (sibling ticket), archiving to cold storage.

## Proposed approach

| Job | Today | After |
| --- | --- | --- |
| Webhook scheduler | cron 5 min, 100 rows | cron every minute, loop for 50 s, claim chunks of 200 with `update ... set status='Processing' where name in (...) and status in ('Pending','Retry')` and read back claimed names |
| Webhook sender | 1 request per event | optional batch payload `{"schema_version":1,"events":[...]}` plus per-event idempotency list header `Idempotency-Key` per batch hash; default single |
| Reconcile | hourly, 500 | every minute, loop, chunk 1,000, skip rows younger than 30 s |
| Purge | daily, 2,000 | hourly, loop 50 s, chunks of 5,000, set-based deletes |
| Token cleanup | fine | unchanged |

Complexity: each chunk O(chunk) with an index range scan; idempotent by status transitions and unique
constraints. Concurrency: claim by update-then-select so two workers never take the same row.

## Acceptance criteria

1. With 100,000 pending deliveries and one fast destination (local echo server), the backlog clears in under 60 minutes with one worker.
2. A delivery claimed by a crashed worker returns to `Retry` within 10 minutes and is sent once more (existing behaviour), and is never delivered twice successfully by two workers at once (test with two parallel runners).
3. With 100,000 events older than retention, repeated purge runs delete them all within 30 minutes of cumulative run time and a rerun deletes 0.
4. After purge, checkins that referenced deleted events still exist with the link cleared; no event referenced by an undelivered delivery is purged (purge skips events with deliveries in `Pending`, `Retry`, `Processing`).
5. `insights.health` shows the four new backlog numbers and `degraded` when thresholds are crossed (unit-tested with fake counts).
6. Failure path: a destination returning 500 for everything does not block other destinations or other jobs; one that hangs uses the 25 s total timeout and the row returns to `Retry`.
7. Default (batch size 1) payload bytes for a delivery are identical to today's.

## Test plan

- Unit (pure): `claim_chunks`, backlog threshold function, batch payload builder, purge chunk planner.
- Integration: harness seeds 100,000 events/deliveries; run jobs by `bench --site <site> execute face_attendance.integrations.webhook.process_due_deliveries`; local echo server counts requests and duplicate idempotency keys.
- Data checks: `select status, count(*) from tabAttendance Delivery group by status`; orphan check for deliveries without events (must be 0).
- Commands: `ruff check server/face_attendance`; `python -m pytest server/face_attendance -q`.
- Expected pre-existing failures: none known.

## Back-of-envelope

| Item | Assumption (estimate) | Number | Consequence |
| --- | --- | --- | --- |
| Events/day | 100,000 | 1.2/s average | jobs need about 2/s sustained |
| Delivery today | 100 per 5 min | 0.33/s | only 28 percent of one destination's need; backlog grows 71,200 a day |
| Delivery after | 200 per chunk, 50 s loop each minute, 40 ms per send | up to 1,250 per minute = 20/s | 10x headroom, bounded by destination speed |
| Purge today | 2,000 a day | 2 percent of daily creation | table grows 98,000 rows a day, about 36 million a year |
| Purge after | 5,000 per chunk, about 0.5 s a chunk | 600,000 per hour possible | cleans a day in under 10 minutes |
| Reconcile today | 500 per hour | 12,000 a day | only matters after failures, but a night outage creates 30,000 backlog = 60 hours to clear |
| Worker use | 20 sends/s x 40 ms | 0.8 of one worker | one short-queue worker is enough, 2 recommended |

Estimates; measure send time and chunk time in S5.

## Risks

- Purge deletes evidence: contained by never deleting rows with active deliveries, by the retention setting default 0 (keep) and by a dry-run flag printing counts first.
- Time-boxed loops overlap on the next cron tick: take a Redis lock (`frappe.cache().lock` style) per job name for 55 s so only one instance runs.
- Hot files: `webhook.py`, `tasks.py`, `hooks.py` (shared with the ingest ticket; its S3 removes the `after_insert` hook and S4 touches `reconcile_pending_checkins`; whichever lands second must rebase and keep the other's change).

## Implementation stories

### S1. Pure chunk, backlog and batching helpers
- Goal: logic testable without a database.
- Depends on: none
- Files: `server/face_attendance/face_attendance/jobs.py` (new), `server/face_attendance/face_attendance/tests/test_jobs.py` (new)
- Steps: write `time_boxed(budget_seconds, step)` (calls `step()` until it returns 0 or time is out), `backlog_status(counts, thresholds)`, `build_batch_payload(rows, schema_version)`, `plan_purge_chunk(candidates, protected)`. No `frappe` import.
- Verify: `python -m pytest server/face_attendance -q`.
- Done when: tests cover empty, one chunk, time-out, thresholds at the boundary.
- If it fails: clock-based tests flaky -> inject the clock.
- Stop and ask if: none.
- Commit: `feat(server): add time-boxed job helpers`

### S2. Fast webhook drain
- Goal: deliveries keep up.
- Depends on: S1
- Files: `server/face_attendance/face_attendance/integrations/webhook.py`, `server/face_attendance/face_attendance/hooks.py`, `server/face_attendance/face_attendance/face_attendance/doctype/integration_destination/integration_destination.json`
- Steps: add `batch_size` Int default 1 (1 to 100) to `Integration Destination`; cron to `* * * * *`; `process_due_deliveries` claims chunks with an atomic update, enqueues one `deliver_chunk` per destination per chunk; `_payload` replaced by one joined select returning the event fields used today; keep single-event bytes identical (acceptance 7, golden test comparing the old function output to the new for a fixture event).
- Verify: pytest golden test; harness drain test of 100,000 rows.
- Done when: acceptance 1, 2, 6, 7 hold.
- If it fails: two workers claim the same row -> claim query lacks the `status in (...)` guard in the update.
- Stop and ask if: a customer destination does not accept more than one request per second -> use fallback: keep batch size 1 and add a per-destination rate field.
- Commit: `perf(server): drain webhook deliveries in chunks`

### S3. Set-based purge
- Goal: purge keeps up and is safe.
- Depends on: S1
- Files: `server/face_attendance/face_attendance/tasks.py`, `server/face_attendance/face_attendance/hooks.py`, `server/face_attendance/face_attendance/immutability.py` (read only unless the guard flag needs a change)
- Locate: `grep -n "face_attendance_maintenance" -r server/face_attendance`
- Steps: read how `immutability.reject_mutation` uses `frappe.flags.face_attendance_maintenance`; replace per-document `delete_doc` with `delete from tabFace Attendance Event where name in (...)` in chunks of 5,000 after clearing checkin links and deleting finished deliveries (`Delivered` or `Failed` only); skip events with active deliveries; run hourly; add `--dry-run` as a whitelisted System Manager method `purge_preview` returning counts.
- Verify: unit test chunk planner; on the seeded site run purge twice; second returns 0.
- Done when: acceptance 3 and 4 hold.
- If it fails: foreign key or link error -> a child table references the event; delete children first (check `Attendance Delivery`, `Face Attendance Event` child tables with `grep -n options server/.../face_attendance_event.json`).
- Stop and ask if: raw `delete` bypasses an audit requirement stated in `docs/ADMIN.md` -> block and ask.
- Commit: `perf(server): purge expired events in set-based chunks`

### S4. Reconcile loop and health metrics
- Goal: faster repair and visible lag.
- Depends on: S1
- Files: `server/face_attendance/face_attendance/tasks.py`, `server/face_attendance/face_attendance/api/insights.py`, `server/face_attendance/face_attendance/hooks.py`
- Steps: change reconcile to every minute, time-boxed, chunk 1,000, skip rows under 30 s old (coordinate with ticket `event-ingest-throughput` S4, whichever lands first owns the function); add the four backlog metrics to `health` using `backlog_status`; one query per metric using the indexes added by ticket `baseline-load-harness-and-indexes`.
- Verify: unit test for `backlog_status`; call `health` on the seeded site and read the new keys.
- Done when: acceptance 5 holds.
- If it fails: `health` slow at volume -> counts are not indexed; use `count` on the indexed status column only.
- Stop and ask if: the sibling ingest ticket changed reconcile semantics in conflict -> use fallback: keep that ticket's version and only add metrics.
- Commit: `feat(server): add job backlog health metrics and faster reconcile`

### S5. Measure and document
- Goal: real numbers and an operations note.
- Depends on: S2, S3, S4
- Files: `docs/ADMIN.md`, `docs/capacity-baseline.md`
- Steps: document queues (`short`, `default`), recommended worker counts, thresholds, the purge preview; record measured drain and purge speeds; replace estimate rows.
- Verify: numbers pasted from a harness run.
- Done when: docs updated.
- If it fails: no harness available -> mark estimates "not measured".
- Stop and ask if: drain rate under 5 per second -> block and profile `deliver_chunk`.
- Commit: `docs: document job capacity and thresholds`
