# Architecture

## Target flow

```text
CameraX frame
  -> face detection and quality gate
  -> liveness / presentation-attack detection
  -> aligned face crop
  -> on-device embedding model
  -> encrypted local template match
  -> attendance policy and duplicate guard
  -> durable local outbox
  -> authenticated HTTPS synchronization
```

## Suggested modules

- `device`: Device Owner, Lock Task, boot and administrative recovery
- `vision`: capture, detection, alignment, liveness and embeddings
- `enrollment`: consent, multi-frame enrollment and duplicate detection
- `attendance`: check-in/out policy and review states
- `storage`: encrypted templates and Room-backed outbox
- `sync`: WorkManager upload with idempotency and exponential backoff
- `admin`: protected provisioning, diagnostics and kiosk exit

## Synchronization contract

Each event should have a UUID generated before the network request. The server must enforce uniqueness on that ID so retries cannot duplicate attendance.

```json
{
  "event_id": "c3707a83-1901-4a67-bf89-cc335dd79f9b",
  "person_id": "EMP-1042",
  "device_id": "KIOSK-03",
  "event_type": "CHECK_IN",
  "captured_at": "2026-09-16T08:57:21+05:30",
  "match_score": 0.81,
  "liveness_passed": true,
  "model_version": "face-v1"
}
```

The backend should authenticate each managed device, record server receipt time, validate timestamps and return an explicit acknowledgement for every accepted event.

## Flash and batch decision rule

- Flash mode records a punch without a button tap or prompted blink, using passive liveness plus
  multi-frame evidence. Batch/lane mode tracks up to 8 faces and processes at most 4 per frame.
- Fast path is a strict subset of the legacy accept rule (score >= 0.72, margin >= 0.08, passive
  liveness >= 0.85). Defaults are provisional and uncalibrated: at least 3 qualifying frames out of
  the last 5 spanning >= 400 ms, per-frame score >= 0.76, margin >= 0.10, liveness >= 0.90, mean
  liveness >= 0.92, same top identity, pairwise embedding cosine >= 0.85, and natural motion
  (eye dip/recover or yaw change >= 3 degrees). Average of qualifying embeddings is used for confirm.
- Anything less certain escalates, never silently rejects: "Look at the camera" at 3 s or 2 s without
  motion; legacy Check in/Check out buttons plus blink challenge at 6 s. Below legacy liveness 0.85
  is rejected with the existing liveness message. Duplicate identity on another track within 2 s
  holds both then escalates.
- Config from the server is clamped (`FlashConfig.fromServer`); bad fields keep the previous valid
  value. Defaults ship off per device and need the non-inferiority report before real use.

## Roster sync and storage

- Templates are scoped by branch: a template is visible only when enabled and either `all_branches = 1`
  or an `Allowed Branch` row matches the device branch. Empty branch list means no kiosk by default.
- `Roster Version` keeps a per-branch and a `__global__` counter; `Roster Change` records added/changed
  and removed person ids for 30 days. `sync_roster` returns `unchanged` (no embedding read), `delta`
  or `full` pages of 500 templates. Old kiosk versions receive a capped single full response.
- The kiosk stores the roster as binary format v2 (`RosterFormat`, 256-record chunks, each chunk
  AES-GCM encrypted with its own IV), reads legacy v1 files and deletes v1 after a successful v2 write.
  The in-memory roster is one contiguous pre-normalised `TemplateMatrix`; matching is a single
  allocation-free top-two pass O(N x 256) with parity to the legacy matcher.
- Devices report `match_ms_p50`, `match_ms_p95` and `identify_ms_p95` in `sync_state`.

## Batch ingest and follow-ups

- `submit_events` locks the device row, prefetches duplicates, employees and used sequences, validates
  events in pure Python, inserts accepted events in one bulk statement and enqueues
  `process_followups` after commit for deliveries and idempotent `Employee Checkin` projection.
- `accepted` means durably stored; the check-in follows within the background job target of 60 s.
  `quarantine` reasons are unchanged (`untrusted_timestamp`, `future_timestamp`,
  `outside_offline_window`, `stale_assignment`). Rejection reason codes include `missing_fields`,
  `bad_uuid`, `device_mismatch`, `assignment_mismatch`, `bad_event_type`, `bad_sequence`,
  `bad_score`, `bad_field`, `bad_timestamp`, `unknown_person`, `event_id_reused`, `sequence_used`.
- Keyboard/device sync drains up to five batches of 100 per run, starts with a stored random 0-120 s
  periodic delay and a 10 s punch debounce, and honours `Retry-After` for 429/503.
- Recommended gateway limits: 10 requests/second per site with bursts, 100 KB request bodies, and
  `submit_events` max 100 events (about 60 KB before flash evidence). Rate limits and body limits stay
  at the gateway/proxy.
