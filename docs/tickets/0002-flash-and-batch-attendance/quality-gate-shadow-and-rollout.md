# Prove flash and batch are as accurate as today before any site uses them

| | |
| --- | --- |
| Type | Operations tool |
| Suggested priority | P0: this is the "without losing quality at all" guarantee, in numbers |
| Area | new `tools/evaluation/` additions, `app/src/main/java/com/bhickta/faceattendance/flash/ShadowRecorder.kt` (new), `server/face_attendance/face_attendance/face_attendance/doctype/face_attendance_settings/`, `server/face_attendance/face_attendance/api/v1.py` (`sync_state`), `docs/MODEL_CARD.md`, `docs/ADMIN.md` |
| Checked against | `main` @ `1c96188`, 2026-12-19, code read only |

## Problem

Nobody can yet say that the fast path is as safe as the button-and-blink flow. If it lets in a photo, a screen
replay or the wrong person, or refuses real staff more often, the company loses trust in attendance. Sites need a
controlled way to try it, compare it, and switch it off instantly.

## Evidence

- Anti-spoof evaluation is unchecked in `docs/ROADMAP.md` ("Replay, printed-photo and screen-photo evaluation", "Recognition and liveness evaluation across real devices and users").
- No evaluation tooling exists in the repo (`ls tools` shows no evaluation folder at `main` @ `1c96188`; ticket 0001 `recognition-accuracy-calibration` S1 plans `tools/evaluation/`).
- No server-controlled feature flag exists: `api/v1.py::sync_state` returns only branch, gate, direction mode, assignment version and lease.
- `Face Attendance Settings` holds `attendance_authority`, `event_retention_days`, `allow_self_registration` (`face_attendance_settings.json`).
- The legacy flow is the reference: thresholds and liveness in `OfflineBiometricEngine`, active blink in `ActiveLivenessChallenge`.
- Not verified: how many sites and devices will pilot, available attack-material (printed photos, phones, tablets), who may run attack tests on kiosks.

## Decision (made on the owner's delegation)

1. Non-inferiority, not "looks fine": flash must meet all of these against legacy on the same data, with 95 percent confidence intervals reported:
   - impostor accept rate (wrong person accepted) no higher than legacy, upper bound of the difference at most 0 at the data's resolution, and in any case absolute rate at most 1 in 10,000 punches on the pilot data (pilot size permitting; if the data cannot support it, the report says "unproven" and rollout stops);
   - presentation-attack accept rate (printed photo, phone screen, tablet video, 3 attacks per device per class) of 0 accepted out of at least 300 attempts per class (rule of three upper bound about 1 percent, stated honestly) and never higher than legacy;
   - genuine first-attempt success at least 90 percent in flash, escalation rate at most 15 percent, final genuine success (including escalation) no lower than legacy;
   - median confirm time at most 1.5 s, p95 at most 3 s.
   Reason: each metric guards one way quality could silently drop.
2. Three phases, each with an exit rule: (A) shadow: flash decision computed in the background on devices running legacy, logged and compared, never acting; (B) pilot: flash on at 1 site, then 5 sites, with legacy buttons always available and daily review of the Flash Quality report; (C) general availability per device by setting.
3. Shadow comparison: when a person completes a legacy punch, `ShadowRecorder` stores (locally, then in the event's evidence fields via ticket `evidence-fields-and-server`) what the flash policy decided for the same track (`Confirm` same person, `Confirm` different person, `Wait`/`Escalate`). Disagreements of type "different person" must be zero in phase A; any one blocks phase B and is investigated. Reason: cheapest honest evidence on real faces without risk.
4. Attack tests use staff volunteers or consented material only, run by an owner-named tester at a test kiosk (not production), results kept as counts, no images stored. Reason: privacy and safety.
5. Kill switch: `Face Attendance Settings.flash_mode_enabled` (default off) and per-device override `flash_mode` on `Attendance Device` (`Off` | `Shadow` | `On`, default Off), delivered in `sync_state` (additive keys); devices apply within one sync (at most 15 minutes, or at next punch sync). Reason: instant, no release needed. Rollback never requires app update.
6. Auto-fallback in the app (from ticket `flash-lane-screen-and-direction`) is not a substitute for this switch; both exist.
7. Out of scope: building the policy, engine and UI (other tickets), training new liveness models, changing thresholds (use outputs of ticket 0001 calibration when available).

## Proposed approach

| Piece | What |
| --- | --- |
| Settings | `flash_mode_enabled` (Check, default 0); device field `flash_mode` (Select, default `Off`); `sync_state` returns `flash_mode` and `flash_config` only when the global flag is on and the device is not `Off` |
| Shadow | `ShadowRecorder` hooks the engine's `analyzeFrame` output during legacy punches and writes a small `shadow_decision` JSON on the event (additive field, nullable) |
| Evaluation | `tools/evaluation/flash_noninferiority.py` reads exported counts (CSV: mode, outcome, latency, person, attack class) and prints the metrics and intervals; `docs/evaluation/flash-report.md` is the output |
| Attack protocol | `docs/evaluation/attack-protocol.md` (new): materials, distances 0.5 to 1.5 m, lighting cases, counts, who signs off |
| Review | daily check of the Flash Quality report during pilot, owner sign-off line in the report |

Failure behaviour: if `sync_state` fails, devices keep the last known setting for at most 24 hours, then fall back to Off. Idempotency: setting changes are idempotent flags.

## Acceptance criteria

1. With the global flag off, a device in `On` behaves exactly like legacy (test: lane container stays hidden, no `analyzeFrame` call).
2. Flipping a device from `On` to `Off` returns it to legacy on its next sync and within 24 hours worst case, verified in a test with a fake clock.
3. In shadow mode a legacy punch is unchanged in body, direction, timing and result, and carries one `shadow_decision` value; a crash inside the shadow code never affects the punch (fault-injection test).
4. The non-inferiority script, given a fixture with known counts, outputs the same intervals as a hand calculation (Wilson interval) and exits non-zero when any rule in Decision 1 fails.
5. A report exists in `docs/evaluation/flash-report.md` with dataset size, devices, dates, intervals, escalation rate, latency, and a signed pass or fail; rollout to phase B is blocked in the runbook unless it says pass for phase A.
6. Re-running the evaluation script on the same input changes nothing (deterministic, fixed seed).
7. Failure path: missing or malformed input rows are counted and reported, not silently dropped; the script fails if more than 1 percent of rows are malformed.

## Test plan

- Unit (Python): interval math, rule evaluation, malformed row handling: `python -m pytest tools/evaluation -q`.
- Unit (Kotlin): settings parsing (`flash_mode` values), fallback timer, shadow fault-injection.
- Integration: test site with two devices, one Shadow one On; flip settings; observe sync results.
- End-to-end: attack protocol dry run with 10 attempts per class to validate the form.
- Data checks: `select capture_mode, count(*) from tabFace Attendance Event group by capture_mode` and the shadow disagreement count equal the report.
- Commands: `ruff check server/face_attendance`; `python -m pytest tools/evaluation -q`; `./gradlew testDebugUnitTest assembleDebug`.
- Expected pre-existing failures: none known.

## Back-of-envelope

| Item | Assumption (estimate) | Number | Consequence |
| --- | --- | --- | --- |
| Shadow sample | 5 pilot sites x 25 staff x 2 punches x 10 days | 2,500 comparisons | enough to see a 1 percent disagreement, not a 1-in-10,000 one |
| Attack tests | 3 classes x 3 devices x 100 attempts | 900 attempts | rule of three bound about 0.33 percent per class if zero accepted |
| Impostor accept evidence | 2,500 genuine punches only measure wrong-person at about 1 in 1,000 | cannot prove 1e-4 | the report must say what is proven; larger-roster proof uses simulation from ticket 0001 calibration |
| Settings traffic | 2,000 devices x 1 sync / 15 min | 2.2 per second, 40 bytes extra each | negligible |
| Rollout time | shadow 2 weeks, pilot 2 weeks, expansion in steps of 10 percent weekly | about 10 weeks to full | schedule honest |

## Risks

- Too little data to prove the strict bound: the rule says stop and report "unproven"; owner may extend phase A.
- Shadow code slows the legacy flow: it runs after the legacy result on a background thread; acceptance 3 covers it.
- Attack material evolves (deepfake video, 3D masks): the report states what was tested; not a claim of general safety.
- Hot files: `api/v1.py` (`sync_state`), `MainActivity.kt` (hosts shadow hooks); keep edits tiny.

## Implementation stories

### S1. Server flags and `sync_state`
- Goal: the kill switch.
- Depends on: none
- Files: `server/face_attendance/face_attendance/face_attendance/doctype/face_attendance_settings/face_attendance_settings.json`, `server/face_attendance/face_attendance/face_attendance/doctype/attendance_device/attendance_device.json`, `server/face_attendance/face_attendance/face_attendance/doctype/attendance_device/attendance_device.js` (only if the form needs a hint), `server/face_attendance/face_attendance/api/v1.py`, `server/face_attendance/face_attendance/flash_flags.py` (new, pure), `server/face_attendance/face_attendance/tests/test_flash_flags.py` (new), `docs/API.md`, `docs/openapi-device-v1.yaml` (new or edit)
- Steps: write the contract first; `effective_flash_mode(global_enabled, device_mode) -> "Off"|"Shadow"|"On"` pure (global off forces Off); add keys to `sync_state` and `activate_device` responses; add fields with defaults off.
- Verify: `python -m pytest server/face_attendance -q`; `ruff check server/face_attendance`; CI JSON validation.
- Done when: acceptance 1 and 2 pass at server level; default responses contain no flash keys or `flash_mode: "Off"`.
- If it fails: Single doctype value missing on old sites -> `or 0` in the read.
- Stop and ask if: none.
- Commit: `feat(server): add flash mode kill switch and per-device setting`

### S2. Kiosk setting handling and 24 hour fallback
- Goal: obey the switch, fail safe.
- Depends on: S1, ticket `flash-lane-screen-and-direction` S3 (skip and say so if absent)
- Files: `app/src/main/java/com/bhickta/faceattendance/device/DeviceConfigurationStore.kt`, `app/src/main/java/com/bhickta/faceattendance/sync/AttendanceApiClient.kt`, `app/src/main/java/com/bhickta/faceattendance/sync/AttendanceSyncWorker.kt`, `app/src/main/java/com/bhickta/faceattendance/flash/FlashSwitch.kt` (new, pure), `app/src/test/java/com/bhickta/faceattendance/flash/FlashSwitchTest.kt` (new)
- Steps: parse `flash_mode`; store value and the elapsed-realtime of the last good sync; `FlashSwitch.effective(stored, lastSyncAge)` returns Off when older than 24 h.
- Verify: `./gradlew testDebugUnitTest assembleDebug`.
- Done when: acceptance 2 passes.
- If it fails: wall-clock changes break the timer -> use `SystemClock.elapsedRealtime` (as `ClockTrust` does).
- Stop and ask if: none.
- Commit: `feat(app): honour the server flash switch with a safe fallback`

### S3. Shadow recorder
- Goal: evidence on real faces with no risk.
- Depends on: S2, tickets `flash-batch-decision-core` S3 and `batch-multi-face-engine-and-camera` S2, and `evidence-fields-and-server` S3 (skip and say so if any is absent)
- Files: `app/src/main/java/com/bhickta/faceattendance/flash/ShadowRecorder.kt` (new), `app/src/main/java/com/bhickta/faceattendance/MainActivity.kt`, `app/src/main/java/com/bhickta/faceattendance/attendance/AttendanceModels.kt`, `app/src/test/java/com/bhickta/faceattendance/flash/ShadowRecorderTest.kt` (new)
- Steps: in `Shadow` mode, during a legacy punch run `analyzeFrame` on analysis frames in a background coroutine feeding `FlashDecisionPolicy`; at legacy completion store `shadow_decision` (`SAME`, `DIFFERENT`, `UNDECIDED`, `ESCALATED`) via the evidence field; swallow and log all errors; cap shadow work to 2 faces per frame.
- Verify: `./gradlew testDebugUnitTest assembleDebug`; fault injection test throws inside shadow, punch still succeeds.
- Done when: acceptance 3 passes.
- If it fails: legacy latency rises -> shadow frames compete with the legacy capture; pause shadow while `takePicture` runs.
- Stop and ask if: shadow work raises legacy median punch time by more than 100 ms in a device test -> use fallback: shadow only during the 3 s after a legacy result.
- Commit: `feat(app): record shadow flash decisions during legacy punches`

### S4. Non-inferiority evaluation script and protocol
- Goal: pass or fail in numbers.
- Depends on: none (pure Python)
- Files: `tools/evaluation/flash_noninferiority.py` (new), `tools/evaluation/test_flash_noninferiority.py` (new), `docs/evaluation/attack-protocol.md` (new), `docs/evaluation/flash-report-template.md` (new)
- Steps: implement Wilson intervals, the four rule checks from Decision 1, exit code 1 on failure or malformed rows over 1 percent; write the protocol and the report template with a sign-off line.
- Verify: `python -m pytest tools/evaluation -q`.
- Done when: acceptance 4, 6, 7 pass.
- If it fails: intervals off by rounding -> compare to a hand calculation in the test with tolerance 1e-3.
- Stop and ask if: owner changes target numbers -> use fallback: expose them as command-line arguments with the defaults in Decision 1.
- Commit: `feat(evaluation): add flash non-inferiority check and attack protocol`

### S5. Run phases and publish the result
- Goal: decide with evidence.
- Depends on: S1 to S4 and tickets `flash-batch-decision-core`, `batch-multi-face-engine-and-camera`, `flash-lane-screen-and-direction`, `evidence-fields-and-server`
- Files: `docs/evaluation/flash-report.md` (new), `docs/MODEL_CARD.md`, `docs/ADMIN.md`, `docs/ROADMAP.md`
- Steps: phase A for 14 days at 1 test site, then export counts and run the script; if it passes run phase B at 1 site for 14 days, then 5 sites; fill the report; update the roadmap items (only tick what was actually evaluated); document how to enable and disable per device.
- Verify: report has numbers, intervals, sign-off, date; ADMIN steps tested by someone new.
- Done when: pass or fail is recorded per phase and the settings reflect it.
- If it fails: a rule fails -> keep flash `Off`, file the specific cause (for example escalation 22 percent) in the report, and open a follow-up ticket rather than loosening a rule.
- Stop and ask if: any "different person" disagreement in phase A or any accepted attack -> block (investigate before anything else).
- Commit: `docs(evaluation): publish flash and batch quality report`
