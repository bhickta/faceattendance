import base64
import json
import sys
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

sys.path.insert(0, str(Path(__file__).resolve().parent))

import drive


def generate_key_pair():
    private_key = ec.generate_private_key(ec.SECP256R1())
    private_der = private_key.private_bytes(
        encoding=serialization.Encoding.DER,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    public_der = private_key.public_key().public_bytes(
        encoding=serialization.Encoding.DER,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    return private_key, base64.b64encode(private_der).decode(), base64.b64encode(public_der).decode()


def test_signature_matches_server_verification_and_rejects_wrong_key():
    private_key, private_b64, public_b64 = generate_key_pair()
    other_private, _, _ = generate_key_pair()
    loaded = drive.load_private_key(private_b64)
    payload = {"schema_version": 1, "device_id": "LT-1-1", "events": [{"event_id": "x"}]}
    body = drive.canonical_body(payload)
    signature = drive.sign_body(loaded, body)
    assert drive.verify_signature(public_b64, body, signature) is True
    tampered = body + b" "
    assert drive.verify_signature(public_b64, tampered, signature) is False
    other_signature = drive.sign_body(other_private, body)
    assert drive.verify_signature(public_b64, body, other_signature) is False


def test_percentiles_and_summary():
    samples = [10, 20, 30, 40, 50, 60, 70, 80, 90, 100]
    assert drive.percentile(samples, 0.50) == 55.0
    assert drive.percentile(samples, 0.95) == 95.5
    assert drive.percentile([], 0.5) is None
    summary = drive.summarize_latencies([1, 2, 3])
    assert summary["count"] == 3
    assert summary["p50"] == 2.0
    assert summary["mean"] == 2.0


def test_jitter_and_burst_schedules_are_deterministic():
    jitter = drive.jittered_start_times(10, 60, seed=3)
    assert jitter == drive.jittered_start_times(10, 60, seed=3)
    assert len(jitter) == 10
    assert all(0 <= value <= 60 for value in jitter)
    assert drive.jittered_start_times(5, 60, seed=3, mode="burst") == [0.0] * 5


def test_event_payload_and_device_names_match_seed():
    assert drive.device_id_for(1) == "LT-1-1"
    assert drive.device_id_for(4) == "LT-4-1"
    event = drive.build_event_payload("LT-1-1", 1, 1, "LT-SITE-1")
    assert event["device_sequence"] == 1
    assert event["person_id"] == "LT-E-1"
    assert event["device_id"] == "LT-1-1"
    assert len(event["event_id"]) == 36
    parsed = json.loads(drive.canonical_body(event))
    assert parsed["event_id"] == event["event_id"]


def test_wrong_key_main_exits_non_zero(tmp_path, monkeypatch):
    _, private_b64, public_b64 = generate_key_pair()
    keys_path = tmp_path / "keys.json"
    keys_path.write_text(
        json.dumps(
            [
                {"private_key_pem": private_b64, "public_key_der": public_b64},
            ]
        ),
        encoding="utf-8",
    )

    class FakeResponse:
        status_code = 401

    def fake_post(*args, **kwargs):
        return FakeResponse()

    import requests

    monkeypatch.setattr(requests, "post", fake_post)
    exit_code = drive.main(
        [
            "--scenario",
            "state",
            "--devices",
            "1",
            "--duration",
            "0",
            "--base-url",
            "https://example.invalid",
            "--keys",
            str(keys_path),
            "--key-offset",
            "1",
        ]
    )
    assert exit_code == 1


def test_ok_main_exits_zero(tmp_path, monkeypatch):
    _, private_b64, public_b64 = generate_key_pair()
    keys_path = tmp_path / "keys.json"
    keys_path.write_text(
        json.dumps([{"private_key_pem": private_b64, "public_key_der": public_b64}]),
        encoding="utf-8",
    )
    out = tmp_path / "report.json"

    class FakeResponse:
        status_code = 200

    import requests

    monkeypatch.setattr(requests, "post", lambda *a, **k: FakeResponse())
    exit_code = drive.main(
        [
            "--scenario",
            "mixed",
            "--devices",
            "1",
            "--duration",
            "0",
            "--rate",
            "1000",
            "--base-url",
            "https://example.invalid",
            "--keys",
            str(keys_path),
            "--json-out",
            str(out),
        ]
    )
    assert exit_code == 0
    report = json.loads(out.read_text())
    assert report["calls"] == 3
    assert report["errors"] == 0
