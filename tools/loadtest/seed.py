#!/usr/bin/env python3
"""Seed a disposable Frappe test site with reproducible synthetic load data.

The tool refuses to run against a site that is not explicitly marked as a
test site. It writes to local ``keys.json`` (git-ignored) the private P-256
keys used later by ``drive.py`` to sign device requests.

Usage (inside a Frappe bench):
    bench --site test.localhost execute ...  # or
    python tools/loadtest/seed.py --site test.localhost --sites 10 --employees 200 --events 1000
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import math
import random
import sys
import uuid
from pathlib import Path

EMBEDDING_DIMENSIONS = 256
PREFIX = "LT-"
KEYS_PATH = Path(__file__).resolve().parent / "keys.json"


def deterministic_site_name(index: int) -> str:
    return f"{PREFIX}SITE-{index}"


def deterministic_device_id(site_index: int, device_index: int) -> str:
    return f"{PREFIX}{site_index}-{device_index}"


def deterministic_device_user(device_id: str) -> str:
    return f"{device_id.lower()}@example.invalid"


def deterministic_employee_name(index: int) -> str:
    return f"{PREFIX}EMP-{index}"


def deterministic_person_id(index: int) -> str:
    return f"{PREFIX}E-{index}"


def deterministic_event_name(device_index: int, event_index: int) -> str:
    return str(uuid.UUID(hashlib.sha256(f"{PREFIX}event|{device_index}|{event_index}".encode()).hexdigest()[:32]))


def deterministic_event_uuid(device_index: int, event_index: int) -> str:
    return deterministic_event_name(device_index, event_index)


def unit_norm_embedding(rng: random.Random) -> list[float]:
    values = [rng.gauss(0.0, 1.0) for _ in range(EMBEDDING_DIMENSIONS)]
    length = math.sqrt(sum(value * value for value in values))
    return [value / length for value in values]


def encode_embedding(values: list[float]) -> str:
    import struct

    raw = struct.pack(f"<{EMBEDDING_DIMENSIONS}f", *values)
    return base64.b64encode(raw).decode("ascii")


def is_test_site(conf: dict, explicit_flag: bool) -> bool:
    return bool(explicit_flag or conf.get("developer_mode"))


def _generate_device_keys(count: int) -> list[dict]:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    keys = []
    for _ in range(count):
        private_key = ec.generate_private_key(ec.SECP256R1())
        private_der = private_key.private_bytes(
            encoding=serialization.Encoding.DER,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        )
        public_pem = private_key.public_key().public_bytes(
            encoding=serialization.Encoding.DER,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        keys.append(
            {
                "private_key_pem": base64.b64encode(private_der).decode("ascii"),
                "public_key_der": base64.b64encode(public_pem).decode("ascii"),
            }
        )
    return keys


def _bulk_insert(doctype: str, rows: list[dict], fields: list[str]) -> int:
    if not rows:
        return 0
    import frappe

    frappe.db.bulk_insert(doctype, fields=fields, values=[tuple(row[f] for f in fields) for row in rows])
    return len(rows)


def seed(sites: int, devices_per_site: int, employees: int, events: int, seed_value: int, flag: bool) -> dict:
    import frappe

    if not is_test_site(frappe.conf, flag):
        raise SystemExit(
            "Refusing to seed: site is not marked as a test site. Pass --i-know-this-is-a-test-site "
            "or enable frappe.conf.developer_mode."
        )
    existing = frappe.db.sql(
        "select count(*) from `tabEmployee` where name not like %s", (f"{PREFIX}%",)
    )[0][0]
    if existing:
        raise SystemExit(
            "Refusing to seed: target site contains Employee rows not prefixed LT-. Use a disposable site."
        )

    rng = random.Random(seed_value)
    added = 0
    keys = _generate_device_keys(sites * devices_per_site)
    KEYS_PATH.write_text(json.dumps(keys), encoding="utf-8")

    branches = []
    for site_index in range(1, sites + 1):
        branch = deterministic_site_name(site_index)
        branches.append(branch)
        if not frappe.db.exists("Branch", branch):
            frappe.get_doc({"doctype": "Branch", "branch": branch}).insert(ignore_permissions=True)
            added += 1

    for device_index in range(1, sites * devices_per_site + 1):
        site_index = (device_index - 1) // devices_per_site + 1
        local_index = (device_index - 1) % devices_per_site + 1
        device_id = deterministic_device_id(site_index, local_index)
        key = keys[device_index - 1]
        if frappe.db.exists("Attendance Device", device_id):
            continue
        user = deterministic_device_user(device_id)
        if not frappe.db.exists("User", user):
            frappe.get_doc(
                {
                    "doctype": "User",
                    "email": user,
                    "first_name": "Loadtest",
                    "enabled": 1,
                    "send_welcome_email": 0,
                    "user_type": "Website User",
                }
            ).insert(ignore_permissions=True)
        frappe.get_doc(
            {
                "doctype": "Attendance Device",
                "device_id": device_id,
                "device_user": user,
                "branch_id": deterministic_site_name(site_index),
                "gate_id": "LT-GATE-1",
                "public_key": key["public_key_der"],
            }
        ).insert(ignore_permissions=True)
        added += 1

    employee_rows = []
    template_rows = []
    for employee_index in range(1, employees + 1):
        name = deterministic_employee_name(employee_index)
        person_id = deterministic_person_id(employee_index)
        branch = branches[(employee_index - 1) % len(branches)]
        if frappe.db.exists("Employee", name):
            continue
        employee_rows.append(
            {
                "name": name,
                "employee_name": f"Loadtest {employee_index}",
                "first_name": f"Loadtest {employee_index}",
                "status": "Active",
                "biometric_person_id": person_id,
            }
        )
        template_name = f"{name}-LT-MODEL"
        if not frappe.db.exists("Biometric Template", template_name):
            template_rows.append(
                {
                    "name": template_name,
                    "employee": name,
                    "enabled": 1,
                    "model_version": "LT-MODEL",
                    "template_version": f"lt-{employee_index}",
                    "embedding": encode_embedding(unit_norm_embedding(rng)),
                }
            )
    if employee_rows:
        # Employee has many mandatory HRMS fields; insert only when the table allows or via doc insert.
        for row in employee_rows:
            if not frappe.db.exists("Employee", row["name"]):
                frappe.get_doc(
                    {
                        "doctype": "Employee",
                        "name": row["name"],
                        "employee_name": row["employee_name"],
                        "first_name": row["first_name"],
                        "status": "Active",
                        "biometric_person_id": row["biometric_person_id"],
                    }
                ).insert(ignore_permissions=True)
                added += 1
    added += _bulk_insert(
        "Biometric Template",
        template_rows,
        ["name", "employee", "enabled", "model_version", "template_version", "embedding"],
    )
    for template_row in template_rows:
        branch = branches[(int(template_row["employee"].rsplit("-", 1)[1]) - 1) % len(branches)]
        frappe.db.sql(
            """insert into `tabAllowed Branch` (name, parent, parenttype, parentfield, branch)
            select md5(concat(parent, branch)), parent, 'Biometric Template', 'allowed_branches', branch
            from (select %s as parent, %s as branch) x
            where not exists (
                select 1 from `tabAllowed Branch` where parent = %s and branch = %s
            )""",
            (template_row["name"], branch, template_row["name"], branch),
        )
        added += 1

    existing_events = frappe.db.sql(
        "select count(*) from `tabFace Attendance Event` where name like %s", (f"{PREFIX}%",)
    )[0][0]
    if events > existing_events and employees:
        event_rows = []
        for event_index in range(1, events + 1):
            device_no = (event_index % max(1, sites * devices_per_site)) + 1
            site_index = (device_no - 1) // devices_per_site + 1
            local_index = (device_no - 1) % devices_per_site + 1
            event_id = deterministic_event_name(device_no, event_index)
            if frappe.db.exists("Face Attendance Event", event_id):
                continue
            event_rows.append(
                {
                    "name": event_id,
                    "event_id": event_id,
                    "payload_hash": hashlib.sha256(event_id.encode()).hexdigest(),
                    "device": deterministic_device_id(site_index, local_index),
                    "device_sequence": event_index,
                    "employee": deterministic_employee_name((event_index - 1) % employees + 1),
                    "branch_id": deterministic_site_name(site_index),
                    "gate_id": "LT-GATE-1",
                    "assignment_version": "1",
                    "event_type": "IN" if event_index % 2 else "OUT",
                    "captured_at": "2026-01-01 08:00:00",
                    "captured_at_iso": "2026-01-01T08:00:00+00:00",
                    "received_at": "2026-01-01 08:00:01",
                    "boot_id": "LT-BOOT",
                    "timestamp_confidence": "TRUSTED",
                    "match_score": 0.85,
                    "liveness_score": 0.95,
                    "model_version": "LT-MODEL",
                    "template_version": f"lt-{(event_index - 1) % employees + 1}",
                    "roster_version": "lt-roster",
                    "disposition": "Quarantined",
                }
            )
        added += _bulk_insert(
            "Face Attendance Event",
            event_rows,
            [
                "name",
                "event_id",
                "payload_hash",
                "device",
                "device_sequence",
                "employee",
                "branch_id",
                "gate_id",
                "assignment_version",
                "event_type",
                "captured_at",
                "captured_at_iso",
                "received_at",
                "boot_id",
                "timestamp_confidence",
                "match_score",
                "liveness_score",
                "model_version",
                "template_version",
                "roster_version",
                "disposition",
            ],
        )

    frappe.db.commit()
    return {"added": added}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--site", help="Frappe site name (optional when run via bench)")
    parser.add_argument("--sites", type=int, default=10)
    parser.add_argument("--devices-per-site", type=int, default=1)
    parser.add_argument("--employees", type=int, default=200)
    parser.add_argument("--events", type=int, default=1000)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--i-know-this-is-a-test-site", action="store_true")
    args = parser.parse_args(argv)

    try:
        import frappe
    except ImportError:
        print("frappe is required; run inside a Frappe bench environment", file=sys.stderr)
        return 2
    if args.site:
        frappe.init(site=args.site)
        frappe.connect()
    try:
        result = seed(
            args.sites,
            args.devices_per_site,
            args.employees,
            args.events,
            args.seed,
            args.i_know_this_is_a_test_site,
        )
    except SystemExit as error:
        print(error, file=sys.stderr)
        return 2
    finally:
        if args.site:
            frappe.destroy()
    print(f"added {result['added']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
