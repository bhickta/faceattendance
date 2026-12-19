# Each kiosk downloads only its own site's faces, and only when something changed

| | |
| --- | --- |
| Type | Improvement |
| Suggested priority | P0: today a 50,000-employee company sends every face to every kiosk |
| Area | `server/face_attendance/face_attendance/api/v1.py` (`sync_roster`, `_register_face`, `approve_registration`), `app/.../sync/AttendanceApiClient.kt`, `app/.../sync/AttendanceSyncWorker.kt`, `app/.../vision/BiometricRosterStore.kt`, `docs/API.md` |
| Checked against | `main` @ `fd411c5`, 2026-12-19, code read only |

## Problem

A kiosk at a small site should only know the people who work there. Today a person enrolled without a
branch list is sent to every kiosk, so each kiosk stores and compares against everyone. Every
15-minute sync makes the server read every face from the database even when nothing changed, and the
kiosk has to hold the whole company in memory. At thousands of sites this slows the server, drains
phone memory and storage, and raises the chance of recognising the wrong person.

## Evidence

- `api/v1.py::sync_roster` runs one SQL join selecting `bt.embedding` for all matching templates, then
  compares `payload.get("roster_version")` with a hash built from the rows. The embedding column is read
  before the change check. Version material uses `bt.modified`, template version, person id and name only.
- The same SQL treats "no `Allowed Branch` rows" as "visible to every device"
  (`not exists (select 1 from tabAllowed Branch ... )`).
- `_register_face` and `approve_registration` both do `template.set("allowed_branches", [])` when no branches
  are given: approved kiosk self-registrations are visible everywhere.
- `app/.../vision/BiometricRosterStore.kt`: whole roster is one JSON string
  (`encode`/`decode` with `JSONObject`), encrypted as one blob, cached as `List<FaceTemplate>`.
  `AttendanceSyncWorker.doWork` calls `client.syncRoster(rosterStore.get()?.version)` every run.
- Roster version is a SHA-256 of all visible rows, so one new employee changes the version and the
  whole roster is re-sent (no delta).
- Not verified: response size on a real site, kiosk heap limit (`largeHeap` is not set; check
  `app/src/main/AndroidManifest.xml`), whether Frappe gzips responses in the deployment's proxy.

## Decision (made on the owner's delegation)

1. A template with no allowed branches stops meaning "everyone". New rule: empty means "no kiosk"
   unless the template has `all_branches = 1` (new checkbox, default off). Reason: least privilege, and the
   biggest single cut in roster size. Needs owner confirmation of the migration (see index.md).
2. Migration keeps today's behaviour for existing templates by setting `all_branches = 1` on every
   template that currently has no `Allowed Branch` rows, then HR narrows them. Reason: no kiosk loses people on deploy.
3. Roster version becomes cheap: a per-branch counter row `Roster Version` (new DocType, one row per
   branch plus one "global") bumped inside template save/delete. Server compares it before reading any
   embedding. Reason: unchanged sync costs one indexed read.
4. Delta sync: the kiosk sends its version; the server returns `added_or_changed` and `removed` person ids
   since that version using a change log table `Roster Change` (new DocType: branch, person_id, version,
   action, created). If the kiosk version is older than the retained log (30 days) or unknown, return the full roster.
   Reason: a daily change of a few templates should cost kilobytes, not megabytes.
5. Full roster is returned in pages of 500 templates (`cursor`), each page signed like any other request.
   Reason: bounded memory on server and kiosk, restartable download.
6. Rejected: websocket or push roster updates (kiosks are behind unknown networks, battery and store policy);
   rejected: per-person endpoint calls (chatty).
7. Out of scope: changing the embedding model or matcher (next tickets).

## Proposed approach

| Step | Server | Kiosk |
| --- | --- | --- |
| Version check | read `Roster Version` for branch and for global in one query | send `roster_version`, `page_size` |
| Unchanged | `{"changed": false, "roster_version": v}` and no embedding read | no write |
| Delta | rows from `Roster Change` where version > kiosk version | apply upserts and removals to the local store, then set new version atomically |
| Full | paged select by `bt.name > cursor order by bt.name limit 500` | collect pages into a temp file, swap when the last page arrives |
| Storage | n/a | binary format v2: header, count, then fixed records (person id, name, template version, 256 floats) so it can be memory-mapped; file stays AES-GCM encrypted by chunks of 256 records |
| Cap | `Face Attendance Settings.max_roster_size` default 5,000; over the cap, the response includes a `warning` and the health API shows it | show a banner on the admin screen |

OpenAPI first: update `docs/API.md` and add `docs/openapi-device-v1.yaml` (new) describing `sync_roster`
request (`roster_version`, `cursor`, `page_size`) and response (`mode: unchanged|delta|full`, `next_cursor`,
`removed`). Auth, rate limits and TLS stay at the gateway or proxy; business code only validates the signature.

Complexity: version check O(1) indexed read; delta O(changes since version); full O(N/500) requests,
each O(500) with an index range scan on `bt.name`. Space on kiosk O(site roster).

## Acceptance criteria

1. A kiosk whose branch has 25 templates receives only those 25 plus any with `all_branches = 1`.
2. A sync with an up-to-date version executes zero reads of `tabBiometric Template.embedding`
   (verified by query log).
3. Adding one employee produces a delta response containing exactly that person; deleting or disabling one
   produces the person id in `removed`.
4. A kiosk with a version older than the log, or a version the server does not know, receives a full roster.
5. Interrupting a full download after page 2 leaves the previous roster in use; next sync resumes or restarts and ends consistent.
6. Re-running the migration changes nothing (no template flips twice).
7. Failure path: a page with a bad signature or a corrupt embedding is rejected and the kiosk keeps the old roster and does not crash.
8. Old kiosk app versions that send only `roster_version` still get a valid full roster (single page of up to the cap) until the minimum app version is raised.

## Test plan

- Unit (server, pure): version/delta selection function `select_roster_mode(kiosk_version, branch_version, log_floor)`; paging boundaries.
- Unit (Android): `BiometricRosterStore` v2 round trip, partial-write recovery (kill between pages), delta apply (add, update, remove, duplicate id rejected).
- Integration: `tools/loadtest/drive.py --scenario roster` (from ticket baseline) with 200 sites; count of embedding reads.
- Data check: after migration `select count(*) from tabBiometric Template bt where not exists (select 1 from tabAllowed Branch ab where ab.parent = bt.name) and all_branches = 0` equals 0 for pre-existing rows.
- Commands: `ruff check server/face_attendance`, `python -m pytest server/face_attendance -q`, `./gradlew testDebugUnitTest assembleDebug`.
- Expected pre-existing failures: none known.

## Back-of-envelope

| Item | Assumption (estimate) | Number | Consequence |
| --- | --- | --- | --- |
| Embedding size | 256 float32 | 1,024 B raw, 1,368 B base64 | JSON roster of N templates about N x 1.5 KB |
| Company roster today | 50,000 templates visible everywhere | about 75 MB per sync response | cannot fit kiosk heap, and a 3G link needs minutes |
| Server read today | each sync reads all rows | 2,000 devices / 900 s = 2.2 syncs/s x 68 MB = about 150 MB/s DB reads | database saturates before CPU does |
| Scoped site | 25 employees | 25 x 1.5 KB = 38 KB | 2,000x smaller |
| Unchanged sync after fix | one indexed read | under 5 ms server time | 2.2 req/s is trivial |
| Delta | 50 changes a day per 2,000 sites, each seen by 1 branch | few KB per device per day | near zero |
| Kiosk file (v2) | 25 x (1,024 + about 120) | about 29 KB | negligible; 5,000 cap is 5.7 MB |

All numbers are estimates until the baseline ticket measures them.

## Risks

- Migration flips visibility: mitigated by decision 2 (existing behaviour preserved) and a dry-run mode printing counts.
- Version counter drift (missed bump) shows stale faces: mitigated by also bumping in `on_trash`/`on_update` hooks and a nightly job that recomputes the checksum and compares (S4).
- Concurrent saves racing on the counter: use `update ... set version = version + 1` (atomic), never read-modify-write.
- Hot files: `api/v1.py` (also touched by tickets for ingest and duplicate checks): land this ticket's `sync_roster` change in its own commit and rebase early; `AttendanceApiClient.kt`.

## Implementation stories

### S1. Server schema: Roster Version, Roster Change, all_branches
- Goal: data model with no behaviour change.
- Depends on: none
- Files: `server/face_attendance/face_attendance/face_attendance/doctype/roster_version/roster_version.json` (new), `.../roster_version/roster_version.py` (new), `.../roster_version/__init__.py` (new), `.../doctype/roster_change/roster_change.json` (new), `.../roster_change/roster_change.py` (new), `.../roster_change/__init__.py` (new), `.../doctype/biometric_template/biometric_template.json`, `.../biometric_template/biometric_template.py`
- Locate: `grep -n allowed_branches server/face_attendance/face_attendance/face_attendance/doctype/biometric_template/biometric_template.json`
- Steps: add `Roster Version` (branch Data unique, version Int, `branch` of "__global__" for all-branch templates); add `Roster Change` (branch, person_id, version, action Select Upsert/Remove, creation indexed); add `all_branches` Check default 0 on Biometric Template; add a pure function `plan_roster_bump(old_state, new_state)` returning which branches to bump.
- Verify: `ruff check`, `python -m pytest` for `plan_roster_bump` cases (branch added, removed, disabled, all_branches toggled, employee person id changed).
- Done when: doctypes load on `bench migrate`; unit tests green.
- If it fails: DocType JSON error in CI "Validate DocType JSON" step; fix syntax.
- Stop and ask if: Frappe version lacks `Data` unique child behaviour used here -> use fallback: store branch as the document name (`autoname: field:branch`).
- Commit: `feat(server): add roster version and change log doctypes`

### S2. Bump versions on template changes, with migration
- Goal: counters and log always follow template edits.
- Depends on: S1
- Files: `.../doctype/biometric_template/biometric_template.py`, `server/face_attendance/face_attendance/patches/v0_2/backfill_roster_versions.py` (new), `server/face_attendance/face_attendance/patches.txt` (new if baseline ticket not merged, else edit)
- Steps: in `BiometricTemplate.on_update` and `on_trash` compute `plan_roster_bump` and run atomic `update tabRoster Version set version = version + 1` per branch, inserting `Roster Change` rows; add `Employee.on_update` handling for changed `biometric_person_id`/status (hook in `hooks.py` `doc_events`); patch sets `all_branches = 1` for templates without allowed branches (idempotent: only where `all_branches = 0` and no child rows and a marker `Roster Version` row for `__migrated__` absent) and seeds a version row per branch.
- Verify: unit tests for the patch decision function; on a seeded site run the patch twice and compare counts.
- Done when: acceptance 6 holds and one template edit bumps exactly the expected branches.
- If it fails: patch runs on every migrate -> missing marker write; write marker in the same transaction.
- Stop and ask if: production has more than 5,000 templates without branches -> park for owner review of `all_branches` before running.
- Commit: `feat(server): bump roster versions on template and employee changes`

### S3. Server `sync_roster` v2 (unchanged, delta, paged full)
- Goal: cheap and bounded responses.
- Depends on: S2
- Files: `server/face_attendance/face_attendance/api/v1.py`, `server/face_attendance/face_attendance/roster.py` (new, pure selection and paging helpers), `server/face_attendance/face_attendance/tests/test_roster.py` (new), `docs/API.md`, `docs/openapi-device-v1.yaml` (new)
- Steps: write the OpenAPI first; move selection logic into `roster.py`; in `sync_roster` read versions first and return `unchanged` before any embedding select; implement delta and cursor paging as in the table; keep the legacy single-response shape when the request carries no `cursor` and no `mode` support flag (acceptance 8); drop `limit_page_length=100000` patterns here.
- Verify: `python -m pytest server/face_attendance -q`; drive `--scenario roster` and confirm zero embedding reads for unchanged.
- Done when: acceptance 1 to 4 and 8 hold on the seeded site.
- If it fails: kiosk gets `changed` always -> version type mismatch (string vs int); compare as strings.
- Stop and ask if: legacy shape cannot be preserved without a 75 MB response -> use fallback: cap legacy responses at `max_roster_size` and return a warning field.
- Commit: `perf(server): serve unchanged, delta and paged rosters`

### S4. Roster checksum job
- Goal: detect drift between counters and templates.
- Depends on: S3
- Files: `server/face_attendance/face_attendance/tasks.py`, `server/face_attendance/face_attendance/hooks.py`
- Steps: add daily `verify_roster_versions` computing per-branch template count and id hash, comparing to a stored value, bumping the version when they differ and logging via `frappe.log_error`.
- Verify: unit test with a manually broken counter; job bumps once, second run does nothing.
- Done when: re-run changes nothing.
- If it fails: job flaps every day -> hash ordering unstable; order by name.
- Stop and ask if: drift found on more than 1 percent of branches in staging -> block (a bump path is missing).
- Commit: `feat(server): add daily roster drift check`

### S5. Kiosk binary roster store v2
- Goal: bounded, resumable roster on the device.
- Depends on: none (format only)
- Files: `app/src/main/java/com/bhickta/faceattendance/vision/BiometricRosterStore.kt`, `app/src/main/java/com/bhickta/faceattendance/vision/RosterFormat.kt` (new), `app/src/test/java/com/bhickta/faceattendance/vision/RosterFormatTest.kt` (new)
- Steps: pure `RosterFormat` encode/decode (no Android classes) with header, count, fixed records; store reads v1 file (existing `biometric_roster_v1.enc`) and writes v2 as `biometric_roster_v2.enc`, deleting v1 after a successful v2 write; keep AES-GCM per chunk of 256 records, new IV each chunk.
- Verify: `./gradlew testDebugUnitTest`.
- Done when: round-trip and truncated-file tests pass; a truncated file returns null rather than crashing.
- If it fails: Keystore calls in unit tests -> keep crypto behind an interface and fake it.
- Stop and ask if: existing devices cannot read v1 after upgrade -> block.
- Commit: `feat(app): add binary roster format v2`

### S6. Kiosk delta and paged sync
- Goal: use the new server modes safely.
- Depends on: S3, S5
- Files: `app/.../sync/AttendanceApiClient.kt`, `app/.../sync/AttendanceSyncWorker.kt`, `app/.../vision/BiometricRosterStore.kt`, `app/src/test/java/com/bhickta/faceattendance/sync/RosterApplyTest.kt` (new)
- Steps: add `mode` handling; download full pages to a temp file and swap atomically; apply delta in one transaction; on any validation failure keep the old roster; add random 0 to 120 s start delay on periodic work to spread load (WorkManager initial delay set once at install).
- Verify: unit tests for apply logic with fakes; `./gradlew testDebugUnitTest assembleDebug`.
- Done when: acceptance 3 to 5 and 7 hold in tests.
- If it fails: delta applied twice -> version stored before data; store data first, version last, in one file write.
- Stop and ask if: roster must exceed `max_roster_size` to function at a real site -> park (owner decides cap).
- Commit: `feat(app): sync roster by delta and pages`

### S7. Documentation and measurement
- Goal: close the loop.
- Depends on: S3, S6
- Files: `docs/API.md`, `docs/ARCHITECTURE.md`, `docs/capacity-baseline.md` (if present, else skip and say so)
- Steps: document modes, cap, `all_branches`; re-measure with the load driver and replace the estimate rows of this ticket.
- Verify: re-run drive `--scenario roster`, record numbers.
- Done when: docs match behaviour and numbers are recorded.
- If it fails: numbers worse than estimates -> record them and open a follow-up ticket.
- Stop and ask if: unchanged-sync p95 over 50 ms at 200 sites -> block.
- Commit: `docs: describe roster delta sync and measured results`
