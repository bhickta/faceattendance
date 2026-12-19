# A hands-free gate screen: walk up, see your name, next person

| | |
| --- | --- |
| Type | Feature |
| Suggested priority | P0: this is what staff and site supervisors actually see and use |
| Area | `app/src/main/java/com/bhickta/faceattendance/MainActivity.kt`, `app/src/main/res/layout/activity_main.xml`, `app/src/main/res/values/strings.xml`, `app/src/main/res/values-hi/strings.xml`, new `app/src/main/java/com/bhickta/faceattendance/flash/FlashLaneController.kt`, `.../attendance/AttendanceRepository.kt`, `.../storage/AttendanceEventDao.kt` |
| Checked against | `main` @ `1c96188`, 2026-12-19, code read only |

## Problem

A person has to press Check in or Check out, hold still, blink, wait for a photo, then watch a result for six
seconds while nobody else can punch. For a crew arriving together this queues up. At a gate the screen should
show who has been recorded, ask unsure people to look at the camera or fall back to the buttons, and never record
the wrong direction or the same person twice by accident.

## Evidence

- `MainActivity.punch(direction)` starts the flow only from a button; guards with `processing` and `faceReady`.
- Timeouts: `ACTIVE_CHALLENGE_TIMEOUT_MS = 25_000`, `BLINK_FALLBACK_MS = 8_000`, `CAPTURE_TIMEOUT_MS = 15_000`, `RESULT_VISIBLE_MS = 6_000`, `FACE_GRACE_MS = 1_500`.
- Direction: `updateButtons()` hides a button when `configuration.directionMode` is `OUT` or `IN`; `SELECT` shows both (values `IN`, `OUT`, `SELECT` in `Attendance Device`, `server/.../attendance_device.json`).
- Duplicate guard: `AttendanceEventDao.insertWithNextSequence` throws `DuplicatePunchException` when the same person and direction repeat within `DUPLICATE_COOLDOWN_MILLIS = 30_000L`.
- Result display: single `resultCard` and `faceStatus`, `daySummary` for one person (`loadDaySummary` via `forPersonSince`); `showResult` handles one outcome.
- Sync: `SyncScheduler.requestNow` is called after each saved punch.
- Strings exist in English and Hindi (`values`, `values-hi`).
- Not verified: how the layout behaves at kiosk resolution with a list, accessibility labels, gate-distance readability, audio volume on kiosks.

## Decision (made on the owner's delegation)

1. Flash lane mode is a separate state machine in `FlashLaneController` beside the legacy flow in `MainActivity`; the legacy buttons remain and are the escalation path. Reason: nothing today is removed; any problem turns the feature off cleanly.
2. Direction in lane mode comes only from the device: `IN` or `OUT` gates work as is; for `SELECT` devices the lane shows one large toggle (IN / OUT) that the supervisor sets and that is shown on screen at all times, with the chosen direction written into each event. Rejected: automatic per-person toggling from last punch, because a wrong guess silently corrupts hours and other devices' punches are not known offline. Revisit only with evidence.
3. One punch per track and the 30 s cooldown stays. In lane mode a repeat inside the cooldown is shown as a quiet "Already recorded 08:57" line (no error tone), not a warning. Reason: lingering must not look like a failure; the data guard is unchanged.
4. The result area becomes a scrolling list of the last 6 outcomes (name, time, direction icon) with the newest first, each fading after 8 s; sounds: one short tone for success, none for repeats, a different tone for "look at the camera". Success speech is not used (noise at gates). Names are already shown today so privacy exposure is unchanged; the list shows first name plus last initial to reduce exposure to bystanders (decided, a settings flag `show_full_name` default false).
5. Escalation steps for any tracked person: at 3 s status text "Look at the camera"; at 6 s the legacy Check in and Check out buttons appear for that person (reusing `punch`), with the blink challenge as today. Reason: quality never below legacy.
6. Lane mode turns itself off and shows the legacy screen when: roster empty, authorization expired (`ClockTrust.hasValidAuthorization`), thermal status severe, three consecutive engine failures, or the server kill switch is set. Reason: safe fallbacks named by number.
7. Keep screen awake and in kiosk Lock Task as today; no new permission; Hindi strings added with the English ones.
8. Out of scope: engine and camera (ticket `batch-multi-face-engine-and-camera`), decision numbers (ticket `flash-batch-decision-core`), server fields (ticket `evidence-fields-and-server`).

## Proposed approach

| State | Screen | Entry / exit |
| --- | --- | --- |
| IDLE | "Step up to the camera" + direction badge | no face at least 140 px |
| TRACKING | face boxes (thin outline), per-person small progress ring | face present |
| CONFIRMED | list row "Asha K. · IN 08:57" + tone | policy `Confirm` then `AttendanceRepository.record` |
| REPEAT | row "Already recorded 08:57" | cooldown hit |
| ESCALATED | "Look at the camera" then buttons | 3 s then 6 s |
| DISABLED | legacy screen | fallbacks in Decision 6 |

Flow: camera frames -> `analyzeFrame` -> `FlashDecisionPolicy.decideAll` -> `FlashLaneController` -> repository
(`record` per confirmed track, one coroutine each, serialised by the existing Room transaction) -> list -> `SyncScheduler.requestNow` debounced 10 s.

Complexity: per confirmed person O(1) database work (the existing transaction). Offline: identical to legacy
(punch stored in Room, uploaded later). Battery: see engine ticket; this ticket adds only UI updates at 4 per second.

## Acceptance criteria

1. With the toggle in `IN`, three recorded test persons walking in within 2 s produce three events, all `IN`, with distinct `event_id` and consecutive `device_sequence`.
2. The same person standing in view for 20 s produces exactly one event and at most one "Already recorded" row.
3. A person whose track is unconfirmed at 6 s sees the legacy buttons; pressing one runs today's flow and records exactly as before.
4. On a `SELECT` device the direction toggle is visible at all times; changing it affects only later punches and is shown in the badge.
5. Authorization expiry, empty roster and kill switch each return the screen to legacy within 2 s (tests with fakes).
6. No row shows a full name unless `show_full_name` is true.
7. All new strings exist in English and Hindi (a unit test compares the key sets of the two files).
8. Failure path: a database error while recording shows "Could not save, please press the button", keeps the track unconfirmed, and no event is sent for it.
9. Re-running a confirmed track decision (policy emits `Confirm` twice by bug) records one event (controller keeps a `recorded` set per track id).

## Test plan

- Unit (JVM): `FlashLaneController` with fakes for repository, clock, policy; all states and fallbacks; direction toggle; strings key-set test.
- Instrumented: Espresso/screenshot test of the list for 0, 1, 6, 7 rows (manual if CI has no emulator).
- End-to-end: two volunteers on a debug device, gate set to `IN`; supervisor toggles on a `SELECT` device.
- Data checks: events table shows the right direction and sequence; no duplicate event within 30 s per person.
- Commands: `./gradlew testDebugUnitTest assembleDebug`.
- Expected pre-existing failures: none known.

## Back-of-envelope

| Item | Assumption (estimate) | Number | Consequence |
| --- | --- | --- | --- |
| Today per person | tap 1 s + pose 1 s + blink up to 8 s + capture 0.5 s + result hold 6 s | 3 to 16 s, serial | 200 people in 15 min need 3.3 s each; today queues for most of the crowd |
| Flash single lane | 1.2 s confirm + 1.5 s reset | 2.7 s, serial | 200 people take 9 minutes |
| Lane with batch (up to 4 at once) | confirm overlapped | effective under 1 s per person in groups | 200 people under 4 minutes |
| Gate throughput target | 1 kiosk | at least 20 people a minute at peak | meets a 200-person shift start per kiosk in 10 minutes |
| UI load | list updates | under 10 per minute | negligible |

Estimates; the rollout ticket measures real lane throughput.

## Risks

- Wrong direction at a `SELECT` gate: contained by the always-visible badge and by logging the toggle change time in the event (ticket `evidence-fields-and-server`).
- A person is recorded for someone standing behind them: contained by the policy (box size, track, identity consistency) and by showing the name immediately so they can object; supervisors can cancel via the existing server review (`Missing Checkout` report).
- Hot file: `MainActivity.kt` (665 lines). Put new logic in `FlashLaneController`; touch `MainActivity` only to host the view and call the controller; rebase before each story.

## Implementation stories

### S1. Lane controller with fakes
- Goal: all behaviour testable without Android.
- Depends on: ticket `flash-batch-decision-core` S3 (if absent: block this ticket and say so)
- Files: `app/src/main/java/com/bhickta/faceattendance/flash/FlashLaneController.kt` (new), `app/src/main/java/com/bhickta/faceattendance/flash/LaneState.kt` (new), `app/src/test/java/com/bhickta/faceattendance/flash/FlashLaneControllerTest.kt` (new)
- Steps: implement states and transitions from the table; interfaces `Recorder` (wraps `AttendanceRepository.record`), `Clock`, `LaneView`; `recorded` set per track id; cooldown outcome mapped to REPEAT; kill conditions of Decision 6.
- Verify: `./gradlew testDebugUnitTest --tests '*FlashLaneControllerTest'`.
- Done when: acceptance 1, 2, 3 (logic level), 5, 8, 9 pass.
- If it fails: double records under concurrency -> record per track inside one mutex.
- Stop and ask if: the repository's `record` signature needs changes beyond a wrapper -> use fallback: wrap with an adapter, do not edit the repository here.
- Commit: `feat(flash): add lane state machine with fallbacks`

### S2. Layout, strings and list view
- Goal: what people see.
- Depends on: S1
- Files: `app/src/main/res/layout/activity_main.xml`, `app/src/main/res/layout/item_lane_result.xml` (new), `app/src/main/res/values/strings.xml`, `app/src/main/res/values-hi/strings.xml`, `app/src/main/java/com/bhickta/faceattendance/flash/LaneResultAdapter.kt` (new), `app/src/test/java/com/bhickta/faceattendance/flash/StringsParityTest.kt` (new)
- Steps: add a hidden-by-default lane container (direction badge, list, hint line); strings for all texts (step up, look at the camera, already recorded, direction IN/OUT, supervisor toggle); the parity test reads both XML files and compares `name` sets; name masking helper `maskName(full, showFull)` pure and tested.
- Verify: `./gradlew testDebugUnitTest assembleDebug`; open the layout in a debug build.
- Done when: acceptance 6 and 7 pass.
- If it fails: parity test fails on plurals or formatted strings -> compare names only.
- Stop and ask if: design system assets are expected for this screen -> use fallback: reuse existing colours in `colors.xml` and flag for design review.
- Commit: `feat(app): add flash lane layout and strings`

### S3. Wire into MainActivity behind a flag
- Goal: real device behaviour, off by default.
- Depends on: S2, ticket `batch-multi-face-engine-and-camera` S3
- Files: `app/src/main/java/com/bhickta/faceattendance/MainActivity.kt`, `app/src/main/java/com/bhickta/faceattendance/device/DeviceConfigurationStore.kt`, `app/src/main/java/com/bhickta/faceattendance/sync/AttendanceApiClient.kt`
- Locate: `grep -n "startCamera\|updateButtons\|directionMode" app/src/main/java/com/bhickta/faceattendance/MainActivity.kt`
- Steps: read `flash_mode_enabled` and `flash_config` from the `sync_state` response (additive, missing means off) and store them; when on, `startCamera` also feeds frames to the controller; `updateButtons` hides legacy buttons for tracks not escalated (keep them visible and enabled in the escalation case); persist the supervisor direction toggle; debounce `SyncScheduler.requestNow` to one per 10 s in lane mode.
- Verify: `./gradlew testDebugUnitTest assembleDebug`; manual run with the flag off shows no change versus the previous build.
- Done when: flag off equals today's behaviour (checked by a test that the lane container stays `GONE`); flag on shows lane; acceptance 3, 4 pass on a device.
- If it fails: legacy and lane both react to the same face -> legacy `processing` flag must be respected by the controller; gate frames while `processing` is true.
- Stop and ask if: the server cannot yet send the flag -> use fallback: read it from a debug-only local override and say so.
- Commit: `feat(app): host the flash lane behind a device flag`

### S4. Operator note and hand-over
- Goal: supervisors and installers know how to use and disable it.
- Depends on: S3
- Files: `docs/ADMIN.md`, `docs/QUICKSTART.md`
- Steps: add "Flash and batch lane" section: what it does, gate direction rules, the supervisor toggle, how escalation looks, how to turn it off (server setting), troubleshooting (no recognition in bright backlight, standing too far).
- Verify: a person who has not read the code can follow it on a test device (record who tried it).
- Done when: sections exist and match the screen text.
- If it fails: wording mismatch -> copy strings from `strings.xml`.
- Stop and ask if: none.
- Commit: `docs: add flash lane operator guide`
