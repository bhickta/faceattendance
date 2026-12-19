# Punches record how they were confirmed, so flash and batch can be audited

| | |
| --- | --- |
| Type | Improvement |
| Suggested priority | P1: needed to judge quality and to investigate disputes, not needed to run the lane |
| Area | `app/src/main/java/com/bhickta/faceattendance/attendance/AttendanceModels.kt`, `.../attendance/AttendanceRepository.kt`, `.../storage/AttendanceEventEntity.kt`, `.../storage/AttendanceDatabase.kt`, `app/schemas/com.bhickta.faceattendance.storage.AttendanceDatabase/`, `.../sync/AttendanceApiClient.kt`, `server/face_attendance/face_attendance/api/v1.py` (`_ingest_event`), `.../doctype/face_attendance_event/face_attendance_event.json`, `.../report/`, `docs/API.md` |
| Checked against | `main` @ `1c96188`, 2026-12-19, code read only |

## Problem

When a punch comes from the fast hands-free path, HR cannot tell it from a normal button punch, nor see how
sure the kiosk was, how long it took, or which punches happened together. If a worker says "that was not me",
there is nothing to check, and the team cannot measure whether flash mode is as accurate as the old flow.

## Evidence

- `RecognitionEvidence` holds `personId, matchScore, livenessScore, modelVersion, templateVersion, rosterVersion` only (`AttendanceModels.kt`).
- `AttendanceEventEntity` and Room database version 1 (`AttendanceDatabase.kt`: `version = 1`, schema export under `app/schemas/.../1.json`).
- Server: `REQUIRED_EVENT_FIELDS` and `_ingest_event` in `api/v1.py` store a fixed field set; unknown keys in an event are ignored, but they are part of `payload_hash` (`json.dumps(event, sort_keys=True)`), so retries must send identical bodies (they do, the kiosk stores the entity).
- `Face Attendance Event` has `match_score`, `liveness_score`, no mode, latency or group fields (`face_attendance_event.json`).
- Events are immutable (`immutability.py`, `doc_events` in `hooks.py`).
- Not verified: Room migration behaviour on a device with data (to test in S2), whether ticket 0001 `recognition-accuracy-calibration` S2 already added `margin` and `runner_up_score` columns (then reuse them and bump the schema once, see Decision 6).

## Decision (made on the owner's delegation)

1. Add these optional fields to each event (all nullable; absent for legacy punches):
   `capture_mode` (`LEGACY` | `FLASH`), `capture_group_id` (UUID shared by punches confirmed in the same 2 s group), `group_size`,
   `track_age_ms` (first sight to confirmation), `frames_used`, `escalated` (bool), `direction_source` (`GATE` | `TOGGLE` | `BUTTON`).
   Reason: smallest set that answers "how, how sure, how fast, with whom".
2. Additive only: `schema_version` stays 1; old kiosks keep working; old servers ignore the keys. Reason: staged rollout in either order.
3. Server stores them on `Face Attendance Event` as read-only fields; nothing in disposition logic changes in this ticket. Reason: keep policy changes out of an evidence ticket.
4. Add one new report, "Flash Quality" (counts by mode, escalation rate, median `track_age_ms`, by branch and day). Existing reports are not changed. Reason: keeps existing report output stable.
5. Room migration `1 -> 2` is explicit (`ALTER TABLE ... ADD COLUMN`), never destructive, with a migration test. Reason: events not yet synced are the only copy.
6. If ticket 0001 `recognition-accuracy-calibration` S2 has already shipped the schema version 2 with margin columns, add these columns as `2 -> 3` in the same style; if not shipped, coordinate by adding them in whichever lands first and having the other append to the same migration list. Reason: avoids two competing version-2 schemas.
7. Out of scope: lane logic, retention changes, privacy review of the new fields (they contain no personal data beyond the existing person id).

## Proposed approach

| Layer | Change |
| --- | --- |
| Kiosk model | extend `RecognitionEvidence` with an optional `FlashEvidence` data class (defaults null) |
| Room | nullable columns on `attendance_events`, migration test |
| Upload | `AttendanceApiClient.submit` adds keys only when not null |
| Server | store keys in `_ingest_event` using `event.get(...)` with type checks and length clamps; unknown values stored as empty |
| DocType | new fields on `Face Attendance Event` (Data, Int, Check) read-only |
| Report | `report/flash_quality/` (new: `.json`, `.py`, `.js`) |
| Contract | `docs/API.md` event table and `docs/openapi-device-v1.yaml` (new if 0001 has not created it) written before code |

Complexity: O(1) per event; storage about 60 bytes more per event, about 6 MB a day at 100,000 events (estimate).

## Acceptance criteria

1. A legacy punch produces a body identical to today's (golden test), and ingests with the new fields empty.
2. A flash punch uploads all seven keys; the server row shows them; resubmitting the identical event returns `duplicate`; resubmitting with a changed field returns `event_id_reused`.
3. Invalid values (unknown `capture_mode`, negative `track_age_ms`, a group id that is not a UUID) are stored empty and the event itself is still accepted.
4. After the Room migration an event stored before the upgrade still uploads and ingests unchanged.
5. `Flash Quality` report returns counts that match a manual count on a 1,000-event seeded set.
6. Failure path: a server without the new fields (older deployment) still accepts the kiosk's new body.
7. `group_size` equals the number of events sharing a `capture_group_id` once all have synced (checked by the report as a data-quality column, mismatches counted).

## Test plan

- Unit (Kotlin): evidence mapping, body builder golden test, Room migration test with the exported schemas (`MigrationTestHelper`).
- Unit (Python, pure): field sanitiser `sanitize_flash_fields(event) -> dict`; `python -m pytest server/face_attendance -q` (needs the test folder from ticket 0001 baseline S4; if absent create `server/face_attendance/face_attendance/tests/` here).
- Integration: kiosk debug build to a test site; run `bench` console count by mode.
- Commands: `./gradlew testDebugUnitTest assembleDebug`; `ruff check server/face_attendance`; `python -m compileall -q server/face_attendance/face_attendance`.
- Expected pre-existing failures: none known.

## Back-of-envelope

| Item | Assumption (estimate) | Number | Consequence |
| --- | --- | --- | --- |
| Extra payload | 7 keys about 150 bytes JSON | 100-event batch 15 KB larger (about 60 KB to 75 KB) | within the gateway limit proposed in ticket 0001 ingest (to confirm) |
| Extra storage | about 60 bytes per row | 6 MB a day at 100,000 events | negligible |
| Report cost | group by day, mode on indexed `captured_at` | one scan of the window | window cap 92 days like other reports |

## Risks

- Payload hash changes for events already stored on devices: not a risk because the entity stores the final body fields; test 4 covers it.
- Hot files: `api/v1.py` (shared with ticket 0001 ingest rewrite: this ticket only adds a sanitiser call and fields; land after or rebase), `AttendanceEventEntity.kt`.

## Implementation stories

### S1. Contract and pure sanitiser (server)
- Goal: agreed field names and safe parsing.
- Depends on: none
- Files: `docs/API.md`, `docs/openapi-device-v1.yaml` (new or edit), `server/face_attendance/face_attendance/flash_fields.py` (new), `server/face_attendance/face_attendance/tests/test_flash_fields.py` (new), `server/face_attendance/face_attendance/tests/__init__.py` (new if absent)
- Steps: write the OpenAPI event schema additions first; implement `sanitize_flash_fields` (enum check, UUID check, int ranges 0 to 60,000 ms, `group_size` 1 to 8, `frames_used` 1 to 20, bools); no `frappe` import.
- Verify: `python -m pytest server/face_attendance -q`.
- Done when: acceptance 3 passes at unit level.
- If it fails: pytest missing in CI -> install in the CI step (ticket 0001 baseline S4) or locally.
- Stop and ask if: none.
- Commit: `feat(server): define and sanitise flash evidence fields`

### S2. Server storage and report
- Goal: store and show the evidence.
- Depends on: S1
- Files: `server/face_attendance/face_attendance/api/v1.py`, `server/face_attendance/face_attendance/face_attendance/doctype/face_attendance_event/face_attendance_event.json`, `server/face_attendance/face_attendance/face_attendance/report/flash_quality/__init__.py` (new), `.../flash_quality/flash_quality.json` (new), `.../flash_quality/flash_quality.py` (new), `.../flash_quality/flash_quality.js` (new)
- Locate: `grep -n "\"timestamp_confidence\": event" server/face_attendance/face_attendance/api/v1.py`
- Steps: add the doctype fields (read-only); call the sanitiser in `_ingest_event` when building the document dict; write the report query as one grouped select with a range predicate on `captured_at` and a 92-day cap.
- Verify: `ruff check server/face_attendance`; `python -m compileall -q server/face_attendance/face_attendance`; CI "Validate DocType JSON" step; on a test site ingest a legacy and a flash event and read both rows.
- Done when: acceptance 2, 3, 5, 6 pass.
- If it fails: `payload_hash` mismatch on retry -> the sanitiser must not alter the hashed event dict; hash before sanitising.
- Stop and ask if: ticket 0001 ingest rewrite already moved `_ingest_event` -> use fallback: apply the same change in its new location and say so.
- Commit: `feat(server): store flash evidence and add the Flash Quality report`

### S3. Kiosk storage, migration and upload
- Goal: carry the evidence from device to server.
- Depends on: none (fields nullable)
- Files: `app/src/main/java/com/bhickta/faceattendance/attendance/AttendanceModels.kt`, `app/src/main/java/com/bhickta/faceattendance/attendance/AttendanceRepository.kt`, `app/src/main/java/com/bhickta/faceattendance/storage/AttendanceEventEntity.kt`, `app/src/main/java/com/bhickta/faceattendance/storage/AttendanceDatabase.kt`, `app/src/main/java/com/bhickta/faceattendance/sync/AttendanceApiClient.kt`, `app/schemas/com.bhickta.faceattendance.storage.AttendanceDatabase/2.json` (generated), `app/src/test/java/com/bhickta/faceattendance/storage/MigrationTest.kt` (new)
- Steps: add nullable columns; write `Migration(1, 2)` with seven `ALTER TABLE ... ADD COLUMN`; set `version = 2` (or 3, see Decision 6) and register the migration in `AttendanceDatabase.get`; extend the body builder; keep legacy body identical.
- Verify: `./gradlew testDebugUnitTest assembleDebug` (migration test uses the exported schema, may need `androidTest`; if the JVM cannot run `MigrationTestHelper`, add it under `app/src/androidTest/` and note "not run in CI").
- Done when: acceptance 1, 4 pass.
- If it fails: Room validation error after migrate -> column types or defaults differ from the entity; match nullability exactly.
- Stop and ask if: the migration loses any pending event in the test -> block.
- Commit: `feat(app): carry flash evidence on stored and uploaded punches`

### S4. Document
- Goal: operators know what the fields mean.
- Depends on: S2
- Files: `docs/ADMIN.md`, `docs/API.md`
- Steps: describe each field and the report in plain words; list which values mean "needs review" (for example `escalated = 1` with low margin).
- Verify: terms match the DocType labels.
- Done when: sections exist.
- If it fails: label mismatch -> use the DocType labels.
- Stop and ask if: none.
- Commit: `docs: explain flash evidence fields and the quality report`
