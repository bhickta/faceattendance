# Faster, lighter face matching on the kiosk

| | |
| --- | --- |
| Type | Improvement |
| Suggested priority | P0: matching cost grows with roster size and runs on every camera frame |
| Area | `app/src/main/java/com/bhickta/faceattendance/vision/CosineMatcher.kt`, `.../vision/BiometricRosterStore.kt`, `.../vision/OfflineBiometricEngine.kt`, `app/src/test/.../vision/CosineMatcherTest.kt` |
| Checked against | `main` @ `fd411c5`, 2026-12-19, code read only (not run on a device) |

## Problem

When someone stands at the kiosk, recognition can feel slow or stutter, and a kiosk with a larger roster
is slower than one with a smaller roster. On low-end phones a big roster can run the app out of memory.
Staff then wait at the gate or the app restarts mid-punch.

## Evidence

- `vision/CosineMatcher.kt::best`: `templates.map { TemplateMatch(it, cosine(...)) }.sortedByDescending(...)`
  allocates N objects and sorts N items (O(N log N)) for every identification, to read only the top two.
- `CosineMatcher.cosine` recomputes `leftSquared` and `rightSquared` for every pair, though
  `BiometricRosterStore.validate` already requires roster norms above 0.99 and the engine normalises probes
  (`CosineMatcher.normalize`). Dot product alone is enough once vectors are unit length.
- `BiometricRosterStore.decode` builds one `JSONObject` from the whole decrypted roster, then a
  `List<FaceTemplate>` with one `FloatArray` per template (object per template).
- `OfflineBiometricEngine.identify` runs the full pipeline (detection, liveness, embedding) then the match;
  the match time is not logged anywhere (no timing evidence in the repo).
- Thresholds: `MATCH_THRESHOLD = 0.72f`, `MINIMUM_MATCH_MARGIN = 0.08f`, `LIVENESS_THRESHOLD = 0.85f` in
  `OfflineBiometricEngine` companion.
- Not verified: actual time per frame on target hardware, heap limit (`largeHeap` unset, check
  `app/src/main/AndroidManifest.xml`), whether the sort dominates the cost vs. embedding inference.

## Decision (made on the owner's delegation)

1. Store embeddings in one contiguous `FloatArray` (rows x 256), pre-normalised once at load; keep a parallel
   array of metadata. Reason: no per-template objects, cache-friendly, trivial to scan.
2. Matching is a single pass tracking best and second-best score and their indexes; return the same result
   type. Reason: O(N) with zero allocation, identical outputs to today for unit-norm inputs.
3. Preserve exact behaviour of thresholds and margin in this ticket. Reason: accuracy changes belong to the
   calibration ticket; this one must be provably result-identical.
4. Keep the matcher pure Kotlin (no Android classes) so it is unit-testable on the JVM. Reason: CI runs `testDebugUnitTest` only.
5. Add timing capture (a nanosecond counter around the match and around the whole identify) shown in the admin
   diagnostics screen and sent as `match_ms_p95` in the next sync payload. Reason: measure real kiosks, not guess.
6. No approximate nearest neighbour index. Reason: with roster capped at a few thousand per site, an exact
   scan is cheap and has no recall loss; revisit only if the measured scan exceeds 20 ms at 5,000 rows.
7. Out of scope: SIMD/native code, model changes, quantisation, threshold changes.

## Proposed approach

| Piece | Before | After |
| --- | --- | --- |
| Data | `List<FaceTemplate>`, N `FloatArray` | `TemplateMatrix(ids, names, versions, values: FloatArray(N*256))` |
| Scan | map + sort | loop `i in 0 until N`, dot with probe, track top-2 |
| Norm | per pair | normalise on load (and reject vectors with norm outside 0.99 to 1.01) |
| Allocation per frame | about N objects | 1 result object |
| Roster decode | whole JSON | read matrix from binary format when ticket `roster-scoping-and-delta-sync` S5 exists; until then decode JSON straight into the matrix without keeping a second list |

Complexity: time O(N x 256) multiply-adds per probe (12.8M for N = 50,000, 0.4M for N = 1,500), no extra
space beyond the matrix (4 KB x N / 4 = 1 KB per template).

## Acceptance criteria

1. For 1,000 random rosters and probes the new matcher returns the same person (or none) and a score within 1e-5 of the old `CosineMatcher.best`, including the margin rule and the empty and single-template cases.
2. Ties: when two templates have exactly equal best scores the result is "no match" (margin 0 is below 0.08), same as before.
3. A roster with a NaN, wrong length or non-unit vector is refused at load (existing `validate` behaviour kept) and the previous matrix stays in use.
4. Measured on the reference JVM test: 5,000 templates scan in under 20 ms median (target, a JVM proxy; real device number is recorded by S4).
5. Zero per-scan allocations proven by a JVM allocation counter test (`ThreadMXBean.getThreadAllocatedBytes`) below 1 KB per match.
6. Heap use for a 5,000-template roster is under 8 MB.
7. Failure path: a probe of the wrong length throws a clear `IllegalArgumentException` and the engine returns `Unavailable`, not a crash.
8. Re-running a sync that saves the same roster does not rebuild the matrix (version unchanged means no work).

## Test plan

- Unit: parity test against a copy of the old implementation kept in the test source set (`LegacyCosineMatcher` in the test folder only), property-style loops with fixed seeds; load validation; allocation test; ties; empty roster.
- Integration: instrumented timing on one real mid-range phone with seeded rosters of 100, 1,000, 5,000 (manual, recorded in `docs/capacity-baseline.md`).
- Commands: `./gradlew testDebugUnitTest assembleDebug`.
- Expected pre-existing failures: none known.

## Back-of-envelope

| Item | Assumption (estimate) | Number | Consequence |
| --- | --- | --- | --- |
| Work per probe | N x 256 multiply-adds | N = 1,500 gives 0.38M; N = 50,000 gives 12.8M | cheap at site scale, heavy at company scale |
| Old extra cost | norms (2 more multiplies per element) + N objects + sort | about 3x arithmetic plus N allocations | garbage collection pauses on weak phones |
| Memory | 1 KB per template | 1.5 MB at 1,500; 51 MB at 50,000 | 50,000 would risk the heap; supports the roster cap in the other ticket |
| Frame rate | analysis runs one frame at a time (`STRATEGY_KEEP_ONLY_LATEST`) | match is run only after a passing capture | scan is not the dominant stage at site scale; model inference is, so the gain is memory and tail latency |
| Target | median match under 5 ms at 1,500 on the reference phone | to be measured | S4 records it |

## Risks

- Behaviour drift in matching: contained by acceptance 1 parity test against the legacy function.
- Hot file: `OfflineBiometricEngine.kt` (382 lines, also touched by the calibration ticket). Change only `identify` and the roster plumbing, keep the diff small.
- Threading: `BiometricRosterStore.get` is `@Synchronized` and returns a cached object; the new matrix must be immutable after build so the camera thread reads it safely while a sync thread swaps the reference.

## Implementation stories

### S1. Pure matrix matcher with parity tests
- Goal: new matcher beside the old one, proven identical.
- Depends on: none
- Files: `app/src/main/java/com/bhickta/faceattendance/vision/TemplateMatrix.kt` (new), `app/src/main/java/com/bhickta/faceattendance/vision/CosineMatcher.kt`, `app/src/test/java/com/bhickta/faceattendance/vision/TemplateMatrixTest.kt` (new), `app/src/test/java/com/bhickta/faceattendance/vision/LegacyCosineMatcher.kt` (new, test only), `app/src/test/java/com/bhickta/faceattendance/vision/CosineMatcherTest.kt`
- Locate: `grep -n "fun best" app/src/main/java/com/bhickta/faceattendance/vision/CosineMatcher.kt`
- Steps:
  1. Create `TemplateMatrix` with a `build(templates: List<FaceTemplate>)` factory that validates length 256, finite, norm within 0.99 to 1.01, then normalises exactly.
  2. Add `CosineMatcher.best(probe, matrix, threshold, minimumMargin)` doing the single pass; keep the old list overload delegating to it (build matrix on the fly) so callers compile.
  3. Copy the current implementation to `LegacyCosineMatcher` in the test folder.
  4. Write parity, tie, empty, single, wrong-length tests.
- Verify: `./gradlew testDebugUnitTest --tests '*TemplateMatrixTest' --tests '*CosineMatcherTest'` passes.
- Done when: acceptance 1, 2, 3, 7 hold.
- If it fails: scores differ above 1e-5 -> old code used double accumulation; use double accumulation for the dot product too.
- Stop and ask if: parity fails on more than 0.1 percent of cases after switching to double accumulation -> block.
- Commit: `perf(app): add allocation-free top-two template matcher`

### S2. Roster store builds the matrix once
- Goal: the engine reads a prebuilt matrix; no second copy.
- Depends on: S1
- Files: `app/.../vision/BiometricRosterStore.kt`, `app/.../vision/OfflineBiometricEngine.kt`, `app/.../vision/BiometricEngine.kt` (only if `rosterSize` plumbing needs it)
- Steps: add `matrix` to `BiometricRoster` (built in `decode` and `save`); `identify` passes the matrix; `rosterSize` reads matrix count; drop the `List<FaceTemplate>` from memory after the matrix is built where callers do not need it (check with `grep -rn "\.templates" app/src/main`).
- Verify: `./gradlew testDebugUnitTest assembleDebug`.
- Done when: acceptance 6 and 8 hold (add a store-level test using a fake crypto seam).
- If it fails: callers still need the list (for example admin screens) -> keep ids and names only, not embeddings.
- Stop and ask if: `.templates` is used by more than 3 call sites needing embeddings -> use fallback: keep the list, build the matrix lazily.
- Commit: `perf(app): hold the roster as one contiguous matrix`

### S3. Timing evidence
- Goal: see real match and identify times per device.
- Depends on: S2
- Files: `app/.../vision/OfflineBiometricEngine.kt`, `app/.../attendance/AttendanceModels.kt` (only if a stats holder is needed), `app/.../sync/AttendanceApiClient.kt`
- Steps: record `System.nanoTime()` deltas in a small ring buffer of 200 samples; expose `match_ms_p50/p95` and `identify_ms_p95`; add them to the existing `app_version` payload fields in `syncState` (additive keys, server ignores unknown keys today: `_parse_payload` only checks `schema_version`).
- Verify: unit test of the percentile helper (pure); `./gradlew testDebugUnitTest assembleDebug`.
- Done when: payload contains the new keys; server accepts it (existing endpoints do not reject extra keys, confirm by reading `_parse_payload`).
- If it fails: server rejects unknown keys -> it does not; check for a proxy schema validator.
- Stop and ask if: adding fields changes the signed body format in a way the server rejects -> block.
- Commit: `feat(app): record match and identify timing percentiles`

### S4. Measure on a real device and record
- Goal: replace estimates with numbers.
- Depends on: S3
- Files: `docs/capacity-baseline.md` (new, or edit if the baseline ticket created it)
- Steps: seed rosters of 100, 1,000, 5,000 on one reference phone using a debug-only seeding entry (`app/src/debug/...` new, never in release) and record median and p95 match and identify times and peak heap.
- Verify: numbers pasted with device model and Android version.
- Done when: this ticket's estimate rows are replaced; if match p95 at 5,000 is over 20 ms, a follow-up ticket is noted.
- If it fails: no physical device -> record "not measured" and leave estimates labelled.
- Stop and ask if: peak heap at 5,000 is over 64 MB -> block and lower the cap in the roster ticket.
- Commit: `docs(capacity): record kiosk match timings`
