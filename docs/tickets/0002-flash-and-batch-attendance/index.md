# 0002 Flash mode and batch mode, together: fast hands-free punches with no loss of accuracy

Request: let a kiosk record attendance quickly (flash) and for several people at once (batch), used
together, without lowering recognition or anti-spoofing quality, so a gate keeps up at large scale.

Checked against: branch `main`, commit `1c96188`, 2026-12-19. Code read only; nothing was run on a device.
Neither mode exists today: `grep -rniE "flash|batch.?mode" app/src server docs` finds nothing relevant.

## Meaning of the two modes (decided)

- Flash mode: no button tap and no prompted blink. A person walks up, the kiosk confirms them from a few
  consecutive frames (target under 1.5 s median), records the punch, and is ready for the next person
  after 1.5 s. Direction comes from the gate setting, not a tap.
- Batch mode: the kiosk handles several faces in view at once (up to 4 processed per frame, up to 8 tracked),
  each person tracked, checked and punched separately. Evidence records which punches came from the same group.
- Together ("lane mode"): continuous multi-person tracking with the flash decision rule per person.
- Quality promise: the fast path may only accept what is at least as safe as today's flow. Anything less
  certain is escalated to today's flow (buttons plus blink challenge). Nothing is ever silently rejected or
  weakly accepted. This is proven by a non-inferiority test (ticket `quality-gate-shadow-and-rollout`) before any site turns it on.

## Findings that shape the design

1. Today one punch needs a tap, a neutral pose, a blink (fallback after 8 s), a still capture and a result shown for 6 s:
   `MainActivity.punch`, `ActiveLivenessChallenge`, `BLINK_FALLBACK_MS = 8_000`, `RESULT_VISIBLE_MS = 6_000`,
   `FaceCamera.capture` (`ImageCapture.takePicture`). The `processing` flag blocks everyone else meanwhile.
2. Exactly one face is allowed: `OfflineBiometricEngine.capture` returns `QualityRejected("multiple_faces")`
   and `FaceCamera` uses `faces.singleOrNull()`.
3. The face detector has no tracking (`FaceDetectorOptions` lacks `enableTracking()`), so faces cannot be followed across frames.
4. Anti-spoof evaluation is incomplete: `docs/ROADMAP.md` leaves "Replay, printed-photo and screen-photo evaluation" unchecked,
   and the active blink challenge is today's main defence against a static photo.
5. The 30 s duplicate cooldown (`AttendanceRepository.DUPLICATE_COOLDOWN_MILLIS`) throws `DuplicatePunchException`;
   in a hands-free lane a person who lingers would trigger it repeatedly.

## Tickets and order

| Order | File | Type | Priority | Depends on |
| --- | --- | --- | --- | --- |
| 1 | `flash-batch-decision-core.md` | Design + pure logic | P0 | none |
| 2 | `batch-multi-face-engine-and-camera.md` | Improvement | P0 | 1 |
| 3 | `flash-lane-screen-and-direction.md` | Feature | P0 | 1, 2 |
| 4 | `evidence-fields-and-server.md` | Improvement | P1 | none (additive) |
| 5 | `quality-gate-shadow-and-rollout.md` | Operations tool | P0 | 1, 2, 3, 4 |

Related plans in ticket 0001 (plain text, optional): `kiosk-matcher-speed-and-memory` (faster matching),
`recognition-accuracy-calibration` (thresholds and evaluation harness), `event-ingest-throughput` (server
speed for many punches). Each story says what to do if those are absent.

## Needs owner decision before dispatch

- None blocks starting. One decision is made here and should be confirmed before the first real site is switched on:
  flash mode replaces the prompted blink with passive liveness plus multi-frame checks (see ticket 1, Decision 4).
  It ships off by default per device and cannot be turned on until the evidence report in ticket 5 meets its numbers.
- Real faces are needed for the non-inferiority test (ticket 5). Collection, consent and retention follow the open
  decision already listed in ticket 0001 index for the accuracy ticket; if that is unanswered, ticket 5 S3 onward is parked.

## Shared rules

- Pure Kotlin logic (no Android classes) so `./gradlew testDebugUnitTest` can run it.
- Feature flag defaults to off everywhere; kill switch is a server setting delivered in `sync_state`, with the app keeping the legacy flow as the fallback.
- No frames or crops are stored or sent; embeddings stay in memory and are dropped when a track ends.
- Test commands: Android `./gradlew testDebugUnitTest assembleDebug` (`.github/workflows/android.yml`); server
  `ruff check server/face_attendance` and `python -m compileall -q server/face_attendance/face_attendance` (`.github/workflows/server.yml`).
