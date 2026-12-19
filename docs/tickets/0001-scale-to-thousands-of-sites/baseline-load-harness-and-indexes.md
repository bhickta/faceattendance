# Measure real capacity first: load harness, test folder and database indexes

| | |
| --- | --- |
| Type | Operations tool |
| Suggested priority | P0: every other scale ticket needs a number to beat |
| Area | `server/face_attendance/face_attendance/setup/install.py`, new `server/face_attendance/face_attendance/tests/`, new `tools/loadtest/`, `.github/workflows/server.yml` |
| Checked against | `main` @ `fd411c5`, 2026-12-19, code read only |

## Problem

The team cannot say how many sites, devices or employees one server handles. Pages and kiosk syncs
may slow down or fail as the company adds sites, and nobody would know which part to fix first.

## Evidence

- No server tests exist: `find . -name 'test*.py' -not -path './.git/*'` returned nothing.
- No `search_index` anywhere: `grep -rn search_index server --include='*.json'` returned nothing.
- `setup/install.py::_add_indexes` adds only `unique_device_sequence` (Face Attendance Event
  device + device_sequence), `unique_event_destination` (Attendance Delivery event + destination),
  `unique_employee_biometric_model` (Biometric Template employee + model_version).
- Queries that need indexes (path + symbol): `api/insights.py::attendance_events` filters
  `captured_at`, `branch_id`, `disposition`; `tasks.py::reconcile_pending_checkins` filters
  `disposition` + `employee_checkin is not set`; `integrations/webhook.py::process_due_deliveries`
  filters `status` + `next_attempt_at`; `api/v1.py::_register_face` filters Biometric Template `enabled`,
  `model_version`.
- Not verified: which indexes Frappe creates on its own (for example on Link fields or `creation`) and which
  HRMS adds to `tabEmployee Checkin`. Story S2 verifies with `SHOW INDEX`.
- CI runs lint, compile, wheel, JSON and JS checks only (`.github/workflows/server.yml`).

## Decision (made on the owner's delegation)

1. Build a repeatable seed + load tool before changing behaviour, because guessing the bottleneck is how
   effort gets wasted. Reason: ticket findings are estimates until measured.
2. The tool lives in the repo under `tools/loadtest/` and talks only to a site flagged as test
   (`frappe.conf.developer_mode` or a `--i-know-this-is-a-test-site` flag). Reason: it writes thousands of rows.
3. Add indexes through a Frappe patch, idempotent, not by hand. Reason: repeatable on every site.
4. Do not add indexes speculatively: each index must name the query it serves and show an `EXPLAIN` before/after.
   Reason: indexes slow inserts, and `Face Attendance Event` is write-heavy.
5. Out of scope: changing any endpoint behaviour (later tickets), production data.

## Proposed approach

| Piece | What |
| --- | --- |
| Seed | `tools/loadtest/seed.py` creates S sites (Branch), D devices (Attendance Device + user + a P-256 key pair kept in a local JSON file), E employees with random unit-norm 256-float embeddings, T templates scoped per branch |
| Driver | `tools/loadtest/drive.py` (Python, `requests` + `cryptography`, already server dependencies) signs bodies exactly like the kiosk and replays `sync_state`, `sync_roster`, `submit_events` at a target rate with jitter |
| Report | p50/p95/p99 latency per endpoint, errors, DB queries per request (count with Frappe's `frappe.recorder` or MariaDB `Questions` status delta around a single call), rows written |
| Tests | new folder `server/face_attendance/face_attendance/tests/` with `test_smoke.py`; CI runs pure-Python tests with `python -m pytest` |
| Indexes | patch `patches/v0_2/add_scale_indexes.py` (new) registered in `patches.txt` (new) |

Candidate indexes (each confirmed or dropped by `EXPLAIN` in S3):

| Table | Index | Serves |
| --- | --- | --- |
| Face Attendance Event | (disposition, employee_checkin) | reconcile job |
| Face Attendance Event | (branch_id, captured_at) | `attendance_events`, reports |
| Face Attendance Event | (employee, captured_at) | `attendance_summary` event mode, `my_attendance` |
| Attendance Delivery | (status, next_attempt_at) | webhook drain |
| Biometric Template | (enabled, model_version) | roster, duplicate scan |
| Allowed Branch (child) | (branch, parent) | scoped roster |
| Employee Checkin | (employee, time) | reports (only if HRMS lacks it) |

## Acceptance criteria

1. `python tools/loadtest/seed.py --sites 200 --employees 5000 --events 100000` completes and a second run
   with the same arguments adds 0 rows.
2. `python tools/loadtest/drive.py --scenario ingest --devices 200 --duration 60` prints p50/p95/p99 for
   `submit_events` and exits 0; with a wrong signing key it exits non-zero with HTTP 401/403 counts.
3. A committed file `docs/capacity-baseline.md` (new) holds measured numbers for 200 sites / 5,000
   employees and the extrapolation to 2,000 / 50,000, replacing every "estimate" in the sibling tickets.
4. The patch creates only indexes proven useful by a saved `EXPLAIN` in that doc; running `bench migrate`
   twice creates no duplicate index and does not error.
5. Failure path: the tool refuses to run against a site that is not marked test and exits 2 with a message.
6. CI runs the new tests and they pass.

## Test plan

- Unit: seed generates unit-norm embeddings (norm within 0.99 to 1.01, matching `_validated_embedding`);
  signature produced by the driver verifies with `api/v1.py::_verify_signature` logic (pure function test).
- Integration: on a throwaway bench site run seed, drive for 60 s, then `bench --site <site> mariadb`
  `SHOW INDEX FROM \`tabFace Attendance Event\``.
- Data checks: row counts after seed equal arguments; no template without an employee.
- Commands: `ruff check server/face_attendance`; `python -m pytest server/face_attendance -q`.
- Expected pre-existing failures: none known.

## Back-of-envelope

| Item | Assumption (estimate) | Result | Consequence |
| --- | --- | --- | --- |
| Seed size | 50,000 templates x 1,368 B base64 | about 68 MB in `tabBiometric Template` | fits in one dev database |
| Events | 100,000 a day x 8-day offline window | 800k rows reachable by queries | indexes must hold at 1M rows |
| Driver load | 2,000 devices / 900 s | 2.2 syncs/s, plus bursts | driver needs jitter and burst mode (all devices at once) |
| Real measure | this ticket | replaces every estimate | S4 writes the numbers |

## Risks

- Seeding writes through Frappe documents and is slow; use `frappe.db.bulk_insert` for rows (documented in S1).
- Adding indexes while the site is live locks the table on older MariaDB: run in a maintenance window; the
  patch uses `ALGORITHM=INPLACE` where MariaDB allows it.
- Hot file: `setup/install.py`.

## Implementation stories

### S1. Seed tool
- Goal: create reproducible synthetic data.
- Depends on: none
- Files: `tools/loadtest/seed.py` (new), `tools/loadtest/README.md` (new), `tools/loadtest/__init__.py` (new)
- Steps:
  1. Accept `--sites --devices-per-site --employees --events --seed` (fixed random seed default 1).
  2. For each Branch create `Attendance Device` rows with `device_id` `LT-<site>-<n>`; generate a P-256 key pair, store private keys in `tools/loadtest/keys.json` (git-ignored: add to `.gitignore`).
  3. Create Employees with `biometric_person_id` `LT-E-<n>`; insert Biometric Templates with `frappe.db.bulk_insert`, setting `Allowed Branch` child rows to one branch each.
  4. Make every insert use a deterministic name so a second run skips existing rows.
  5. Refuse to run unless the site is marked test (flag or `developer_mode`).
- Verify: `python tools/loadtest/seed.py --sites 10 --employees 200 --events 1000` twice; second run prints `added 0`.
- Done when: counts match arguments and reruns add nothing.
- If it fails: unique `biometric_person_id` clash means a previous partial run; rerun, it resumes.
- Stop and ask if: the target site contains rows not prefixed `LT-` in Employee -> block.
- Commit: `feat(loadtest): add idempotent synthetic data seeder`

### S2. Index audit (read only)
- Goal: know what exists today.
- Depends on: S1
- Files: `docs/capacity-baseline.md` (new)
- Steps: run `SHOW INDEX` on `tabFace Attendance Event`, `tabAttendance Delivery`, `tabBiometric Template`, `tabAllowed Branch`, `tabEmployee Checkin`, `tabEmployee`, `tabAttendance Device`; paste into the doc under "Indexes found".
- Verify: doc lists each table with its index names.
- Done when: the "not verified" index claim above is resolved either way.
- If it fails: no database access -> ask the owner for a read-only account.
- Stop and ask if: production access is the only option -> park.
- Commit: `docs(capacity): record existing database indexes`

### S3. Driver and EXPLAIN
- Goal: measure endpoints and query plans.
- Depends on: S1, S2
- Files: `tools/loadtest/drive.py` (new), `docs/capacity-baseline.md`
- Steps: implement scenarios `ingest`, `roster`, `state`, `mixed`; jittered and burst start modes; print percentiles; for each candidate index query run `EXPLAIN` and paste before/after.
- Verify: `python tools/loadtest/drive.py --scenario mixed --devices 200 --duration 60` exits 0 and prints a table.
- Done when: baseline numbers for 200 sites are in the doc.
- If it fails: 401 from every call means the driver signs a different body than it sends; sign the exact bytes sent.
- Stop and ask if: error rate over 5 percent at 10 requests a second -> use fallback: record it as the baseline and continue.
- Commit: `feat(loadtest): add signed device traffic driver`

### S4. Index patch and CI tests
- Goal: add only proven indexes and make tests run in CI.
- Depends on: S3
- Files: `server/face_attendance/face_attendance/patches/v0_2/add_scale_indexes.py` (new), `server/face_attendance/face_attendance/patches/__init__.py` (new), `server/face_attendance/face_attendance/patches.txt` (new), `server/face_attendance/face_attendance/tests/__init__.py` (new), `server/face_attendance/face_attendance/tests/test_smoke.py` (new), `.github/workflows/server.yml`
- Steps: for each index kept after S3 call `frappe.db.add_index(doctype, fields, index_name)` guarded by an existence check; add a CI step `python -m pip install pytest && python -m pytest server/face_attendance -q`; write the extrapolation to 2,000 sites in the doc and update the sibling tickets' estimate rows by listing them in the doc.
- Verify: run `bench migrate` twice; `SHOW INDEX` shows each index once; CI green.
- Done when: acceptance criteria 1 to 6 hold.
- If it fails: duplicate index error means the guard checks the wrong name; check `information_schema.statistics`.
- Stop and ask if: an index makes `submit_events` p95 more than 10 percent slower -> use fallback: drop that index.
- Commit: `perf(server): add measured indexes and CI tests`
