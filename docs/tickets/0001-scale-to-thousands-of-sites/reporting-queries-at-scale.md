# Attendance reports and the integration API stay fast with millions of punches

| | |
| --- | --- |
| Type | Improvement |
| Suggested priority | P2: pages become slow after months of data; no punches are lost |
| Area | `server/face_attendance/face_attendance/api/insights.py`, `.../face_attendance/report/daily_attendance_summary/daily_attendance_summary.py`, `.../report/missing_checkout/missing_checkout.py`, `.../report/device_health/device_health.py`, `docs/API.md` |
| Checked against | `main` @ `fd411c5`, 2026-12-19, code read only |

## Problem

HR dashboards and customer systems that read attendance take longer and longer as punches pile up. At a
million punches a month a monthly summary, a missing-check-out list or a page deep into the event export can
time out, and the "who is not enrolled" list loads every employee.

## Evidence

- `insights.py::attendance_events` paginates with `limit_start=offset` (offset pagination: cost grows with page number) ordered by `captured_at` only (ties may repeat or skip across pages).
- `insights.py::_attendance_summary` groups by `date(ec.time)` (function on the column, cannot use an index range for grouping), runs a second full grouped count for `total`, and per row calls `frappe.db.get_value("Employee", ...)` when `employee_name` is empty (N+1, though the inner join normally fills it).
- `report/missing_checkout/missing_checkout.py` correlates a `not exists` subquery with `date(out_row.time) = date(ec.time)`, which is non-sargable and runs per row.
- `insights.py::roster_status` loads all active employees and all template employee ids with `limit_page_length=0` and builds Python lists (O(E) memory).
- `insights.py::health` runs seven counts, including `Face Attendance Event` count by `creation` and `disposition + employee_checkin not set` (index status unknown until the baseline ticket).
- `insights.py::device_status` returns every device without pagination (fine at 2,000 rows, large with `public_key` selected then discarded: it reads the Long Text key for each device just to compute a boolean).
- `my_attendance` reuses `_attendance_summary` with `page_size = MAXIMUM_PAGE_SIZE`.
- Not verified: actual runtimes and query plans (to be gathered with `EXPLAIN` in S1), whether `tabEmployee Checkin` has an index on (employee, time).

## Decision (made on the owner's delegation)

1. Keyset pagination for `attendance_events`: cursor = `(captured_at, name)` encoded opaque; keep `page` working for compatibility but cap `page * page_size` to 10,000 rows with a clear error pointing to the cursor. Reason: stable, constant-cost deep paging.
2. Range predicates only: filter on `time >= day_start and time < next_day`, group by a stored/generated day via `date(time)` only in the select, rely on the (employee, time) index to bound rows; require a date window of at most 92 days per call. Reason: bounds worst-case work.
3. Drop the separate full count for `total` when over 100,000 groups: return `total: null, has_more: bool` using `limit + 1`. Reason: counting is as expensive as the query.
4. `missing_checkout` rewritten as one aggregate per employee-day with a conditional `max(case when log_type='OUT' ...)`, filter `having out_count = 0`. Reason: single scan, no correlated subquery.
5. `roster_status` becomes counts via SQL (`count` with anti-join) plus the first 100 missing employees by `limit 100`. Reason: O(1) memory.
6. `device_status` selects `public_key is not null` as a boolean, not the key, and supports pagination (`page`, `page_size`, filter `branch`, `healthy`).
7. No materialised summary tables in this ticket. Revisit only if S1 shows a 31-day all-company summary above 5 s after the above; named follow-up: a nightly `Attendance Daily Summary` table.
8. Out of scope: changing the response field names; adding new reports; the events table itself.

## Proposed approach

| Endpoint or report | Change | Cost after |
| --- | --- | --- |
| `attendance_events` | keyset cursor, stable order `(captured_at, name)`, max window 92 days | O(page) with an index on `(branch_id, captured_at)` or `(captured_at)` |
| `attendance_summary` | window cap, `limit + 1` paging, no N+1 name lookups | O(rows in window for the employees returned) |
| `Missing Checkout` | single aggregate | one scan of the window |
| `Daily Attendance Summary` | window cap check, same predicate rules (read its file in S2) | as above |
| `roster_status` | SQL counts | O(E) in the database, O(100) in Python |
| `device_status` | boolean key flag, pagination | O(page) |
| `health` | cached for 30 s in `frappe.cache` per site | one set of counts per 30 s |

Contract first: update `docs/API.md` and add `docs/openapi-insights-v1.yaml` (new) with `cursor`, `next_cursor`, `has_more`, `total` nullable. Authentication and rate limiting stay at the gateway.

## Acceptance criteria

1. `attendance_events` returns the same rows in the same order as before for the first page, and following `next_cursor` for 20 pages never repeats or skips a row (including rows with equal `captured_at`).
2. A window over 92 days returns a clear 4xx style validation error naming the limit.
3. `attendance_summary` for 31 days, all branches, on a seeded site with 1,000,000 checkins returns the first 500 rows in under 2 s (target; baseline will confirm).
4. `Missing Checkout` returns exactly the same rows as the old query on a seeded fixture (parity test with a legacy copy in tests).
5. `roster_status` on 50,000 employees uses under 20 MB of Python memory and returns identical counts.
6. `health` returns the same keys; repeated calls within 30 s do not hit the database (query counter).
7. Failure path: an invalid cursor returns a validation error, never a stack trace or an empty silent result.
8. Re-running any read endpoint changes nothing.

## Test plan

- Unit (pure): cursor encode/decode, window validation, paging `limit+1` logic.
- Integration: harness seeds 1,000,000 checkins plus 1,000,000 events; run `EXPLAIN` before and after in `docs/capacity-baseline.md`; parity of old and new `Missing Checkout` output on a fixture of 5,000 employee-days with planted missing check-outs.
- Data checks: number of rows paged via cursor equals `select count(*)` for the window.
- Commands: `ruff check server/face_attendance`; `python -m pytest server/face_attendance -q`.
- Expected pre-existing failures: none known.

## Back-of-envelope

| Item | Assumption (estimate) | Number | Consequence |
| --- | --- | --- | --- |
| Checkins | 100,000 a day | 3 million a month, 36 million a year | any unindexed scan over a year is unusable |
| Event export | offset 1,000,000 | MariaDB reads and discards 1,000,000 rows | seconds per page, grows linearly |
| Summary 31 days | 3.1 million checkins grouped | one pass about 1 to 3 s with the right index (estimate) | acceptable for a manager screen, not for per-employee loops |
| Roster status | 50,000 employees x 2 lists | about 10 MB of Python objects per call | fine until concurrent calls |
| Health | 7 counts | up to 7 table scans if unindexed | caching bounds it to 1 run per 30 s |

All estimates; S1 replaces them with measured plans and timings.

## Risks

- Changing pagination semantics breaks customers who loop with `page`: keep `page` working within the 10,000-row cap and announce the cursor in the docs.
- Index additions slow writes: owned by the baseline ticket; this ticket only requests indexes through it.
- Hot files: `insights.py` (single owner for this ticket; the background-jobs ticket also edits `health`; whoever lands second keeps both sets of keys).

## Implementation stories

### S1. Plans and parity fixtures
- Goal: evidence before edits.
- Depends on: ticket `baseline-load-harness-and-indexes` S1 (seed); if absent, skip and say so
- Files: `docs/capacity-baseline.md`, `server/face_attendance/face_attendance/tests/fixtures/missing_checkout.json` (new)
- Steps: record `EXPLAIN` and timing of the five slow queries on the seeded site; build the parity fixture.
- Verify: plans pasted.
- Done when: each "not verified" item above is resolved.
- If it fails: no seeded site -> label the ticket numbers as unmeasured and continue with S2 (pure code).
- Stop and ask if: none.
- Commit: `docs(capacity): record report query plans`

### S2. Pure paging and window helpers
- Goal: testable cursor and window logic.
- Depends on: none
- Files: `server/face_attendance/face_attendance/paging.py` (new), `server/face_attendance/face_attendance/tests/test_paging.py` (new)
- Steps: `encode_cursor/decode_cursor` (base64 of JSON with HMAC using the site secret passed in, so clients cannot forge cursors), `validate_window(start, end, max_days)`, `limit_plus_one(rows, size)`.
- Verify: `python -m pytest server/face_attendance -q`.
- Done when: bad, tampered and expired cursors are rejected in tests.
- If it fails: HMAC key unavailable in tests -> pass the key as an argument.
- Stop and ask if: none.
- Commit: `feat(server): add cursor and window helpers`

### S3. Events and summary endpoints
- Goal: constant-cost deep paging and bounded summaries.
- Depends on: S2
- Files: `server/face_attendance/face_attendance/api/insights.py`, `docs/API.md`, `docs/openapi-insights-v1.yaml` (new)
- Locate: `grep -n "def attendance_events\|def _attendance_summary\|limit_start" server/face_attendance/face_attendance/api/insights.py`
- Steps: write the OpenAPI first; implement keyset for events with `order_by="captured_at asc, name asc"` and `(captured_at, name) > (%s, %s)` predicate (raw SQL for the tuple comparison); cap window; `limit + 1` for summary; remove the per-row name lookup by selecting `e.employee_name` in the event-mode query via a join.
- Verify: parity of first-page output; cursor walk test; `ruff check`.
- Done when: acceptance 1, 2, 3, 7 hold.
- If it fails: ties across pages -> add `name` to both order and predicate.
- Stop and ask if: a consumer needs windows over 92 days -> use fallback: keep the cap configurable in settings up to 366 days.
- Commit: `perf(server): keyset pagination and bounded windows for insights`

### S4. Reports and roster status
- Goal: fix the remaining slow reads.
- Depends on: S1
- Files: `server/face_attendance/face_attendance/face_attendance/report/missing_checkout/missing_checkout.py`, `server/face_attendance/face_attendance/face_attendance/report/daily_attendance_summary/daily_attendance_summary.py`, `server/face_attendance/face_attendance/face_attendance/report/device_health/device_health.py`, `server/face_attendance/face_attendance/api/insights.py`
- Steps: rewrite `Missing Checkout` as one aggregate with `having`; apply window cap to the other two reports; SQL counts for `roster_status`; boolean key flag and pagination for `device_status`; 30 s cache in `health`.
- Verify: parity tests; query counter on `health`.
- Done when: acceptance 4, 5, 6 hold.
- If it fails: report returns different rows than before -> the old query treated a day by server timezone in `date()`; keep the same timezone handling.
- Stop and ask if: parity differs on real data in a way that looks like an old bug -> park (owner decides which is correct) and keep the old output.
- Commit: `perf(server): single-pass reports and SQL roster counts`

### S5. Measure and document
- Goal: real numbers.
- Depends on: S3, S4
- Files: `docs/capacity-baseline.md`, `docs/API.md`
- Steps: re-run timing on the 1,000,000-row site, replace estimate rows, document the cursor and window cap and the follow-up (daily summary table) if S3 or S4 targets missed.
- Verify: numbers pasted.
- Done when: docs and numbers present.
- If it fails: targets missed -> write the follow-up item under "Next".
- Stop and ask if: 31-day summary over 5 s -> use fallback: open the follow-up for a nightly summary table.
- Commit: `docs: record report performance and API paging`
