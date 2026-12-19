# Capacity baseline

Status: **not measured yet**.

The repository has no disposable Frappe/MariaDB test site in the automation environment where
these tickets were built. `tools/loadtest/seed.py` and `tools/loadtest/drive.py` are provided so the
owner can run the baseline on a disposable site.

## Indexes found

Pending ticket `baseline-load-harness-and-indexes` S2 (needs database access). No indexes were added
speculatively; `patches/v0_2/add_scale_indexes.py` keeps `MEASURED_INDEXES = []` until EXPLAIN
output is recorded here.

## Extrapolation to 2,000 sites / 50,000 employees

Not measured. Existing ticket numbers remain estimates and are labelled as such.

## Kiosk match timings

Not measured (requires a physical reference Android phone).

## Background jobs

Not measured (no disposable Frappe site or worker). The implementation targets: webhook drain
chunks of 200 every minute for up to 50 s, purge chunks of 5,000 in set-based SQL, reconcile 1,000
per minute. Existing estimates remain labelled as estimates.

## Report query plans

Not measured (requires a seeded site; `EXPLAIN` before/after for `attendance_events`,
`attendance_summary`, `Missing Checkout`, `Daily Attendance Summary`, and `health` are still
pending). The parity fixture for `Missing Checkout` is
`server/face_attendance/face_attendance/tests/fixtures/missing_checkout.json` (2 planted missing
checkouts across 3 employee-days).

## Multi-face frame timings

Not measured (requires a physical reference Android phone).
