# Face enrollment checks for duplicates quickly and without races

| | |
| --- | --- |
| Type | Improvement |
| Suggested priority | P1: enrollment gets slower with every employee, and concurrent sign-ups can both succeed |
| Area | `server/face_attendance/face_attendance/api/v1.py` (`_register_face`, `submit_self_registration`, `approve_registration`), `.../vision.py` (`decode_embedding`, `cosine_similarity`), `.../doctype/biometric_template/` |
| Checked against | `main` @ `fd411c5`, 2026-12-19, code read only |

## Problem

Enrolling one person, or a person signing up at a kiosk, makes the server compare their face with every
enrolled employee one by one in slow code. With tens of thousands of employees each enrollment takes
seconds and uses lots of memory, and two people enrolling at the same moment can both be accepted even if they
are the same person. The same strict threshold used here can also wrongly block a genuine new person once the
roster is large.

## Evidence

- `api/v1.py::_register_face`: `frappe.get_all("Biometric Template", ..., fields=["employee", "embedding"], limit_page_length=100000)`
  then per candidate `vision.decode_embedding` and `vision.cosine_similarity` against `DUPLICATE_SIMILARITY_THRESHOLD = 0.72`.
- `submit_self_registration` repeats this twice: once over enabled templates (using `_validated_embedding`
  per candidate, base64 decode + `struct.unpack` + Python norm), once over Pending `Face Attendance Registration` rows, with
  `limit_page_length=100000` each. The multiply-add is a Python `sum(left*right for ...)` over 256 floats.
- Two separate `frappe.get_all` calls load every embedding as text (about 1.4 KB each, so 68 MB at 50,000) into worker memory per request.
- No lock or unique guard between "no duplicate found" and the insert; `Biometric Template` unique constraint is only (employee, model_version).
- `vision.py` already imports `numpy as np` (line 17), so vectorised math needs no new dependency (`pyproject.toml` lists `opencv-python-headless`, which requires numpy).
- Threshold 0.72 is shared with the kiosk match (`OfflineBiometricEngine.MATCH_THRESHOLD`) and was not calibrated (roadmap unchecked).
- Not verified: per-request time (estimate 2 to 5 s at 50,000), whether production runs more than one gunicorn worker (matters for the in-process cache), numpy version.

## Decision (made on the owner's delegation)

1. Keep a per-site-process in-memory `float32` matrix of enabled templates (rows x 256) plus an id list, rebuilt
   when the roster version counter (see ticket `roster-scoping-and-delta-sync`, global row) changes; if that ticket
   is absent, key on `select max(modified), count(*) from tabBiometric Template where enabled = 1`. Reason: one matrix-vector product
   answers a probe in about 10 ms at 50,000 rows.
2. Cache shared across workers through Redis is rejected (68 MB values); each worker rebuilds on first use after a version change, guarded by a Redis lock so only one worker builds at a time and others wait up to 10 s then fall back to the database scan. Reason: bounded memory, safe fallback.
3. Compare in one pass with `matrix @ probe` and take the top 3 (`np.argpartition`), not a loop. Reason: O(N x 256) in C.
4. Pending registrations are checked the same way against a second small matrix built per request (pending count is small, bounded by 2,000, if more, review queue is the problem and `already_pending` is returned).
5. Race: serialise enrollment with a short named lock (`frappe.cache().lock("face_attendance_enroll", timeout=30)`)
   around "check duplicate then insert". Reason: simplest correct fix at this write rate (a few per minute).
6. Threshold: move the duplicate threshold to `Face Attendance Settings.duplicate_similarity_threshold`
   (default 0.72, so no behaviour change) and return the top match score in the error so HR can decide; a
   near-miss band (default 0.60 to 0.72) is recorded as a "possible duplicate" flag for HR review instead of
   blocking. The actual calibrated value comes from ticket `recognition-accuracy-calibration`. Reason: at N = 50,000 a one-to-one false accept rate of 1e-5 gives about 0.5 expected false blocks per enrollment, so a hard block at an uncalibrated threshold will refuse real people.
7. Out of scope: replacing the embedding model, approximate nearest neighbour services, changing the roster.

## Proposed approach

| Piece | Design |
| --- | --- |
| `embedding_index.py` (new) | pure class `EmbeddingIndex(ids, matrix)` with `top_k(probe, k)`; `build(rows)` skipping invalid rows and returning counts; no `frappe` import |
| Loader | `get_index()` in `api/v1.py` or a small `frappe`-aware module: reads version, builds when stale, lock-protected |
| Enroll flow | lock -> `index.top_k(probe, 3)` -> compare with settings threshold -> insert template -> bump version -> unlock |
| Self registration | same, plus pending matrix |
| Errors | include `closest_employee`, `score` (rounded 3 decimals) for HR only, never in kiosk responses (kiosk gets generic `already_enrolled` as today) |

Complexity: build O(N x 256) once per roster change (about 1 s at 50,000), query O(N x 256) in C (about 13 million multiply-adds), memory 1 KB x N.

## Acceptance criteria

1. For 1,000 random probes against a 10,000-row index, `top_k` returns the same ids and scores (within 1e-5) as the current Python loop.
2. Enrolling against a 50,000-template site takes under 500 ms excluding photo decoding (target; measured in S4).
3. Two simultaneous enrollments of the same face (two threads in a test) result in exactly one template and one clear "already enrolled" error.
4. After a template is added, changed, disabled or deleted, the next enrollment sees the change (cache invalidates on version change).
5. Invalid stored embeddings are skipped and counted in a log line, never crash enrollment (today: `continue` on decode errors, same behaviour).
6. Failure path: if the lock cannot be obtained in 30 s, enrollment fails with a retry message and writes nothing.
7. With the default settings the accept/reject decisions equal today's for the same inputs.
8. Memory: index for 50,000 rows uses under 60 MB per worker (50 MB matrix + ids).

## Test plan

- Unit (pure): `EmbeddingIndex` parity, tie handling, empty index, wrong dimension, NaN rows skipped; threshold band logic.
- Integration: harness seeds 50,000 templates; time one enrollment; two parallel enrollments of the same probe.
- Data checks: no two enabled templates with similarity at or above threshold created in the race test.
- Commands: `ruff check server/face_attendance`; `python -m pytest server/face_attendance -q`.
- Expected pre-existing failures: none known.

## Back-of-envelope

| Item | Assumption (estimate) | Number | Consequence |
| --- | --- | --- | --- |
| Rows read today | 50,000 x 1.4 KB | 68 MB per enrollment (per kiosk sign-up twice) | memory and DB read spike |
| Python loop today | 50,000 x about 60 microseconds | about 3 s | holds a web worker 3 s per call |
| Matrix after | 50,000 x 256 x 4 B | 51 MB; product about 13M multiply-adds | about 10 to 20 ms |
| Enrollment rate | 5,000 new people a year at launch, bursts of 500 in a week | about 100 a day peak | lock contention negligible |
| False blocks | one-to-one false accept 1e-5 at threshold, N = 50,000 | about 0.5 per enrollment | threshold must be calibrated or the band approach used |

All estimates; the false-accept figure is illustrative, calibration measures the real curve.

## Risks

- Stale cache after a bulk import: version bump handles it; add a manual "rebuild index" button for System Manager (only if S3 shows drift).
- Memory use per worker multiplies by worker count (4 workers x 51 MB). Contained by building lazily only in workers that serve enrollment (enrollment endpoints are rare); document it.
- Hot file: `api/v1.py` (shared with ingest and roster tickets).

## Implementation stories

### S1. Pure embedding index
- Goal: tested vector search with no framework.
- Depends on: none
- Files: `server/face_attendance/face_attendance/embedding_index.py` (new), `server/face_attendance/face_attendance/tests/test_embedding_index.py` (new)
- Steps: implement `decode_row(b64) -> np.ndarray | None` (length 256, finite, norm within 0.99 to 1.01, else None), `EmbeddingIndex.build`, `top_k`; write a `legacy_loop` helper in the test only for parity.
- Verify: `python -m pytest server/face_attendance -q`.
- Done when: acceptance 1 and 5 hold.
- If it fails: scores differ -> the old code did not renormalise; do not renormalise either, keep raw dot of validated vectors.
- Stop and ask if: numpy import fails in CI -> use fallback: add `numpy` to `pyproject.toml` dependencies explicitly.
- Commit: `feat(server): add vectorised embedding index`

### S2. Settings fields for threshold and band
- Goal: configurable, behaviour unchanged.
- Depends on: none
- Files: `server/face_attendance/face_attendance/face_attendance/doctype/face_attendance_settings/face_attendance_settings.json`, `.../face_attendance_settings/face_attendance_settings.py`
- Steps: add `duplicate_similarity_threshold` Float default 0.72, `duplicate_review_floor` Float default 0.60 with description; add validation (0 < floor < threshold <= 1) in the Python controller via a pure function.
- Verify: JSON validation step in CI; unit test for the validation function.
- Done when: defaults equal old constants.
- If it fails: Single doctype default not applied on existing sites -> read with `or 0.72` fallback in code.
- Stop and ask if: none.
- Commit: `feat(server): make duplicate threshold configurable`

### S3. Use the index in both registration paths with a lock
- Goal: fast and race-free.
- Depends on: S1, S2
- Files: `server/face_attendance/face_attendance/api/v1.py`, `server/face_attendance/face_attendance/embedding_cache.py` (new)
- Locate: `grep -n "limit_page_length=100000" server/face_attendance/face_attendance/api/v1.py`
- Steps: add `embedding_cache.get_index(model_version)` (version check, lock-protected build, fallback to a direct build); replace both 100,000-row loops; wrap check-and-insert in the named lock; return `possible_duplicate` metadata when the score is within the review band; keep kiosk response codes unchanged.
- Verify: parity of decisions on seeded data; two-thread test; `ruff check`.
- Done when: acceptance 2 to 4, 6 to 8 hold.
- If it fails: `frappe.cache().lock` signature differs in the installed Frappe -> read the installed `frappe/utils/redis_wrapper.py` and use the available lock helper.
- Stop and ask if: Frappe version has no lock helper -> use fallback: `select ... for update` on `tabFace Attendance Settings` row.
- Commit: `perf(server): vectorised, locked duplicate detection`

### S4. Measure and document
- Goal: confirm the timings.
- Depends on: S3
- Files: `docs/ADMIN.md`, `docs/capacity-baseline.md`
- Steps: time enrollment at 5,000 and 50,000 seeded templates, record build time and memory per worker, document the review band for HR.
- Verify: numbers pasted.
- Done when: estimate rows replaced.
- If it fails: no harness -> label "not measured".
- Stop and ask if: enrollment over 2 s at 50,000 -> block.
- Commit: `docs: document duplicate check behaviour and timings`
