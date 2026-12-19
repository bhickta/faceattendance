# Recognition stays accurate as the number of employees grows

| | |
| --- | --- |
| Type | Improvement |
| Suggested priority | P1: wrong-person punches and refused genuine punches both rise with roster size, and the thresholds were never calibrated |
| Area | `app/src/main/java/com/bhickta/faceattendance/vision/OfflineBiometricEngine.kt` (`MATCH_THRESHOLD`, `MINIMUM_MATCH_MARGIN`, `LIVENESS_THRESHOLD`), `.../vision/CosineMatcher.kt`, `.../vision/EnrollmentAggregator.kt`, `server/face_attendance/face_attendance/vision.py`, `.../api/v1.py` (`_disposition`, `_ingest_event`), new `tools/evaluation/`, `docs/MODEL_CARD.md` |
| Checked against | `main` @ `fd411c5`, 2026-12-19, code read only |

## Problem

Staff at a gate may be refused although they are enrolled, or, rarely, be recorded as someone else. The
chance of recording the wrong person grows with the number of people the kiosk compares against. Nobody has
measured these error rates on real faces, so the current accept settings are a guess, and HR has no way to see
which punches were close calls.

## Evidence

- `OfflineBiometricEngine` constants: `MATCH_THRESHOLD = 0.72f`, `MINIMUM_MATCH_MARGIN = 0.08f`, `LIVENESS_THRESHOLD = 0.85f`.
- `docs/ROADMAP.md`: "Calibrate accept/reject thresholds using deployment data" and "Recognition and liveness
  evaluation across real devices and users" are unchecked. `docs/MODEL_CARD.md` records model provenance and limits of published metrics (read it in S1 to quote exact numbers; not read for this ticket).
- `CosineMatcher.best` accepts only if the best score is at least the threshold and beats the runner-up by at least the margin.
  So a person with a lookalike on the same roster is refused, not mistaken, which is safe but raises false rejects as the roster grows.
- Evidence sent per punch (`RecognitionEvidence`, `_ingest_event` fields): `match_score`, `liveness_score`, `model_version`,
  `template_version`, `roster_version`. The runner-up score and margin are not recorded, so close calls cannot be audited.
- Each employee has one averaged template (`vision.build_template`, up to `MAXIMUM_ENROLLMENT_PHOTOS = 10` photos; `EnrollmentAggregator.kt` on the kiosk).
  A single template cannot cover glasses, mask, beard, light changes or ageing.
- `api/v1.py::_disposition` never looks at score or liveness; low-quality accepted punches go straight to `Employee Checkin`.
- Not verified: the real score distributions, hardware differences, the effect of the face being enrolled from a profile photo (`register_face_from_profile_picture`) versus on-device capture.

## Decision (made on the owner's delegation)

1. First build the measurement tool, then change numbers. Reason: no setting may be changed without a curve.
2. The evaluation tool reads a labelled folder of embeddings produced by the real engine (`tools/evaluation/`), computes genuine and impostor score distributions, then FRR and FAR for thresholds at roster sizes 25, 200, 1,500 and 5,000 by simulation (sample N-1 impostors per probe). It outputs the threshold meeting a target FAR per site roster size. Reason: shows how the right threshold depends on roster size.
3. Target error rates (owner-adjustable, defaults chosen now): per-probe false accept under 1 in 100,000 at the largest allowed roster; false reject under 3 percent on first attempt; 99.5 percent within three attempts.
4. Threshold and margin become signed server-delivered configuration per roster-size band (the response of `sync_state`), with the compiled values as fallback. Reason: tune without an app release; the matcher already takes them as arguments.
5. Record runner-up score and margin with every punch (additive fields `runner_up_score`, `margin`) and store them on `Face Attendance Event`; new events below a configurable review band are flagged `Quarantined` with reason `low_confidence`, default band off. Reason: audit trail first, policy second.
6. Allow up to 3 templates per person (new `Biometric Template` rows per `template_slot`), added automatically only through supervisor-approved on-device re-enrollment; matching uses the best slot per person. Not started until data shows single-template false rejects are the main error. Needs measured evidence first (S4 decides).
7. Never raise accept strictness silently: any change to `MATCH_THRESHOLD` ships behind the server config and is logged.
8. Out of scope: replacing the model, liveness model retraining, non-biometric fallback UI (roadmap item, separate work).

## Needs owner decision before dispatch

Collecting a labelled evaluation set means capturing real employees' faces, scores or embeddings, with
consent and a stated retention. Who is allowed to collect it, where it is stored and when it is deleted is
a privacy and data-ownership choice. Stories S2 to S5 are parked until it is answered. S1 uses synthetic
score distributions and can run now.

## Proposed approach

| Piece | Design |
| --- | --- |
| `tools/evaluation/evaluate.py` (new) | inputs: CSV of `person_id, device, session, embedding_b64`; outputs: ROC points, thresholds per N, report in `docs/evaluation/` |
| `tools/evaluation/simulate.py` (new) | fits or resamples score distributions to project FAR at larger N when data has fewer people |
| Kiosk | reads `threshold`, `margin`, `liveness_threshold` from `sync_state` response; clamps to safe bounds (threshold 0.55 to 0.90, margin 0.02 to 0.20) so a bad config cannot disable matching |
| Evidence | `RecognitionEvidence` gets `runnerUpScore`, `margin`; `AttendanceEventEntity` + Room migration; `AttendanceApiClient` payload additive keys |
| Server | `_ingest_event` stores both; `REQUIRED_EVENT_FIELDS` unchanged (old kiosks keep working); `_disposition` supports `low_confidence` |
| Bands | config table: roster up to 100, 101 to 1,000, 1,001 to 5,000 with different thresholds |

FAR relation used for planning: with one-to-one false accept rate f at a threshold and N people on the roster, probe false accept is about 1 - (1 - f)^N, close to N x f for small values. Example: f = 1e-6, N = 25 gives 2.5e-5; N = 5,000 gives 5e-3 (illustrative numbers, replaced by measurements).

## Acceptance criteria

1. The evaluation tool, given a fixture of synthetic scores (genuine mean 0.85 sd 0.06, impostor mean 0.25 sd 0.10), reproduces the analytic FAR and FRR within 5 percent and writes a report listing the threshold for each roster size band.
2. Server config round-trips: the kiosk uses the delivered threshold; out-of-range values are clamped; missing values fall back to compiled constants.
3. Every punch stored after the change includes `margin` and `runner_up_score` (unless sent by an old app version, then empty).
4. With the review band enabled in a test, a punch with margin below the band is stored as `Quarantined / low_confidence` and no `Employee Checkin` is created; with the band off nothing changes.
5. A kiosk on a site with 5,000 people uses the band for 1,001 to 5,000, a 25-person site uses the first band (unit tests on the band selector).
6. Failure path: a malformed config (string instead of number) is ignored and the previous valid config stays in use.
7. `docs/MODEL_CARD.md` lists the measured curves, dataset size, devices and date, and states what the numbers do not cover.

## Test plan

- Unit (Kotlin): band selector, config clamping, evidence fields, Room migration test for the added columns (`app/schemas/...AttendanceDatabase/` gets a version 2 JSON).
- Unit (Python): evaluation math against analytic values; `_disposition` with margin; settings validation.
- Integration: kiosk debug build against a test site with the band on, replay 200 scripted probes through a fake engine.
- Data checks: no negative margins stored; `margin <= match_score - runner_up_score` consistency not required, but margin equals best minus runner-up within 1e-4.
- Commands: `./gradlew testDebugUnitTest assembleDebug`; `ruff check server/face_attendance`; `python -m pytest server/face_attendance tools/evaluation -q`.
- Expected pre-existing failures: none known.

## Back-of-envelope

| Item | Assumption (estimate) | Number | Consequence |
| --- | --- | --- | --- |
| Genuine attempts | 2 punches x 50,000 x 250 days | 25 million a year | even 0.5 percent false reject is 125,000 refused attempts a year |
| Impostor comparisons | per punch, N-1 | 24 at a 25-person site; 4,999 at 5,000 | false accept chance scales with N |
| Evidence data | 8 bytes more per punch | under 1 MB a day | negligible |
| Evaluation size | 300 people x 10 sessions x 3 devices | 9,000 embeddings, about 12 MB | enough for a first curve, not for 1e-5 FAR (needs simulation) |
| Config | 3 floats per band | tens of bytes in each `sync_state` | negligible |

## Risks

- Mis-set threshold lets wrong people punch or locks everyone out: contained by clamping, by staged rollout (one site, then 10, then all) and by the log of margin and score.
- A calibration based on a small set overstates confidence: the report must show interval widths and the report template forbids quoting FAR below what the data can support.
- Biometric privacy: no raw photos stored, embeddings only; retention decided by the owner.
- Hot files: `OfflineBiometricEngine.kt` (also changed by the kiosk matcher ticket); `AttendanceEventEntity.kt` and the Room schema (needs a migration, never destructive).

## Implementation stories

### S1. Evaluation tool on synthetic data
- Goal: working measurement harness without any personal data.
- Depends on: none
- Files: `tools/evaluation/evaluate.py` (new), `tools/evaluation/simulate.py` (new), `tools/evaluation/test_evaluate.py` (new), `tools/evaluation/README.md` (new)
- Steps: implement score-distribution generation, ROC, per-N FAR projection `1-(1-f)^(N-1)`, threshold pick for target FAR; write the report as Markdown with confidence intervals (bootstrap, 1,000 resamples, fixed seed).
- Verify: `python -m pytest tools/evaluation -q`.
- Done when: acceptance 1 holds.
- If it fails: bootstrap too slow -> reduce to 200 resamples for tests, 1,000 for reports.
- Stop and ask if: none.
- Commit: `feat(evaluation): add threshold calibration harness`

### S2. Record margin and runner-up with each punch
- Goal: audit data from day one.
- Depends on: none (needs no real data, so it is not parked)
- Files: `app/src/main/java/com/bhickta/faceattendance/vision/CosineMatcher.kt`, `app/.../attendance/AttendanceModels.kt`, `app/.../storage/AttendanceEventEntity.kt`, `app/.../storage/AttendanceDatabase.kt`, `app/schemas/com.bhickta.faceattendance.storage.AttendanceDatabase/2.json` (generated), `app/.../sync/AttendanceApiClient.kt`, `server/face_attendance/face_attendance/api/v1.py`, `server/face_attendance/face_attendance/face_attendance/doctype/face_attendance_event/face_attendance_event.json`
- Steps: extend the match result with `runnerUp` and `margin`; add nullable columns with an explicit Room `Migration(1, 2)` (never `fallbackToDestructiveMigration`); add additive payload keys; server stores them when present.
- Verify: Room migration test with the exported schema; `./gradlew testDebugUnitTest assembleDebug`; `python -m compileall -q server/face_attendance/face_attendance`.
- Done when: acceptance 3 holds, and an old-app payload still ingests.
- If it fails: Room schema export missing -> run `./gradlew assembleDebug` once to generate and commit it.
- Stop and ask if: the migration test shows event loss -> block.
- Commit: `feat: store match margin and runner-up score with each punch`

### S3. Server-delivered thresholds
- Goal: tune without releases.
- Depends on: S2; with default bands equal to today's constants it may run now, any other band values wait for the owner decision and S4
- Files: `server/face_attendance/face_attendance/api/v1.py` (`sync_state`, `activate_device`), `server/face_attendance/face_attendance/face_attendance/doctype/face_attendance_settings/face_attendance_settings.json`, `app/.../sync/AttendanceApiClient.kt`, `app/.../device/DeviceConfigurationStore.kt`, `app/.../vision/OfflineBiometricEngine.kt`, `app/src/test/.../vision/RecognitionConfigTest.kt` (new)
- Steps: add bands to settings (child table `Recognition Band`: max_roster, threshold, margin, liveness); return the band for the device's roster size; kiosk stores validated config and passes it to `CosineMatcher.best`; compiled constants become the fallback.
- Verify: unit tests for clamping and band choice; local run on a test site.
- Done when: acceptance 2, 5, 6 hold; with default bands the behaviour equals today's.
- If it fails: config not reaching the engine -> engine constructed once at app start; read config per identify call.
- Stop and ask if: product wants thresholds changed now -> park until S4 data exists.
- Commit: `feat: deliver recognition thresholds from the server`

### S4. Collect and evaluate real data (parked)
- Goal: measured curves.
- Depends on: owner decision in this ticket, S1, S2
- Files: `docs/evaluation/2026-report.md` (new), `docs/MODEL_CARD.md`
- Steps: export embeddings with consent using a debug-only exporter (`app/src/debug/...` new, never shipped); run `tools/evaluation/evaluate.py`; commit only aggregated results, never embeddings.
- Verify: report lists dataset size, devices, intervals.
- Done when: acceptance 7 holds.
- If it fails: too few people -> report limits honestly and keep defaults.
- Stop and ask if: consent or retention is unclear -> park.
- Commit: `docs(evaluation): publish calibration results`

### S5. Apply calibrated bands and low-confidence review (parked)
- Goal: use the measurements.
- Depends on: S3, S4
- Files: `server/face_attendance/face_attendance/api/v1.py` (`_disposition`), `server/face_attendance/face_attendance/face_attendance/doctype/face_attendance_settings/face_attendance_settings.json`, `docs/ADMIN.md`
- Steps: set band values from the report; add `review_margin_below` setting and `low_confidence` disposition (off by default); roll out to 1 site, then 10, watching false-reject help-desk counts.
- Verify: acceptance 4; staged rollout log in `docs/evaluation/`.
- Done when: acceptance 1 to 7 hold.
- If it fails: false rejects rise above 3 percent at a pilot site -> revert the band to defaults via settings (no release needed).
- Stop and ask if: measured FAR cannot reach target at 5,000 people -> use fallback: lower the roster cap in ticket `roster-scoping-and-delta-sync`.
- Commit: `feat(server): apply calibrated recognition bands`
