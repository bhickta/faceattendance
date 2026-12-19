# One safe rule decides when a face can be punched without a tap or a blink

| | |
| --- | --- |
| Type | Design + pure logic |
| Suggested priority | P0: every other flash and batch ticket plugs into this rule, and it defines what "no quality loss" means |
| Area | new `app/src/main/java/com/bhickta/faceattendance/flash/` (`TrackState.kt`, `FlashDecisionPolicy.kt`, `FlashConfig.kt`, `FrameBudget.kt`), tests under `app/src/test/java/com/bhickta/faceattendance/flash/`, reads `vision/CosineMatcher.kt` |
| Checked against | `main` @ `1c96188`, 2026-12-19, code read only |

## Problem

Staff want to walk up and be recorded in about a second, and several people arriving together should not wait
in single file. Today every person waits for a tap, a head pose and a blink. Speeding this up carelessly would let
photos, screens or look-alikes through, or record the wrong person. There is no written rule for when the
kiosk may be sure enough to skip the slow steps.

## Evidence

- Current accept rule, in `OfflineBiometricEngine`: `MATCH_THRESHOLD = 0.72f`, `MINIMUM_MATCH_MARGIN = 0.08f`,
  `LIVENESS_THRESHOLD = 0.85f` (passive, average of two MiniFASNet models), face at least 140 px, yaw at most 25 degrees, roll at most 20.
- Active check: `vision/ActiveLivenessChallenge.kt` (neutral within 8 degrees, then a blink; `skipBlink()` after 8 s fallback in `MainActivity.scheduleBlinkFallback`).
- Matching function: `CosineMatcher.best(probe, templates, threshold, minimumMargin)`.
- No frame-to-frame state exists anywhere: `OfflineBiometricEngine.identify(bitmap)` handles a single still.
- Thresholds are uncalibrated (roadmap item unchecked) and presentation-attack evaluation is unchecked.
- Not verified: genuine/impostor score distributions per frame, how much a 3-frame average improves scores, real passive-liveness behaviour on replay attacks.

## Decision (made on the owner's delegation)

1. Fast path is a strict subset of the legacy accept rule: every fast-path accept would also pass the legacy
   thresholds on each of its frames. Reason: guarantees "never weaker than today" by construction and is unit-testable.
2. A person is confirmed only after evidence from several frames of one tracked face (a "track"):
   - at least 3 qualifying frames out of the last 5, spanning at least 400 ms;
   - per frame: best score at least `MATCH_THRESHOLD + 0.04` (0.76), margin at least 0.10, passive liveness at least 0.90;
   - mean liveness over qualifying frames at least 0.92;
   - the top identity is the same person in every qualifying frame;
   - embeddings of qualifying frames agree with each other (cosine at least 0.85 pairwise), which catches a track that jumped between two people;
   - the decision uses the average of the qualifying embeddings, re-matched with the same threshold and margin.
   Reason: averaging cuts noise (should improve accuracy), time spread defeats a single lucky frame. All numbers are defaults, replaced by calibrated values from ticket 0001 `recognition-accuracy-calibration` S3 when it exists.
3. One identity per track and one punch per track. A second track resolving to the same person within 2 s puts both tracks on hold and escalates (spoof or face-tracking confusion). Reason: stops a photo shown next to a real face.
4. No prompted blink in fast path. Liveness evidence is passive score plus natural motion: at least one of (eye-open probability dips and recovers during the window, or head yaw changes by at least 3 degrees over the window). If neither is seen within 2 s the track escalates to the legacy challenge. Reason: removes the slow step but keeps a "real person is moving" signal; the owner confirms before first real use (index.md).
5. Escalation, not rejection: any track not confirmed within 3 s shows "Look at the camera"; at 6 s the legacy buttons and blink flow appear for that person. A track that fails liveness thresholds (below 0.85 average) is refused as today with the existing message. Reason: quality is never lower than today.
6. Pure Kotlin policy object with explicit inputs (frame observations) and outputs (`Confirm`, `Wait`, `Escalate`, `Hold`, `Reject`); time injected. Reason: testable on the JVM, replayable in shadow mode.
7. Out of scope: Android camera code, UI, server (other tickets); changing legacy thresholds.

## Proposed approach

| Type | Fields / behaviour |
| --- | --- |
| `FrameObservation` | trackId, timestampMs, faceBox, yaw, roll, eyeOpenProbability?, qualityOk, livenessScore, topPersonId?, topScore, runnerUpScore, embedding (256 floats, unit norm) |
| `FlashConfig` | all numbers above, clamped to safe ranges (score 0.72 to 0.95, margin 0.08 to 0.25, window frames 3 to 8); `FlashConfig.fromServer(map)` ignores bad values |
| `TrackState` | ring buffer of 5 observations, start time, last seen, decision state; dropped 1.5 s after the face leaves |
| `FlashDecisionPolicy.decide(track, now): Decision` | pure function, no clock reads |
| `FrameBudget` | given N faces and a per-frame budget (250 ms), choose which tracks to process now (largest first, then oldest unconfirmed), max 4 per frame |

Complexity: O(window) per decision, O(tracks) per frame; memory 8 tracks x 5 frames x 1 KB = 40 KB.

## Acceptance criteria

1. Property test: for 10,000 random observation sequences, whenever the policy returns `Confirm`, every contributing frame passes the legacy rule (score at least 0.72, margin at least 0.08, liveness at least 0.85) and the new stricter rule. Zero violations.
2. A track with 2 qualifying frames of 5 never confirms; with 3 spread over under 400 ms never confirms; with 3 over at least 400 ms confirms.
3. A track whose identity flips between two people (alternating top identity) never confirms and escalates.
4. Two tracks resolving to the same person within 2 s both return `Hold`, then `Escalate`; neither confirms.
5. A static photo trace (no eye dip, yaw change under 3 degrees, liveness 0.93) returns `Escalate` by 2 s and never `Confirm`.
6. A track unconfirmed at 3 s returns `Escalate` (prompt) and at 6 s `Escalate` (show buttons); time-outs are deterministic with the injected clock.
7. Bad config (strings, out of range) is ignored per field and the previous valid value stays; extreme server values are clamped.
8. `FrameBudget` never selects more than 4 tracks and never starves a track for more than 3 frames when 8 are present.
9. Re-running the same observation sequence produces identical decisions (no hidden state).

## Test plan

- Unit (Kotlin, JVM): policy, tracks, budget, config clamping; synthetic traces for genuine walk-up, photo, screen replay (high liveness but no motion), look-alike (margin low), track swap, two people close together, person leaving mid-window.
- Property tests with a seeded random generator for criterion 1 and 8.
- Integration: none in this ticket (pure logic). Ticket `batch-multi-face-engine-and-camera` wires it.
- Commands: `./gradlew testDebugUnitTest assembleDebug`.
- Expected pre-existing failures: none known.

## Back-of-envelope

| Item | Assumption (estimate) | Number | Consequence |
| --- | --- | --- | --- |
| Frames needed | 3 qualifying frames at 5 frames per second effective | 0.6 s minimum, 400 ms spread rule | median confirm about 0.8 to 1.2 s |
| Genuine pass rate | frame passes 0.76 / 0.10 / 0.90 about 80 percent (guess) | 3 of 5 passes with probability above 94 percent | most people confirm first try; escalation is rare |
| Safety margin | stricter than legacy by 0.04 score, 0.02 margin, 0.05 liveness | smaller false-accept rate per frame, then needs 3 agreeing frames | false accept falls roughly as the cube of the per-frame rate if frames were independent (they are correlated, so assume far less, to be measured) |
| Memory | 8 tracks x 5 x 1 KB | 40 KB | negligible |

All numbers are estimates; ticket `quality-gate-shadow-and-rollout` measures them.

## Risks

- Correlated frames give less protection than independence: contained by the time-spread rule, the pairwise consistency rule and the measured non-inferiority test.
- Too strict makes many escalate and flash saves no time: the shadow report shows the escalation rate; target under 15 percent of tracks.
- Clock jumps: use the monotonic clock value passed in; never wall time.
- Hot files: none (all new files).

## Implementation stories

### S1. Types, config and clamping
- Goal: data model and safe configuration.
- Depends on: none
- Files: `app/src/main/java/com/bhickta/faceattendance/flash/FrameObservation.kt` (new), `app/src/main/java/com/bhickta/faceattendance/flash/FlashConfig.kt` (new), `app/src/test/java/com/bhickta/faceattendance/flash/FlashConfigTest.kt` (new)
- Steps: define the types in the table; `FlashConfig` defaults as in Decision 2; `fromServer(Map<String, Any?>)` parses numbers, ignores wrong types, clamps to ranges; `isSaferThanLegacy()` asserts score at least 0.72, margin at least 0.08, liveness at least 0.85 and the config constructor throws otherwise.
- Verify: `./gradlew testDebugUnitTest --tests '*FlashConfigTest'`.
- Done when: acceptance 7 passes.
- If it fails: numbers arriving as Int vs Double -> accept `Number` and convert.
- Stop and ask if: legacy constants changed since this ticket was written (re-read `OfflineBiometricEngine` companion) -> block.
- Commit: `feat(flash): add observation types and clamped config`

### S2. Track state and frame budget
- Goal: per-person state and fair scheduling.
- Depends on: S1
- Files: `app/src/main/java/com/bhickta/faceattendance/flash/TrackState.kt` (new), `app/src/main/java/com/bhickta/faceattendance/flash/FrameBudget.kt` (new), `app/src/test/java/com/bhickta/faceattendance/flash/FrameBudgetTest.kt` (new), `app/src/test/java/com/bhickta/faceattendance/flash/TrackStateTest.kt` (new)
- Steps: ring buffer of 5; expiry 1.5 s after last seen; `FrameBudget.select(tracks, max = 4)`: sort by (unconfirmed first, age since last processed descending, box area descending).
- Verify: `./gradlew testDebugUnitTest --tests '*FrameBudgetTest' --tests '*TrackStateTest'`.
- Done when: acceptance 8 passes.
- If it fails: starvation in tests -> add last-processed time to the sort key.
- Stop and ask if: none.
- Commit: `feat(flash): add track buffer and frame budget`

### S3. Decision policy
- Goal: the safety rule in code.
- Depends on: S1, S2
- Files: `app/src/main/java/com/bhickta/faceattendance/flash/FlashDecisionPolicy.kt` (new), `app/src/test/java/com/bhickta/faceattendance/flash/FlashDecisionPolicyTest.kt` (new), `app/src/test/java/com/bhickta/faceattendance/flash/TraceFixtures.kt` (new)
- Steps: implement `decide` as in Decision 2 to 5 (qualifying-frame filter, identity agreement, pairwise cosine using a local dot product on unit vectors, motion evidence, duplicate-identity hold across tracks via a `decideAll(tracks, now)` wrapper, timeouts); write the fixtures for each synthetic trace; add the property tests.
- Verify: `./gradlew testDebugUnitTest --tests '*FlashDecisionPolicyTest'`.
- Done when: acceptance 1 to 6 and 9 pass.
- If it fails: property test finds a violation -> the stricter filter is applied after averaging instead of before; filter first.
- Stop and ask if: acceptance 5 cannot pass without rejecting genuine fixtures (motion rule too strict for real genuine traces) -> park (needs data; keep the story's other rules and set motion rule to escalate rather than reject).
- Commit: `feat(flash): add multi-frame confirm policy with legacy-subset guarantee`

### S4. Document the rule
- Goal: one place that explains the rule to HR and engineers.
- Depends on: S3
- Files: `docs/ARCHITECTURE.md`, `docs/MODEL_CARD.md`
- Steps: add a "Flash and batch decision rule" section with the numbers, the legacy-subset guarantee, escalation steps and the fact that defaults are uncalibrated; add to `MODEL_CARD.md` a line that flash numbers are provisional.
- Verify: read both sections; numbers match `FlashConfig` defaults (grep the constants).
- Done when: docs match code.
- If it fails: mismatch -> update the docs, never the reverse silently.
- Stop and ask if: none.
- Commit: `docs: describe the flash and batch decision rule`
