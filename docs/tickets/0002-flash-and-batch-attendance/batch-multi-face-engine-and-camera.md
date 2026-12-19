# The kiosk camera follows and checks several faces at once

| | |
| --- | --- |
| Type | Improvement |
| Suggested priority | P0: flash and batch are impossible until the engine accepts more than one face and follows each across frames |
| Area | `app/src/main/java/com/bhickta/faceattendance/vision/FaceCamera.kt`, `.../vision/OfflineBiometricEngine.kt`, `.../vision/BiometricEngine.kt`, new `.../vision/FaceFrameProcessor.kt`, new `.../vision/YuvFrames.kt` |
| Checked against | `main` @ `1c96188`, 2026-12-19, code read only |

## Problem

When two people stand in front of the kiosk it refuses both ("multiple faces"), and a person has to stop for
a full still-photo capture before anything is recognised. A group arriving together cannot be handled, and every
person waits for the slow photo step.

## Evidence

- `OfflineBiometricEngine.capture`: `if (faces.size > 1) return CaptureResult.QualityRejected("multiple_faces")`; one `Mat` and one `Face` per call.
- `BiometricEngine.identify(bitmap: Bitmap): BiometricResult` returns one result for one still.
- `FaceCamera.start`: `ImageAnalysis` with `STRATEGY_KEEP_ONLY_LATEST`, no target resolution set; the analyzer only reports `FaceObservation(faceCount, yaw, eyesOpen)` using `faces.singleOrNull()`. Recognition uses `ImageCapture.takePicture` (`CAPTURE_MODE_MINIMIZE_LATENCY`) then JPEG decode and rotate.
- `FaceDetectorOptions` in `FaceCamera` and in `OfflineBiometricEngine` are built without `enableTracking()` (ML Kit's tracking id).
- Pipeline stages per face exist as private functions: `passesPoseAndSize`, `imageQuality`, `passiveLiveness`, `align`, `embedding`.
- `MINIMUM_FACE_PIXELS = 140` on a frame downscaled to at most `MAXIMUM_WORKING_DIMENSION = 1280`.
- Not verified: default analysis resolution (assumed 640 x 480, below what a 140 px face needs at 1 m, to confirm in S1), conversion cost of YUV to RGBA per frame, ML Kit tracking-id stability behind masks and at the frame edge, per-face inference time on the target phone.

## Decision (made on the owner's delegation)

1. Add a second entry point `analyzeFrame(frame: Bitmap): List<FaceResult>` returning one result per processed face (box, trackId, quality ok, liveness, top-two match, unit embedding). `identify(bitmap)` stays unchanged for the legacy flow. Reason: zero risk to today's path.
2. Run recognition on analysis frames (YUV to bitmap at 1280 x 720 target), not on `takePicture`. Reason: removes the 300 to 800 ms still capture (estimate); the same quality gates run on the same pixels the engine sees, so quality is guarded by the gates, not by the capture method. If frame quality fails the gates, the person escalates to the legacy flow.
3. Enable ML Kit tracking (`enableTracking()`) and keep `PERFORMANCE_MODE_ACCURATE` for the engine detector; use the tracking id as the track key, with a guard: if the id changes while the box overlaps the previous box by at least 70 percent, treat as the same track (ids can reset). Pairwise embedding consistency in the decision policy backs this up.
4. Per frame budget: detect all faces once (about 30 ms, estimate), then run quality, liveness, align and embed for at most 4 faces chosen by `FrameBudget` (ticket `flash-batch-decision-core`). Reason: bounds CPU and heat; other faces get their turn on the next frames.
5. Faces smaller than the minimum (140 px) are ignored for punching and shown as "come closer"; at most 8 are tracked. Reason: avoids punching people in the background of a lane.
6. Face crops, bitmaps and embeddings never leave memory and are released at the end of each frame (the existing `Mat.release()` discipline is kept).
7. Rejected: running recognition on the preview surface bitmap (quality differs), a second thread pool per face (contention on a 4-core phone).
8. Out of scope: UI, direction, server fields.

## Proposed approach

| Stage | Today | Flash / batch |
| --- | --- | --- |
| Frame source | `takePicture` still after a tap | analysis frames 1280 x 720, latest-only |
| Detect | one face, then single | all faces with tracking ids |
| Per face | once | per tracked face, up to 4 per frame |
| Output | one `BiometricResult` | `List<FaceResult>` fed to `FlashDecisionPolicy` |
| Cadence | event driven | about 4 to 6 processed frames per second while at least one face is at least 140 px; 2 fps probe otherwise |

Complexity: detection O(1) per frame, per-face stages O(faces processed) with matching O(N x 256) per face
(N is the site roster, see ticket 0001 `kiosk-matcher-speed-and-memory`). Memory: one frame (about 3.7 MB at 1280 x 720 RGBA) reused via a buffer pool.

Device notes: kiosks are dedicated, plugged-in phones (Device Owner and Lock Task in `KioskController`; mains power not verified). Continuous analysis raises temperature and battery draw: idle probe at 2 fps, heavy path only when a large enough face is present, and drop to 2 fps when `PowerManager.getCurrentThermalStatus()` is `THERMAL_STATUS_MODERATE` or worse. No new permissions (camera already declared); no store-policy change since this is a managed, non-store app (not verified: check `app/src/main/AndroidManifest.xml` for distribution assumptions).

## Acceptance criteria

1. With two faces in a recorded test frame the engine returns two `FaceResult` entries with distinct track ids; `identify(bitmap)` on the same frame still returns `NoMatch` for multiple faces (legacy unchanged).
2. For 1,000 stored single-face frames, `analyzeFrame` yields the same top identity and a score within 1e-4 of `identify` for the same crop pipeline (parity), except frames that fail gates in both.
3. Per-face quality, liveness and alignment gates are identical to `identify` (same constants, shared code, no copies).
4. At most 4 faces are processed in a frame even when 8 are present; none is skipped for more than 3 consecutive frames.
5. Median processing time per frame with 1 face under 120 ms and with 4 faces under 400 ms on the reference phone (targets; measured in ticket `quality-gate-shadow-and-rollout`); if exceeded, the frame budget lowers to 2 faces automatically.
6. Thermal status moderate or worse reduces analysis to 2 fps within 2 s (unit test with a fake thermal provider).
7. Failure path: any exception inside a face's processing returns `Unavailable` for that face only; other faces and the camera keep working; three consecutive failures disable flash mode and fall back to legacy.
8. No bitmap or `Mat` leaks: after 10,000 frames in a test loop native memory growth stays under 5 MB (instrumented, manual).

## Test plan

- Unit (JVM): the frame scheduling and thermal governor (pure), track-key stabilisation by box overlap, budget selection.
- Instrumented (device, manual or CI emulator where possible): fixtures of recorded frames in `app/src/androidTest/assets/frames/` (new; synthetic or consented only, never real staff without consent), parity test for criterion 2.
- End-to-end: debug build, two volunteers walking in together, logcat shows two tracks.
- Commands: `./gradlew testDebugUnitTest assembleDebug`; instrumented `./gradlew connectedDebugAndroidTest` on a device.
- Expected pre-existing failures: none known.

## Back-of-envelope

| Item | Assumption (estimate) | Number | Consequence |
| --- | --- | --- | --- |
| Per face work | liveness 2 nets about 10 ms each, embed about 25 ms, align and quality about 5 ms | about 50 ms | 4 faces about 200 ms, plus 30 ms detect |
| Frame rate | 250 ms budget | 4 processed frames per second | 3 confirming frames over about 0.75 s |
| Dropped still capture | 300 to 800 ms saved | per person | main source of "flash" speed |
| Frame memory | 1280 x 720 x 4 B | 3.7 MB, pooled | no per-frame allocation churn |
| Heat | 100 percent of 1 big core + NPU-less DNN | assume throttling after minutes under continuous load | idle probe at 2 fps; heavy path only with a face present |

Estimates; measured later.

## Risks

- Quality drop from video frames vs still photos (compression, motion blur, exposure): the same sharpness and brightness gates apply; blurry frames are simply not counted, the person escalates.
- ML Kit id switching: mitigated by box-overlap rule and embedding consistency.
- Hot files: `OfflineBiometricEngine.kt` (also edited by tickets 0001 matcher and calibration) and `FaceCamera.kt`. Extract shared per-face stages into a new file in S1 so later edits to `identify` stay small; rebase before each story.

## Implementation stories

### S1. Extract the per-face stages without changing behaviour
- Goal: reuse, not copy, the gates.
- Depends on: none
- Files: `app/src/main/java/com/bhickta/faceattendance/vision/FaceStages.kt` (new), `app/src/main/java/com/bhickta/faceattendance/vision/OfflineBiometricEngine.kt`
- Locate: `grep -n "passesPoseAndSize\|imageQuality\|passiveLiveness\|private fun align\|private fun embedding" app/src/main/java/com/bhickta/faceattendance/vision/OfflineBiometricEngine.kt`
- Steps: move those functions and their constants into an internal class `FaceStages(models)` used by `capture`; no logic edits; record in the commit that the diff is a pure move.
- Verify: `./gradlew testDebugUnitTest assembleDebug`; the existing `CosineMatcherTest` and others still pass; manual legacy punch on a device works.
- Done when: `git diff --stat` shows only moves plus delegating calls.
- If it fails: Mat lifetimes broken by the move -> keep `try/finally release` blocks exactly as they were.
- Stop and ask if: moved code needs signature changes beyond visibility -> use fallback: leave functions in place and call them via an internal accessor.
- Commit: `refactor(vision): extract per-face stages for reuse`

### S2. Multi-face detection with tracking and `analyzeFrame`
- Goal: the new engine entry point.
- Depends on: S1, ticket `flash-batch-decision-core` S1
- Files: `app/src/main/java/com/bhickta/faceattendance/vision/BiometricEngine.kt`, `app/src/main/java/com/bhickta/faceattendance/vision/OfflineBiometricEngine.kt`, `app/src/main/java/com/bhickta/faceattendance/vision/FaceFrameProcessor.kt` (new), `app/src/test/java/com/bhickta/faceattendance/vision/FaceFrameProcessorTest.kt` (new)
- Steps: add `suspend fun analyzeFrame(frame: Bitmap, budget: Int): List<FaceResult> = emptyList()` to the interface with a default (so `UnavailableBiometricEngine` compiles); implement it in `OfflineBiometricEngine` with a second detector built with `enableTracking()`; process the selected faces with `FaceStages`; apply the box-overlap track-id stabiliser in `FaceFrameProcessor` (pure, testable); never throw out of the function.
- Verify: `./gradlew testDebugUnitTest assembleDebug`.
- Done when: acceptance 1, 3, 4 (unit level), 7 hold.
- If it fails: ML Kit rejects two detectors at once on a low-memory phone -> reuse one detector configured with tracking for both paths (tracking ids are ignored by legacy).
- Stop and ask if: enabling tracking changes legacy results in the parity test -> use fallback: keep two detectors.
- Commit: `feat(vision): analyze several tracked faces per frame`

### S3. Analysis frames at the right size, with idle and thermal governor
- Goal: usable frames at low cost.
- Depends on: S2
- Files: `app/src/main/java/com/bhickta/faceattendance/vision/FaceCamera.kt`, `app/src/main/java/com/bhickta/faceattendance/vision/YuvFrames.kt` (new), `app/src/main/java/com/bhickta/faceattendance/vision/ThermalGovernor.kt` (new), `app/src/test/java/com/bhickta/faceattendance/vision/ThermalGovernorTest.kt` (new)
- Steps: set `ImageAnalysis.Builder().setTargetResolution(Size(1280, 720))` (verify the actual delivered size and log it); convert YUV_420_888 to a pooled RGBA bitmap applying the rotation; add a `frames: Flow<Bitmap>` or callback used only when flash mode is enabled (legacy callback untouched); governor chooses 2 fps idle, 4 to 6 fps active, 2 fps when thermal status is moderate or worse.
- Verify: `./gradlew testDebugUnitTest assembleDebug`; on a device, logcat shows frame size and fps.
- Done when: acceptance 5 (timing log exists), 6 and 8 hold; delivered size is recorded in the ticket's measurement doc.
- If it fails: device delivers only 640 x 480 -> record it; faces under 140 px at the gate distance then escalate; note the supported-hardware requirement for the owner.
- Stop and ask if: delivered resolution is below 960 x 540 on the reference device -> park (hardware qualification decision).
- Commit: `feat(camera): deliver analysis frames at 720p with a thermal governor`

### S4. Measure
- Goal: replace estimates.
- Depends on: S3
- Files: `docs/capacity-baseline.md` (edit or new)
- Steps: on the reference phone record per-stage ms, per-frame ms for 1, 2, 4 faces, fps, temperature after 10 minutes of continuous presence.
- Verify: numbers pasted with device model and Android version.
- Done when: this ticket's estimate rows are replaced; failures against acceptance 5 are listed.
- If it fails: no device -> label "not measured".
- Stop and ask if: 4-face frame over 600 ms -> use fallback: lower default budget to 2 faces.
- Commit: `docs(capacity): record multi-face frame timings`
