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

## Report query plans

Not measured (requires a seeded site).

## Multi-face frame timings

Not measured (requires a physical reference Android phone).
