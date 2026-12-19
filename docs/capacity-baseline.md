# Capacity baseline

Status: **not measured yet**.

The repository has no disposable Frappe/MariaDB test site in the automation environment where
these tickets were built. `tools/loadtest/seed.py` and `tools/loadtest/drive.py` are provided so the
owner can run the baseline on a disposable site.

## Indexes found

Index definitions verified from the repository (no database access to a disposable Frappe/HRMS site;
the only available database is a shared non-disposable project instance and was not touched):

- No DocType JSON declares `search_index` (`grep -rn search_index server/face_attendance` returns
  nothing).
- `setup/install.py::_add_indexes` adds only three unique constraints:
  `unique_device_sequence` (`Face Attendance Event`: device, device_sequence),
  `unique_event_destination` (`Attendance Delivery`: event, destination),
  `unique_employee_biometric_model` (`Biometric Template`: employee, model_version).
- Frappe-generated indexes on Link fields / `creation` and HRMS `tabEmployee Checkin` indexes are
  not verified in this environment. To resolve them on a disposable test site, run and paste here:

```sql
SHOW INDEX FROM `tabFace Attendance Event`;
SHOW INDEX FROM `tabAttendance Delivery`;
SHOW INDEX FROM `tabBiometric Template`;
SHOW INDEX FROM `tabAllowed Branch`;
SHOW INDEX FROM `tabEmployee Checkin`;
SHOW INDEX FROM `tabEmployee`;
SHOW INDEX FROM `tabAttendance Device`;
```

No indexes were added speculatively; `patches/v0_2/add_scale_indexes.py` keeps
`MEASURED_INDEXES = []` until EXPLAIN output is recorded here.

## Extrapolation to 2,000 sites / 50,000 employees

Not measured on a live site (no disposable Frappe site). `tools/loadtest/drive.py` implements signed
`state`, `roster`, `ingest` and `mixed` scenarios with jitter/burst and p50/p95/p99 output; a wrong
signing key exits non-zero with 401/403 counts. Existing ticket numbers remain estimates and are
labelled as such.

## Roster sync

Not measured with the load driver (no disposable Frappe site). Design targets: unchanged sync one
indexed read under 5 ms; delta a few KB a day; scoped 25-employee site 38 KB vs 75 MB company roster.
All remain estimates until `drive.py --scenario roster` is run on a seeded site.

## Kiosk match timings

Reference JVM measurement (OpenJDK 17, Linux x86_64, 50 scans after 20 warm-up scans, 256-float
unit vectors, top-two scan only): 100 templates p50 0.040 ms / p95 0.042 ms; 1,000 templates p50
0.188 ms / p95 0.205 ms; 5,000 templates p50 0.496 ms / p95 0.620 ms. Estimated 5,000-row matrix
memory 5.58 MB (under the 8 MB target). Physical reference Android phone measurement was not
possible (no device attached); the JVM proxy is under the 20 ms target at 5,000 rows. 5,000 rows p95
targeted under 20 ms on phone still needs device confirmation; heap ~1.1 KB/template.

## Event ingest

Not measured on a seeded site (no Frappe test site). Implementation target: at most 15 database
queries per 100-event batch and p95 under 1.5 s at 200 simultaneous devices; existing estimates
remain labelled as estimates.

## Background jobs

Not measured (no disposable Frappe site or worker). The implementation targets: webhook drain
chunks of 200 every minute for up to 50 s, purge chunks of 5,000 in set-based SQL, reconcile 1,000
per minute. Existing estimates remain labelled as estimates.

## Report performance

Not measured on a 1,000,000-row seeded site (no Frappe test site). API paging contract is documented
in `docs/API.md`; follow-up if a 31-day summary exceeds 5 s: a nightly `Attendance Daily Summary`
table under "Next".

## Enrollment duplicate checks

Not measured at 5,000/50,000 templates (no harness/site). Matrix build and query targets: about 10 to
20 ms probe product at 50,000 rows, under 60 MB per worker; estimates remain labelled estimates.

## Report query plans

Not measured (requires a seeded site; `EXPLAIN` before/after for `attendance_events`,
`attendance_summary`, `Missing Checkout`, `Daily Attendance Summary`, and `health` are still
pending). The parity fixture for `Missing Checkout` is
`server/face_attendance/face_attendance/tests/fixtures/missing_checkout.json` (2 planted missing
checkouts across 3 employee-days).

## Multi-face frame timings

Fallback applied: no physical reference Android phone or emulator with a real camera is attached, so
per-stage ms, 1/2/4-face frame timings, delivered 1280x720 resolution, fps and 10-minute thermal
numbers are **not measured** and remain labelled estimates. JVM unit tests cover frame budget
scheduling (at most 4 faces processed, no track starved more than 3 frames), thermal governor
(2 fps reduction within 2 s at moderate or worse with a fake provider) and track-id stabilisation.
Device qualification (per-face under 120 ms, 4-face under 400 ms, native memory growth under 5 MB
over 10,000 frames) remains required before enabling flash mode on any site.

## Next

- Run the seeded-site baseline and replace all "not measured" sections (indexes, load driver,
  reports, ingest, jobs, enrollment) before production capacity claims.
- If a 31-day all-company attendance summary exceeds 5 s after the implemented changes, open the
  follow-up for a nightly `Attendance Daily Summary` table.
- Run kiosk timing measurements on a physical reference phone for matcher and multi-face frame
  budgets.
