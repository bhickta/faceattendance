#!/usr/bin/env python3
"""Signed synthetic device traffic driver for capacity measurements.

Replays sync_state, sync_roster and submit_events with P-256 ECDSA signatures
identical to the kiosk. Prints p50/p95/p99 latency per endpoint and exits
non-zero when every call is rejected (for example a wrong signing key).
"""

from __future__ import annotations

import argparse
import base64
import json
import math
import random
import statistics
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

SCENARIOS = ("ingest", "roster", "state", "mixed")


def load_private_key(encoded_pem_or_der):
    from cryptography.hazmat.primitives import serialization

    raw = base64.b64decode(encoded_pem_or_der, validate=True)
    return serialization.load_der_private_key(raw, password=None)


def sign_body(private_key, body: bytes) -> str:
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec

    signature = private_key.sign(body, ec.ECDSA(hashes.SHA256()))
    return base64.b64encode(signature).decode("ascii")


def verify_signature(public_key_der_b64: str, body: bytes, signature_b64: str) -> bool:
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    try:
        public_key = serialization.load_der_public_key(
            base64.b64decode(public_key_der_b64, validate=True)
        )
        public_key.verify(
            base64.b64decode(signature_b64, validate=True),
            body,
            ec.ECDSA(hashes.SHA256()),
        )
        return True
    except (InvalidSignature, ValueError, TypeError):
        return False


def percentile(samples, fraction):
    if not samples:
        return None
    ordered = sorted(samples)
    if len(ordered) == 1:
        return float(ordered[0])
    rank = fraction * (len(ordered) - 1)
    lower = int(math.floor(rank))
    upper = int(math.ceil(rank))
    if lower == upper:
        return float(ordered[lower])
    weight = rank - lower
    return float(ordered[lower] * (1 - weight) + ordered[upper] * weight)


def summarize_latencies(samples_ms):
    return {
        "count": len(samples_ms),
        "p50": percentile(samples_ms, 0.50),
        "p95": percentile(samples_ms, 0.95),
        "p99": percentile(samples_ms, 0.99),
        "mean": statistics.fmean(samples_ms) if samples_ms else None,
    }


def jittered_start_times(count, duration_seconds, seed=1, mode="jitter"):
    rng = random.Random(seed)
    if count <= 0:
        return []
    if mode == "burst":
        return [0.0] * count
    return sorted(rng.uniform(0, max(0.0, duration_seconds)) for _ in range(count))


def canonical_body(payload: dict) -> bytes:
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")


def device_id_for(index: int, devices_per_site: int = 1) -> str:
    site = (index - 1) // devices_per_site + 1
    local = (index - 1) % devices_per_site + 1
    return f"LT-{site}-{local}"


def build_event_payload(
    device_id: str,
    sequence: int,
    person_number: int,
    branch_id: str,
    captured_at: str | None = None,
):
    return {
        "event_id": str(uuid.uuid5(uuid.NAMESPACE_URL, f"lt-driver|{device_id}|{sequence}")),
        "device_sequence": sequence,
        "person_id": f"LT-E-{person_number}",
        "device_id": device_id,
        "branch_id": branch_id,
        "gate_id": "LT-GATE-1",
        "assignment_version": "1",
        "event_type": "IN" if sequence % 2 else "OUT",
        "captured_at": captured_at or datetime.now(timezone.utc).isoformat(),
        "boot_id": "LT-BOOT",
        "timestamp_confidence": "UNVERIFIED",
        "match_score": 0.85,
        "liveness_score": 0.95,
        "model_version": "LT-MODEL",
        "template_version": f"lt-{person_number}",
        "roster_version": "lt-roster",
    }


class DeviceSession:
    def __init__(self, base_url, device_id, private_key, api_key, api_secret):
        self.base_url = base_url.rstrip("/")
        self.device_id = device_id
        self.private_key = private_key
        self.api_key = api_key
        self.api_secret = api_secret
        self.sequence = 0

    def post(self, method: str, payload: dict):
        import requests

        body = canonical_body(payload)
        signature = sign_body(self.private_key, body)
        url = f"{self.base_url}/api/method/face_attendance.api.v1.{method}"
        started = time.perf_counter()
        response = requests.post(
            url,
            data=body,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"token {self.api_key}:{self.api_secret}",
                "X-Device-Signature": signature,
            },
            timeout=30,
        )
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        return response.status_code, elapsed_ms


def _make_parser():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenario", choices=SCENARIOS, default="ingest")
    parser.add_argument("--devices", type=int, default=200)
    parser.add_argument("--devices-per-site", type=int, default=1)
    parser.add_argument("--employees", type=int, default=5000)
    parser.add_argument("--duration", type=int, default=60)
    parser.add_argument("--rate", type=float, default=10.0, help="max requests per second")
    parser.add_argument("--start-mode", choices=("jitter", "burst"), default="jitter")
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--base-url", default="http://test.localhost:8000")
    parser.add_argument("--api-key", default="lt-api-key")
    parser.add_argument("--api-secret", default="lt-api-secret")
    parser.add_argument("--keys", default=str(Path(__file__).resolve().parent / "keys.json"))
    parser.add_argument("--key-offset", type=int, default=0, help="use keys shifted to test wrong keys")
    parser.add_argument("--json-out")
    return parser


def run(args):
    import requests

    keys = json.loads(Path(args.keys).read_text(encoding="utf-8"))
    if not keys:
        raise SystemExit("keys.json is empty; run seed.py first")
    if args.devices > len(keys):
        raise SystemExit(f"keys.json has {len(keys)} keys but {args.devices} devices requested")

    sessions = []
    for index in range(1, args.devices + 1):
        key_entry = keys[(index - 1 + args.key_offset) % len(keys)]
        private_key = load_private_key(key_entry["private_key_pem"])
        sessions.append(
            DeviceSession(
                args.base_url,
                device_id_for(index, args.devices_per_site),
                private_key,
                args.api_key,
                args.api_secret,
            )
        )

    methods = {
        "ingest": ["submit_events"],
        "roster": ["sync_roster"],
        "state": ["sync_state"],
        "mixed": ["sync_state", "sync_roster", "submit_events"],
    }[args.scenario]
    schedule = jittered_start_times(
        args.devices, args.duration, seed=args.seed, mode=args.start_mode
    )
    latencies = {method: [] for method in methods}
    status_counts = {}
    errors = 0
    started_at = time.monotonic()
    min_interval = 1.0 / args.rate if args.rate > 0 else 0.0
    last_request = 0.0
    calls = 0

    for device_index, fire_at in enumerate(schedule, start=1):
        wait = fire_at - (time.monotonic() - started_at)
        if wait > 0:
            time.sleep(wait)
        session = sessions[device_index - 1]
        branch_id = f"LT-SITE-{(device_index - 1) // args.devices_per_site + 1}"
        for method in methods:
            nap = last_request + min_interval - time.monotonic()
            if nap > 0:
                time.sleep(nap)
            last_request = time.monotonic()
            if method == "sync_state":
                payload = {
                    "schema_version": 1,
                    "device_id": session.device_id,
                    "app_version": "loadtest-driver",
                }
            elif method == "sync_roster":
                payload = {
                    "schema_version": 1,
                    "device_id": session.device_id,
                    "app_version": "loadtest-driver",
                    "roster_version": None,
                    "roster_mode": "v2",
                    "supports_delta": True,
                    "page_size": 500,
                }
            else:
                session.sequence += 100
                person = (device_index - 1) % max(1, args.employees) + 1
                events = [
                    build_event_payload(session.device_id, session.sequence + offset, person, branch_id)
                    for offset in range(1, 11)
                ]
                payload = {
                    "schema_version": 1,
                    "device_id": session.device_id,
                    "app_version": "loadtest-driver",
                    "events": events,
                }
            try:
                status, elapsed_ms = session.post(method, payload)
                latencies[method].append(elapsed_ms)
                key = f"{method}:{status}"
                status_counts[key] = status_counts.get(key, 0) + 1
                calls += 1
                if status in (401, 403):
                    errors += 1
            except (requests.RequestException, OSError) as error:
                errors += 1
                status_counts[f"{method}:error"] = status_counts.get(f"{method}:error", 0) + 1
                print(f"request error: {error}", file=sys.stderr)

    report = {
        "scenario": args.scenario,
        "devices": args.devices,
        "duration_seconds": args.duration,
        "calls": calls,
        "errors": errors,
        "status_counts": status_counts,
        "latency_ms": {
            method: summarize_latencies(samples) for method, samples in latencies.items()
        },
    }
    print(f"scenario={args.scenario} devices={args.devices} duration={args.duration}s calls={calls} errors={errors}")
    for method, stats in report["latency_ms"].items():
        print(
            f"{method}: count={stats['count']} p50={stats['p50']} p95={stats['p95']} p99={stats['p99']}"
        )
    print(f"status_counts={status_counts}")
    if args.json_out:
        Path(args.json_out).write_text(json.dumps(report, indent=2), encoding="utf-8")
    if calls == 0 or errors == calls:
        print("all requests failed (check signing key / URL / credentials)", file=sys.stderr)
        return 1
    return 0


def main(argv=None):
    args = _make_parser().parse_args(argv)
    return run(args)


if __name__ == "__main__":
    raise SystemExit(main())
