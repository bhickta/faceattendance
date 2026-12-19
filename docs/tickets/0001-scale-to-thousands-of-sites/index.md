# 0001 Scale to thousands of sites and employees: speed, accuracy, capacity

Request: an in-depth refactor so the kiosk app and the Frappe server stay fast and accurate with
thousands of sites (one `Branch` plus kiosk devices each) and tens of thousands of employees.

Checked against: branch `main`, commit `fd411c5`, 2026-12-19. Code read only; nothing was run and no
database was queried. Every number below marked "estimate" must be replaced by a measurement in
ticket `baseline-load-harness-and-indexes`.

## Reading of the request (decided, not asked)

"Site" means a physical location that has a `Branch` and at least one kiosk (`Attendance Device`).
Target for design: 2,000 sites, 2,000 devices, 50,000 employees, 100,000 punches a day (all estimates).
If the real target is 10x larger, every ticket still holds; only the thresholds in Back-of-envelope move.

## Biggest findings (all from code, none yet measured)

1. `sync_roster` in `server/face_attendance/face_attendance/api/v1.py` reads every template row
   including the 1.4 KB `embedding` text on every call, before it knows whether anything changed.
   A template with no `Allowed Branch` rows goes to every device, so the default is "everyone everywhere".
2. The kiosk (`CosineMatcher.best`) allocates one object per template per camera frame, sorts the whole
   list, and recomputes both norms per pair. The roster is one JSON blob decoded fully into memory.
3. Accuracy falls as the roster grows: false accepts scale about N x (one-to-one false accept rate).
   The match threshold 0.72 and margin 0.08 in `OfflineBiometricEngine` are not calibrated
   (roadmap item "Calibrate accept/reject thresholds" is unchecked), and the server duplicate check
   reuses 0.72 against every employee.
4. Server duplicate checks (`_register_face`, `submit_self_registration`) decode up to 100,000
   templates in a Python loop per request and have no lock, so two concurrent registrations can both pass.
5. `submit_events` runs dozens of queries per event and creates the `Employee Checkin` inside the request.
6. Background jobs cannot keep up: webhook drain is 100 deliveries per 5 minutes (28,800 a day, per
   destination set), `purge_expired_events` deletes 2,000 a day against about 100,000 created a day,
   `reconcile_pending_checkins` fixes 500 an hour.
7. Reports use `date(column)` comparisons and offset pagination that cannot use indexes at volume.
8. No secondary indexes are declared in any DocType JSON (`grep -rn search_index` returns nothing);
   `setup/install.py::_add_indexes` adds only three unique constraints. Whether Frappe or HRMS add others
   is not verified.

## Tickets and order

| Order | Ticket file | Type | Priority | Depends on |
| --- | --- | --- | --- | --- |
| 1 | `baseline-load-harness-and-indexes.md` | Operations tool | P0 | none |
| 2 | `roster-scoping-and-delta-sync.md` | Improvement | P0 | 1 |
| 3 | `kiosk-matcher-speed-and-memory.md` | Improvement | P0 | none (better with 2) |
| 4 | `event-ingest-throughput.md` | Improvement | P0 | 1 |
| 5 | `background-jobs-capacity.md` | Bug fix | P1 | 4 |
| 6 | `enrollment-duplicate-check-at-scale.md` | Improvement | P1 | 1 |
| 7 | `recognition-accuracy-calibration.md` | Improvement | P1 | 3, 6 |
| 8 | `reporting-queries-at-scale.md` | Improvement | P2 | 1 |

Tickets 3 and 1 can start together. Ticket 7 depends on an evaluation image set.

## Needs owner decision before dispatch

- Ticket 7, story S1: a labelled evaluation set of real employee faces is needed to calibrate
  thresholds. Who may collect it, how it is stored and deleted is a privacy and data-ownership choice.
  Stories S2 to S5 of that ticket are parked until it is answered; S1 builds the harness on synthetic
  score distributions so nothing else is blocked.
- Ticket 2, Decision 3 changes who sees which employee's template: new templates default to the
  enrolling branch only instead of everyone. Decided in the ticket (safer for privacy), but the owner
  should confirm before the migration story runs on production data.

## Shared rules for all eight tickets

- Pure-Python and pure-Kotlin logic must not import `frappe` or Android classes, so it is unit-testable.
- No ticket may change the signed request format without keeping `schema_version: 1` accepted.
- Server test commands: `ruff check server/face_attendance` and
  `python -m compileall -q server/face_attendance/face_attendance` (both run in CI,
  `.github/workflows/server.yml`). Android: `./gradlew testDebugUnitTest assembleDebug`
  (`.github/workflows/android.yml`).
- The repo has no server unit tests today (`find . -name 'test*.py'` returns nothing); ticket
  `baseline-load-harness-and-indexes` adds the test folder and a CI step.
