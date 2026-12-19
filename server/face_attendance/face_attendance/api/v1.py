import base64
import hashlib
import json
import math
import secrets
import struct
import time
import uuid
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import frappe
import numpy as np
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from frappe import _
from frappe.utils import add_to_date, get_system_timezone, now_datetime, today

from face_attendance import embedding_cache as embedding_cache_helpers
from face_attendance import flash_fields as flash_fields_helpers
from face_attendance import flash_flags as flash_flags_helpers
from face_attendance import ingest as ingest_helpers
from face_attendance import recognition as recognition_helpers
from face_attendance import roster as roster_helpers
from face_attendance.embedding_index import EmbeddingIndex

MAX_BATCH_SIZE = 100
MAXIMUM_ENROLLMENT_PHOTOS = 10
DUPLICATE_SIMILARITY_THRESHOLD = 0.72
AUTHORIZATION_LEASE_SECONDS = 7 * 24 * 60 * 60
REQUIRED_EVENT_FIELDS = {
    "event_id",
    "device_sequence",
    "person_id",
    "device_id",
    "branch_id",
    "gate_id",
    "assignment_version",
    "event_type",
    "captured_at",
    "boot_id",
    "timestamp_confidence",
    "match_score",
    "liveness_score",
    "model_version",
    "template_version",
    "roster_version",
}
BIOMETRIC_MODEL_VERSION = "intel-face-reidentification-retail-0095-onnx-v1"
BIOMETRIC_EMBEDDING_DIMENSIONS = 256


@frappe.whitelist(methods=["POST"])
def create_provisioning_token(device_id, validity_minutes=15):
    frappe.only_for("System Manager")
    validity_minutes = int(validity_minutes)
    if not 1 <= validity_minutes <= 60:
        frappe.throw(_("Validity must be between 1 and 60 minutes"))
    device = frappe.get_doc("Attendance Device", device_id)
    token = secrets.token_urlsafe(32)
    frappe.get_doc({
        "doctype": "Device Provisioning Token",
        "device": device.name,
        "token_hash": _token_hash(token),
        "expires_at": add_to_date(now_datetime(), minutes=validity_minutes),
        "issued_by": frappe.session.user,
    }).insert()
    return {"activation_token": token, "expires_in_seconds": validity_minutes * 60}






def _require_consent(consent_confirmed):
    if str(consent_confirmed).lower() not in {"1", "true", "yes"}:
        frappe.throw(_("Employee consent must be confirmed before enrollment"))


def _load_vision():
    try:
        from face_attendance import vision
    except ImportError:
        frappe.throw(_("Photo enrollment requires the opencv-python-headless package on the server"))
    return vision


def _parse_base64_images(images):
    if images is None:
        return []
    if isinstance(images, str):
        try:
            images = json.loads(images)
        except ValueError:
            images = [images]
    if not isinstance(images, list | tuple):
        frappe.throw(_("images must be a list of base64 photographs"))
    cleaned = []
    for value in images:
        value = str(value).strip()
        if value.startswith("data:") and "," in value:
            value = value.split(",", 1)[1]
        if value:
            cleaned.append(value)
    return cleaned


def _collect_images(files, images):
    collected = []
    for name in _parse_file_names(files):
        if not frappe.db.exists("File", name):
            frappe.throw(_("Uploaded file {0} was not found").format(name))
        collected.append(frappe.get_doc("File", name).get_content())
    for index, encoded in enumerate(_parse_base64_images(images)):
        try:
            collected.append(base64.b64decode(encoded, validate=True))
        except (TypeError, ValueError):
            frappe.throw(_("Photo {0} could not be decoded").format(index + 1))
    return collected


def _parse_branches(branches, branch_id):
    raw = []
    if branches is not None:
        if isinstance(branches, str):
            try:
                branches = json.loads(branches)
            except ValueError:
                branches = branches.split(",")
        if isinstance(branches, (list | tuple)):
            for item in branches:
                value = item.get("branch") if isinstance(item, dict) else item
                raw.append(str(value).strip() if value else "")
        else:
            raw.append(str(branches).strip())
    if branch_id:
        raw.append(str(branch_id).strip())
    unique = []
    for value in raw:
        if value and value not in unique:
            unique.append(value)
    return unique


def _ensure_branch(name):
    name = (name or "").strip()
    if not name:
        return None
    if not frappe.db.exists("Branch", name):
        frappe.get_doc({"doctype": "Branch", "branch": name}).insert(ignore_permissions=True)
    return name


def _profile_picture_images(employee_doc):
    if not employee_doc.image:
        frappe.throw(_("Employee has no profile picture"))
    file_name = frappe.db.get_value("File", {"file_url": employee_doc.image}, "name")
    if not file_name:
        frappe.throw(_("Profile picture file was not found"))
    return [frappe.get_doc("File", file_name).get_content()]


def _duplicate_settings():
    threshold = frappe.db.get_single_value(
        "Face Attendance Settings", "duplicate_similarity_threshold"
    )
    floor = frappe.db.get_single_value("Face Attendance Settings", "duplicate_review_floor")
    return (
        float(threshold) if threshold is not None else DUPLICATE_SIMILARITY_THRESHOLD,
        float(floor) if floor is not None else 0.60,
    )


def _register_face(employee_doc, images, branches):
    vision = _load_vision()
    if not employee_doc.biometric_person_id:
        frappe.throw(_("Employee must have a Biometric Person ID"))
    if not images:
        frappe.throw(_("Provide at least one photograph"))
    if len(images) > MAXIMUM_ENROLLMENT_PHOTOS:
        frappe.throw(_("Provide at most {0} photographs").format(MAXIMUM_ENROLLMENT_PHOTOS))

    result = vision.build_template(images)
    probe = np.asarray(vision.decode_embedding(result["embedding"]), dtype=np.float32)
    threshold, review_floor = _duplicate_settings()
    allowed = [branch for branch in (_ensure_branch(name) for name in branches) if branch]

    possible_duplicate = None
    with embedding_cache_helpers.enrollment_lock() as acquired:
        if not acquired:
            frappe.throw(_("Enrollment is busy. Please try again in a moment."))
        index = embedding_cache_helpers.get_index(vision.MODEL_VERSION)
        decision = embedding_cache_helpers.decide_duplicate(
            index,
            probe,
            threshold,
            review_floor,
            exclude_id=employee_doc.name,
        )
        if decision["status"] == "block":
            frappe.throw(
                _("Face appears to be enrolled already for employee {0} (similarity {1})").format(
                    decision["closest_employee"], decision["score"]
                )
            )
        if decision["status"] == "review":
            possible_duplicate = decision
            frappe.logger("face_attendance").warning(
                "Possible duplicate enrollment for %s: closest %s score %.3f",
                employee_doc.name,
                decision["closest_employee"],
                decision["score"],
            )

        existing = frappe.db.get_value(
            "Biometric Template",
            {"employee": employee_doc.name, "model_version": vision.MODEL_VERSION},
            "name",
        )
        template = frappe.get_doc("Biometric Template", existing) if existing else frappe.new_doc(
            "Biometric Template"
        )
        template.employee = employee_doc.name
        template.enabled = 1
        template.branch_id = ""
        template.model_version = vision.MODEL_VERSION
        template.template_version = result["template_version"]
        template.embedding = result["embedding"]
        template.consent_recorded_at = now_datetime()
        template.all_branches = 0
        template.set("allowed_branches", [])
        for branch in allowed:
            template.append("allowed_branches", {"branch": branch})
        template.save(ignore_permissions=True)

    device_count = 0
    if allowed:
        device_count = frappe.db.count(
            "Attendance Device", {"enabled": 1, "branch_id": ["in", allowed]}
        )
    response = {
        "employee": employee_doc.name,
        "employee_name": employee_doc.employee_name,
        "model_version": vision.MODEL_VERSION,
        "template_version": result["template_version"],
        "samples": result["samples"],
        "branches": allowed,
        "device_count": device_count,
    }
    if possible_duplicate:
        response["possible_duplicate"] = possible_duplicate
    return response


@frappe.whitelist(methods=["POST"])
def register_face_from_photo(
    employee,
    files=None,
    images=None,
    branches=None,
    branch_id=None,
    consent_confirmed=False,
):
    """Create or replace an employee template from uploaded photographs."""
    frappe.only_for(["System Manager", "HR Manager"])
    _require_consent(consent_confirmed)
    employee_doc = frappe.get_doc("Employee", employee)
    return _register_face(
        employee_doc,
        _collect_images(files, images),
        _parse_branches(branches, branch_id),
    )


@frappe.whitelist(methods=["POST"])
def register_face_from_profile_picture(
    employee, branches=None, branch_id=None, consent_confirmed=False
):
    """Create or replace an employee template from the Employee profile picture."""
    frappe.only_for(["System Manager", "HR Manager"])
    _require_consent(consent_confirmed)
    employee_doc = frappe.get_doc("Employee", employee)
    return _register_face(
        employee_doc,
        _profile_picture_images(employee_doc),
        _parse_branches(branches, branch_id),
    )


@frappe.whitelist(methods=["POST"])
def register_my_face_from_photo(files=None, images=None, consent_confirmed=False):
    """Portal self-registration for the signed-in employee."""
    user = frappe.session.user
    if not user or user == "Guest":
        frappe.throw(_("Sign in to register your face"), frappe.AuthenticationError)
    if not frappe.db.get_single_value("Face Attendance Settings", "allow_self_registration"):
        frappe.throw(_("Self-registration is disabled. Contact your HR team."))
    _require_consent(consent_confirmed)
    employee = frappe.db.get_value("Employee", {"user_id": user, "status": "Active"}, "name")
    if not employee:
        frappe.throw(_("No active employee is linked to your account"))
    employee_doc = frappe.get_doc("Employee", employee)
    return _register_face(employee_doc, _collect_images(files, images), [])


@frappe.whitelist()
def my_face_status():
    user = frappe.session.user
    if not user or user == "Guest":
        return {"signed_in": False, "self_registration_enabled": False}
    employee = frappe.db.get_value(
        "Employee",
        {"user_id": user, "status": ["in", ["Active", "Inactive"]]},
        ["name", "employee_name", "status", "face_attendance_pending_approval"],
        as_dict=True,
    )
    name = employee.name if employee else None
    return {
        "signed_in": True,
        "employee": name,
        "employee_name": employee.employee_name if employee else None,
        "employee_status": employee.status if employee else None,
        "pending_approval": bool(employee and employee.face_attendance_pending_approval),
        "registered": bool(
            name and frappe.db.exists("Biometric Template", {"employee": name, "enabled": 1})
        ),
        "self_registration_enabled": bool(
            frappe.db.get_single_value("Face Attendance Settings", "allow_self_registration")
        ),
    }


@frappe.whitelist(allow_guest=True, methods=["POST"])
def activate_device():
    payload = _parse_json_body(frappe.request.get_data(cache=True))
    token = str(payload.get("activation_token") or "")
    public_key = str(payload.get("public_key") or "")
    if not token or not public_key:
        frappe.throw(_("activation_token and public_key are required"))
    _validate_public_key(public_key)

    rows = frappe.db.sql(
        """select name from `tabDevice Provisioning Token`
        where token_hash = %s and used_at is null limit 1 for update""",
        (_token_hash(token),),
    )
    if not rows:
        frappe.throw(_("Invalid or already used activation token"), frappe.AuthenticationError)
    token_doc = frappe.get_doc("Device Provisioning Token", rows[0][0])
    if token_doc.expires_at < now_datetime():
        frappe.throw(_("Activation token has expired"), frappe.AuthenticationError)

    device = frappe.get_doc("Attendance Device", token_doc.device)
    if not device.enabled:
        frappe.throw(_("Device is disabled"), frappe.PermissionError)
    user = frappe.get_doc("User", device.device_user)
    api_key = secrets.token_hex(8)
    api_secret = secrets.token_urlsafe(24)
    user.api_key = api_key
    user.api_secret = api_secret
    user.save(ignore_permissions=True)
    device.db_set("public_key", public_key, update_modified=True)
    token_doc.db_set("used_at", now_datetime(), update_modified=False)

    return {
        "api_key": api_key,
        "api_secret": api_secret,
        "device_id": device.device_id,
        "branch_id": device.branch_id,
        "gate_id": device.gate_id,
        "direction_mode": device.direction_mode,
        "assignment_version": device.assignment_version,
        "recognition_config": _recognition_config_for_branch(device.branch_id),
        **_flash_config_fields(device),
        **_lease(),
    }


@frappe.whitelist(methods=["POST"])
def sync_state():
    raw_body = frappe.request.get_data(cache=True)
    payload = _parse_payload(raw_body)
    device = _authenticated_device(payload.get("device_id"))
    _verify_signature(
        device.public_key,
        raw_body,
        frappe.get_request_header("X-Device-Signature"),
        device.name,
    )
    _touch_device(device, payload)
    return {
        "device_id": device.device_id,
        "branch_id": device.branch_id,
        "gate_id": device.gate_id,
        "direction_mode": device.direction_mode,
        "assignment_version": device.assignment_version,
        "recognition_config": _recognition_config_for_branch(device.branch_id),
        **_flash_config_fields(device),
        **_lease(),
    }


def _flash_config_fields(device):
    enabled = frappe.db.get_single_value("Face Attendance Settings", "flash_mode_enabled")
    config_value = frappe.db.get_single_value("Face Attendance Settings", "flash_config")
    device_mode = device.get("flash_mode") if device.get("flash_mode") is not None else "Off"
    return flash_flags_helpers.sync_flash_payload(enabled, device_mode, config_value)


def _visible_roster_count(branch):
    return frappe.db.sql(
        """select count(*)
           from `tabBiometric Template` bt
           inner join `tabEmployee` e on e.name = bt.employee
           where bt.enabled = 1 and bt.model_version = %(model_version)s
             and coalesce(e.biometric_person_id, '') != ''
             and (
                   coalesce(bt.all_branches, 0) = 1
                   or exists (
                       select 1 from `tabAllowed Branch` ab
                       where ab.parent = bt.name and ab.branch = %(branch)s
                   )
             )""",
        {"model_version": BIOMETRIC_MODEL_VERSION, "branch": branch},
    )[0][0]


def _recognition_config_for_branch(branch):
    roster_size = _visible_roster_count(branch)
    bands = []
    try:
        settings = frappe.get_single("Face Attendance Settings")
        for row in settings.get("recognition_bands") or []:
            bands.append(
                {
                    "max_roster": row.get("max_roster"),
                    "threshold": row.get("threshold"),
                    "margin": row.get("margin"),
                    "liveness": row.get("liveness"),
                }
            )
    except Exception:
        bands = []
    return recognition_helpers.config_for_roster_size(roster_size, bands)


@frappe.whitelist(methods=["POST"])
def sync_roster():
    raw_body = frappe.request.get_data(cache=True)
    payload = _parse_payload(raw_body)
    device = _authenticated_device(payload.get("device_id"))
    _verify_signature(
        device.public_key,
        raw_body,
        frappe.get_request_header("X-Device-Signature"),
        device.name,
    )
    branch = device.branch_id
    branch_version, global_version = _roster_versions(branch)
    server_version = roster_helpers.combine_version(branch_version, global_version)
    v2 = (
        bool(payload.get("supports_delta"))
        or payload.get("roster_mode") == "v2"
        or payload.get("cursor") is not None
    )
    kiosk_version = payload.get("roster_version")

    if v2 and payload.get("cursor") is not None:
        mode = "full"
    else:
        branch_floor = _roster_log_floor(branch, branch_version)
        global_floor = _roster_log_floor(roster_helpers.GLOBAL_BRANCH, global_version)
        mode, server_version = roster_helpers.select_roster_mode(
            kiosk_version,
            branch_version,
            global_version,
            branch_floor,
            global_floor,
        )

    if mode == "unchanged":
        response = {
            "changed": False,
            "mode": "unchanged",
            "roster_version": server_version,
            "model_version": BIOMETRIC_MODEL_VERSION,
            **_lease(),
        }
        _touch_device(device, payload)
        return response

    warning = _roster_cap_warning(branch)
    if not v2:
        # Old kiosk app versions: single full response capped at max_roster_size.
        rows = _roster_rows(branch, cursor=None, limit=_roster_max_size())
        response = {
            "changed": True,
            "roster_version": server_version,
            "model_version": BIOMETRIC_MODEL_VERSION,
            "templates": [_roster_template(row) for row in rows],
            **_lease(),
        }
        if warning:
            response["warning"] = warning
        _touch_device(device, payload)
        return response

    if mode == "delta":
        response = _roster_delta_response(
            branch,
            kiosk_version,
            server_version,
            payload.get("cursor"),
        )
        if warning:
            response["warning"] = warning
        _touch_device(device, payload)
        return response

    page_size = roster_helpers.clamp_page_size(payload.get("page_size"))
    cursor = payload.get("cursor")
    rows = _roster_rows(branch, cursor=cursor, limit=page_size + 1)
    page, next_cursor = roster_helpers.page_slice(rows, page_size)
    response = {
        "changed": True,
        "mode": "full",
        "roster_version": server_version,
        "model_version": BIOMETRIC_MODEL_VERSION,
        "templates": [_roster_template(row) for row in page],
        "next_cursor": next_cursor,
        "page_size": page_size,
        **_lease(),
    }
    if warning:
        response["warning"] = warning
    _touch_device(device, payload)
    return response


def _roster_max_size():
    value = frappe.db.get_single_value("Face Attendance Settings", "max_roster_size")
    try:
        return max(1, int(value or 5000))
    except (TypeError, ValueError):
        return 5000


def _roster_cap_warning(branch):
    count = frappe.db.sql(
        """select count(*)
           from `tabBiometric Template` bt
           inner join `tabEmployee` e on e.name = bt.employee
           where bt.enabled = 1 and bt.model_version = %(model_version)s
             and coalesce(e.biometric_person_id, '') != ''
             and (
                   coalesce(bt.all_branches, 0) = 1
                   or exists (
                       select 1 from `tabAllowed Branch` ab
                       where ab.parent = bt.name and ab.branch = %(branch)s
                   )
             )""",
        {"model_version": BIOMETRIC_MODEL_VERSION, "branch": branch},
    )[0][0]
    cap = _roster_max_size()
    if count > cap:
        return f"roster size {count} exceeds max_roster_size {cap}"
    return None


def _roster_versions(branch):
    rows = frappe.db.sql(
        """select branch, version from `tabRoster Version`
           where branch in (%s, %s)""",
        (branch, roster_helpers.GLOBAL_BRANCH),
        as_dict=True,
    )
    found = {row.branch: int(row.version or 0) for row in rows}
    return found.get(branch, 0), found.get(roster_helpers.GLOBAL_BRANCH, 0)


def _roster_log_floor(branch, current_version):
    cutoff = now_datetime() - timedelta(days=roster_helpers.LOG_RETENTION_DAYS)
    minimum = frappe.db.sql(
        """select min(version) from `tabRoster Change`
           where branch = %s and creation >= %s""",
        (branch, cutoff),
    )[0][0]
    if minimum is None:
        return int(current_version or 0)
    return max(0, int(minimum) - 1)


def _roster_rows(branch, cursor=None, person_ids=None, limit=500):
    conditions = [
        "bt.enabled = 1",
        "bt.model_version = %(model_version)s",
        "coalesce(e.biometric_person_id, '') != ''",
        """(coalesce(bt.all_branches, 0) = 1
            or exists (
                select 1 from `tabAllowed Branch` ab
                where ab.parent = bt.name and ab.branch = %(branch)s
            ))""",
    ]
    params = {"model_version": BIOMETRIC_MODEL_VERSION, "branch": branch}
    if cursor:
        conditions.append("bt.name > %(cursor)s")
        params["cursor"] = cursor
    if person_ids is not None:
        if not person_ids:
            return []
        placeholders = ", ".join(f"%(person_{index})s" for index in range(len(person_ids)))
        conditions.append(f"e.biometric_person_id in ({placeholders})")
        for index, person_id in enumerate(person_ids):
            params[f"person_{index}"] = person_id
    where = " and ".join(conditions)
    return frappe.db.sql(
        f"""select bt.name, bt.modified, bt.template_version, bt.embedding,
                   e.biometric_person_id, e.employee_name
            from `tabBiometric Template` bt
            inner join `tabEmployee` e on e.name = bt.employee
            where {where}
            order by bt.name asc
            limit {int(limit)}""",
        params,
        as_dict=True,
    )


def _roster_template(row):
    return {
        "person_id": row.biometric_person_id,
        "display_name": row.employee_name,
        "template_version": row.template_version,
        "embedding": row.embedding,
    }


def _roster_delta_response(branch, kiosk_version, server_version, cursor):
    parsed = roster_helpers.parse_version(kiosk_version) or (0, 0)
    kiosk_branch, kiosk_global = parsed
    cutoff = now_datetime() - timedelta(days=roster_helpers.LOG_RETENTION_DAYS)
    changes = frappe.db.sql(
        """select person_id, action, version, branch, creation from `tabRoster Change`
           where creation >= %s
             and (
                 (branch = %s and version > %s)
                 or (branch = %s and version > %s)
             )
           order by version asc, creation asc""",
        (
            cutoff,
            branch,
            kiosk_branch,
            roster_helpers.GLOBAL_BRANCH,
            kiosk_global,
        ),
        as_dict=True,
    )
    actions = roster_helpers.latest_actions(changes)
    removed = sorted(person for person, action in actions.items() if action == "Remove")
    upsert_ids = sorted(person for person, action in actions.items() if action != "Remove")
    upsert_rows = _roster_rows(branch, person_ids=upsert_ids, limit=max(1, len(upsert_ids)))
    found = {row.biometric_person_id for row in upsert_rows}
    removed = sorted(set(removed) | (set(upsert_ids) - found))
    return {
        "changed": True,
        "mode": "delta",
        "roster_version": server_version,
        "model_version": BIOMETRIC_MODEL_VERSION,
        "added_or_changed": [_roster_template(row) for row in upsert_rows],
        "removed": removed,
        "next_cursor": cursor,
        **_lease(),
    }






@frappe.whitelist(methods=["POST"])
def submit_self_registration():
    """Kiosk side self-registration of an unknown person for HR approval."""
    raw_body = frappe.request.get_data(cache=True)
    payload = _parse_payload(raw_body)
    device = _authenticated_device(payload.get("device_id"))
    _verify_signature(
        device.public_key,
        raw_body,
        frappe.get_request_header("X-Device-Signature"),
        device.name,
    )

    full_name = str(payload.get("full_name") or "").strip()
    if not 2 <= len(full_name) <= 140:
        frappe.throw(_("A name between 2 and 140 characters is required"))
    if str(payload.get("consent_confirmed")).lower() not in {"1", "true", "yes"}:
        frappe.throw(_("Consent is required before registration"))
    if payload.get("model_version") != BIOMETRIC_MODEL_VERSION:
        frappe.throw(_("Registration model version is not supported"))

    embedding, raw_embedding, values = _validated_embedding(payload.get("embedding"))
    captured_at = (
        _captured_at(payload["captured_at"]) if payload.get("captured_at") else now_datetime()
    )
    probe = np.asarray(values, dtype=np.float32)
    threshold, review_floor = _duplicate_settings()

    with embedding_cache_helpers.enrollment_lock() as acquired:
        if not acquired:
            frappe.throw(_("Enrollment is busy. Please try again in a moment."))
        index = embedding_cache_helpers.get_index(BIOMETRIC_MODEL_VERSION)
        decision = embedding_cache_helpers.decide_duplicate(
            index, probe, threshold, review_floor
        )
        if decision["status"] == "block":
            return {
                "status": "already_enrolled",
                "employee": decision["closest_employee"],
                "employee_name": frappe.db.get_value(
                    "Employee", decision["closest_employee"], "employee_name"
                ),
            }

        pending_count = frappe.db.count("Face Attendance Registration", {"status": "Pending"})
        if pending_count > 2000:
            return {"status": "already_pending"}
        pending_rows = frappe.get_all(
            "Face Attendance Registration",
            filters={"status": "Pending"},
            fields=["name", "full_name", "embedding"],
            limit_page_length=2000,
        )
        pending_index = EmbeddingIndex.build(
            [
                {"id": row.name, "embedding": row.embedding}
                for row in pending_rows
                if row.embedding
            ]
        )
        pending_decision = embedding_cache_helpers.decide_duplicate(
            pending_index, probe, threshold, review_floor
        )
        if pending_decision["status"] == "block":
            names = {row.name: row.full_name for row in pending_rows}
            return {
                "status": "pending_approval",
                "registration": pending_decision["closest_employee"],
                "employee_name": names.get(pending_decision["closest_employee"]),
            }

        registration = frappe.get_doc({
            "doctype": "Face Attendance Registration",
            "full_name": full_name,
            "phone": str(payload.get("phone") or "").strip()[:40],
            "status": "Pending",
            "requested_direction": "OUT" if str(payload.get("direction")).upper() == "OUT" else "IN",
            "captured_at": captured_at,
            "device": device.name,
            "branch_id": device.branch_id,
            "gate_id": device.gate_id,
            "consent_recorded_at": now_datetime(),
            "model_version": BIOMETRIC_MODEL_VERSION,
            "template_version": hashlib.sha256(raw_embedding).hexdigest()[:16],
            "sample_count": int(payload.get("sample_count") or 0),
            "embedding": embedding,
        }).insert(ignore_permissions=True)
        temporary_employee = _create_temporary_employee(registration)
        if temporary_employee:
            registration.db_set("employee", temporary_employee)
    _touch_device(device, payload)
    return {
        "status": "pending_approval",
        "registration": registration.name,
        "employee": temporary_employee,
    }


@frappe.whitelist(methods=["POST"])
def approve_registration(
    name,
    employee=None,
    company=None,
    gender=None,
    date_of_birth=None,
    date_of_joining=None,
    biometric_person_id=None,
):
    """Turn a pending kiosk registration into an employee with a face template."""
    frappe.only_for(["System Manager", "HR Manager"])
    registration = frappe.get_doc("Face Attendance Registration", name)
    if registration.status != "Pending":
        frappe.throw(_("This registration has already been reviewed"))

    if employee:
        employee_doc = frappe.get_doc("Employee", employee)
    elif registration.employee and frappe.db.exists("Employee", registration.employee):
        employee_doc = frappe.get_doc("Employee", registration.employee)
    else:
        employee_doc = frappe.new_doc("Employee")
        employee_doc.first_name = registration.full_name
        employee_doc.employee_name = registration.full_name
        employee_doc.status = "Inactive"
    _finalize_employee(
        employee_doc,
        registration,
        company,
        gender,
        date_of_birth,
        date_of_joining,
        biometric_person_id,
    )

    existing = frappe.db.get_value(
        "Biometric Template",
        {"employee": employee_doc.name, "model_version": registration.model_version},
        "name",
    )
    template = frappe.get_doc("Biometric Template", existing) if existing else frappe.new_doc(
        "Biometric Template"
    )
    template.employee = employee_doc.name
    template.enabled = 1
    template.branch_id = ""
    template.model_version = registration.model_version
    template.template_version = registration.template_version
    template.embedding = registration.embedding
    template.consent_recorded_at = registration.consent_recorded_at or now_datetime()
    template.all_branches = 0
    template.set("allowed_branches", [])
    if registration.branch_id:
        template.append("allowed_branches", {"branch": registration.branch_id})
    template.save(ignore_permissions=True)

    if _managed_attendance() and registration.captured_at:
        frappe.get_doc({
            "doctype": "Employee Checkin",
            "employee": employee_doc.name,
            "time": registration.captured_at,
            "log_type": registration.requested_direction or "IN",
            "device_id": registration.device,
        }).insert(ignore_permissions=True)

    registration.db_set("status", "Approved")
    registration.db_set("employee", employee_doc.name)
    registration.db_set("reviewed_by", frappe.session.user)
    registration.db_set("reviewed_at", now_datetime())
    return {
        "status": "Approved",
        "employee": employee_doc.name,
        "employee_name": employee_doc.employee_name,
    }


@frappe.whitelist(methods=["POST"])
def reject_registration(name, reason=None):
    frappe.only_for(["System Manager", "HR Manager"])
    registration = frappe.get_doc("Face Attendance Registration", name)
    if registration.status != "Pending":
        frappe.throw(_("This registration has already been reviewed"))
    _discard_temporary_employee(registration)
    registration.db_set("status", "Rejected")
    registration.db_set("rejection_reason", (reason or "").strip())
    registration.db_set("reviewed_by", frappe.session.user)
    registration.db_set("reviewed_at", now_datetime())
    return {"status": "Rejected"}


@frappe.whitelist()
def pending_registrations():
    """Pending kiosk self-registrations for the HR portal."""
    frappe.only_for(["System Manager", "HR Manager"])
    return frappe.get_all(
        "Face Attendance Registration",
        filters={"status": "Pending"},
        fields=[
            "name",
            "full_name",
            "phone",
            "captured_at",
            "device",
            "branch_id",
            "employee",
            "creation",
        ],
        order_by="creation asc",
        limit_page_length=200,
    )


def _default_company():
    return (
        frappe.defaults.get_global_default("company")
        or frappe.db.get_value("Company", {}, "name")
    )


def _create_temporary_employee(registration):
    """Create an inactive placeholder employee so the person is visible pending approval."""
    company = _default_company()
    if not company:
        return None
    existing = frappe.db.get_value("Employee", {"biometric_person_id": registration.name}, "name")
    if existing:
        return existing
    employee = frappe.get_doc({
        "doctype": "Employee",
        "first_name": registration.full_name,
        "employee_name": registration.full_name,
        "gender": "Prefer not to say",
        "date_of_birth": "1990-01-01",
        "date_of_joining": today(),
        "status": "Inactive",
        "company": company,
        "cell_number": registration.phone or None,
        "biometric_person_id": registration.name,
        "face_attendance_pending_approval": 1,
        "face_attendance_registration": registration.name,
    }).insert(ignore_permissions=True)
    return employee.name


def _finalize_employee(
    employee_doc,
    registration,
    company,
    gender,
    date_of_birth,
    date_of_joining,
    biometric_person_id,
):
    resolved_company = company or employee_doc.get("company") or _default_company()
    if not resolved_company:
        frappe.throw(_("Set a default Company before approving registrations"))
    person_id = (
        (biometric_person_id or "").strip()
        or employee_doc.get("biometric_person_id")
        or registration.name
    )
    conflict = frappe.db.get_value(
        "Employee",
        {"biometric_person_id": person_id, "name": ["!=", employee_doc.name or ""]},
        "name",
    )
    if conflict:
        frappe.throw(_("Biometric Person ID {0} is already in use").format(person_id))

    employee_doc.first_name = employee_doc.get("first_name") or registration.full_name
    employee_doc.employee_name = registration.full_name
    employee_doc.gender = gender or employee_doc.get("gender") or "Prefer not to say"
    employee_doc.date_of_birth = date_of_birth or employee_doc.get("date_of_birth") or "1990-01-01"
    employee_doc.date_of_joining = date_of_joining or employee_doc.get("date_of_joining") or today()
    employee_doc.status = "Active"
    employee_doc.company = resolved_company
    employee_doc.biometric_person_id = person_id
    employee_doc.cell_number = employee_doc.get("cell_number") or registration.phone or None
    employee_doc.face_attendance_pending_approval = 0
    employee_doc.face_attendance_registration = registration.name
    employee_doc.save(ignore_permissions=True)
    return employee_doc


def _discard_temporary_employee(registration):
    employee = registration.employee
    if not employee or not frappe.db.exists("Employee", employee):
        return
    if not frappe.db.get_value("Employee", employee, "face_attendance_pending_approval"):
        return
    registration.db_set("employee", "")
    frappe.delete_doc("Employee", employee, ignore_permissions=True, force=True)


@frappe.whitelist(methods=["POST"])
def submit_events():
    raw_body = frappe.request.get_data(cache=True)
    payload = _parse_payload(raw_body)
    device = _authenticated_device(payload.get("device_id"))
    _verify_signature(
        device.public_key,
        raw_body,
        frappe.get_request_header("X-Device-Signature"),
        device.name,
    )

    events = payload.get("events")
    if not isinstance(events, list) or not 1 <= len(events) <= MAX_BATCH_SIZE:
        frappe.throw(_("events must contain between 1 and {0} items").format(MAX_BATCH_SIZE))

    # Serialise concurrent uploads from one device to avoid duplicate sequences.
    frappe.db.sql(
        "select name from `tabAttendance Device` where name = %s for update",
        (device.name,),
    )
    valid_dicts = [event for event in events if isinstance(event, dict)]
    existing_hashes = _existing_payload_hashes(valid_dicts)
    person_ids = sorted(
        {str(event.get("person_id")) for event in valid_dicts if event.get("person_id")}
    )
    employees = _employee_map(person_ids)
    requested_sequences = sorted(
        {
            _maybe_int(event.get("device_sequence"))
            for event in valid_dicts
            if _maybe_int(event.get("device_sequence")) is not None
        }
    )
    used_sequences = _used_sequences(device.name, requested_sequences)
    classified = ingest_helpers.classify_events(events, device, existing_hashes, used_sequences)

    now = now_datetime()
    results = []
    event_rows = []
    event_fields = [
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
        "captured_at_elapsed_ms",
        "timezone_offset_minutes",
        "timestamp_confidence",
        "match_score",
        "liveness_score",
        "model_version",
        "template_version",
        "roster_version",
        "runner_up_score",
        "margin",
        "capture_mode",
        "capture_group_id",
        "group_size",
        "track_age_ms",
        "frames_used",
        "escalated",
        "direction_source",
        "shadow_decision",
        "disposition",
        "disposition_reason",
        "creation",
        "modified",
        "owner",
        "modified_by",
        "docstatus",
        "idx",
    ]
    accepted_event_ids = []
    rejected_sequences = []

    def record_rejected(event, event_id, reason):
        results.append({"event_id": event_id, "status": "rejected", "reason": reason})
        if ingest_helpers.should_record_rejected_sequence(reason) and isinstance(event, dict):
            sequence = _maybe_int(event.get("device_sequence"))
            if sequence is not None and sequence > 0:
                rejected_sequences.append((device.name, sequence, reason))

    for event, action, reason in classified:
        event_id = (
            str(event.get("event_id"))
            if isinstance(event, dict) and event.get("event_id")
            else None
        )
        if action == "rejected":
            record_rejected(event, event_id, reason)
            continue
        if action == "duplicate":
            results.append({"event_id": event_id, "status": "duplicate"})
            continue

        employee = employees.get(str(event.get("person_id")))
        if not employee:
            record_rejected(event, event_id, "unknown_person")
            continue
        try:
            captured_at = _captured_at(event["captured_at"])
        except (TypeError, ValueError):
            record_rejected(event, event_id, "bad_timestamp")
            continue
        disposition, disposition_reason = _disposition(device, event, captured_at)
        payload_hash = hashlib.sha256(
            json.dumps(event, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        flash = flash_fields_helpers.sanitize_flash_fields(event)
        event_rows.append(
            (
                event_id,
                event_id,
                payload_hash,
                device.name,
                int(event["device_sequence"]),
                employee,
                event["branch_id"],
                event["gate_id"],
                str(event["assignment_version"]),
                event["event_type"],
                captured_at,
                event["captured_at"],
                now,
                event["boot_id"],
                event.get("captured_at_elapsed_ms"),
                event.get("timezone_offset_minutes"),
                event["timestamp_confidence"],
                float(event["match_score"]),
                float(event["liveness_score"]),
                event["model_version"],
                event["template_version"],
                event["roster_version"],
                _optional_float(event.get("runner_up_score")),
                _non_negative_float(event.get("margin")),
                flash["capture_mode"],
                flash["capture_group_id"],
                flash["group_size"],
                flash["track_age_ms"],
                flash["frames_used"],
                1 if flash["escalated"] else 0,
                flash["direction_source"],
                flash["shadow_decision"],
                disposition,
                disposition_reason,
                now,
                now,
                frappe.session.user,
                frappe.session.user,
                0,
                0,
            )
        )
        if disposition == "Accepted":
            accepted_event_ids.append(event_id)
            results.append({"event_id": event_id, "status": "accepted", "reason": None})
        else:
            results.append(
                {
                    "event_id": event_id,
                    "status": "quarantined",
                    "reason": disposition_reason,
                }
            )

    if event_rows:
        _bulk_insert_events(event_fields, event_rows)
    if rejected_sequences:
        _insert_rejected_sequences(rejected_sequences, now)
    if accepted_event_ids:
        frappe.enqueue(
            "face_attendance.ingest.process_followups",
            event_ids=accepted_event_ids,
            queue="default",
            enqueue_after_commit=True,
        )
    _advance_contiguous_sequence(device)
    _touch_device(device, payload)
    return {"results": results, **_lease()}


def _maybe_int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _optional_float(value):
    if value is None or value == "":
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if math.isfinite(parsed) else None


def _non_negative_float(value):
    parsed = _optional_float(value)
    if parsed is None:
        return None
    return max(0.0, parsed)


def _existing_payload_hashes(events):
    ids = [str(event.get("event_id")) for event in events if event.get("event_id")]
    if not ids:
        return {}
    placeholders = ", ".join(["%s"] * len(ids))
    stored = {
        row.name: row.payload_hash
        for row in frappe.db.sql(
            f"""select name, payload_hash from `tabFace Attendance Event`
                where name in ({placeholders})""",
            tuple(ids),
            as_dict=True,
        )
    }
    hashes = {}
    for event in events:
        event_id = str(event.get("event_id")) if event.get("event_id") else None
        if event_id in stored:
            incoming = hashlib.sha256(
                json.dumps(event, sort_keys=True, separators=(",", ":")).encode()
            ).hexdigest()
            hashes[event_id] = stored[event_id] == incoming
    return hashes


def _employee_map(person_ids):
    if not person_ids:
        return {}
    placeholders = ", ".join(["%s"] * len(person_ids))
    rows = frappe.db.sql(
        f"""select name, biometric_person_id from `tabEmployee`
            where biometric_person_id in ({placeholders})""",
        tuple(person_ids),
        as_dict=True,
    )
    return {str(row.biometric_person_id): row.name for row in rows}


def _used_sequences(device_name, sequences):
    if not sequences:
        return set()
    placeholders = ", ".join(["%s"] * len(sequences))
    used = {
        int(row[0])
        for row in frappe.db.sql(
            f"""select device_sequence from `tabFace Attendance Event`
                where device = %s and device_sequence in ({placeholders})""",
            (device_name, *sequences),
        )
    }
    if frappe.db.table_exists("Rejected Sequence"):
        used |= {
            int(row[0])
            for row in frappe.db.sql(
                f"""select sequence from `tabRejected Sequence`
                    where device = %s and sequence in ({placeholders})""",
                (device_name, *sequences),
            )
        }
    return used


def _bulk_insert_events(fields, rows):
    try:
        frappe.db.bulk_insert(
            "Face Attendance Event", fields=fields, values=rows, ignore_duplicates=True
        )
    except TypeError:
        frappe.db.bulk_insert("Face Attendance Event", fields=fields, values=rows)


def _insert_rejected_sequences(entries, now):
    fields = [
        "name",
        "device",
        "sequence",
        "reason",
        "creation",
        "modified",
        "owner",
        "modified_by",
        "docstatus",
        "idx",
    ]
    rows = [
        (
            frappe.generate_hash(length=10),
            device_name,
            sequence,
            reason,
            now,
            now,
            "Administrator",
            "Administrator",
            0,
            0,
        )
        for device_name, sequence, reason in entries
    ]
    frappe.db.bulk_insert("Rejected Sequence", fields=fields, values=rows)


def _parse_payload(raw_body):
    payload = _parse_json_body(raw_body)
    if payload.get("schema_version") != 1:
        frappe.throw(_("Unsupported schema version"))
    return payload


def _parse_json_body(raw_body):
    try:
        payload = json.loads(raw_body)
    except (TypeError, ValueError):
        frappe.throw(_("Request body must be valid JSON"))
    if not isinstance(payload, dict):
        frappe.throw(_("Request body must be a JSON object"))
    return payload


def _token_hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


def _parse_file_names(files):
    if isinstance(files, str):
        try:
            files = json.loads(files)
        except ValueError:
            files = files.split(",")
    if not isinstance(files, list | tuple):
        frappe.throw(_("files must be a list of uploaded file names"))
    return [str(name).strip() for name in files if str(name).strip()]


def _validated_embedding(encoded):
    try:
        raw = base64.b64decode(str(encoded), validate=True)
        if len(raw) != BIOMETRIC_EMBEDDING_DIMENSIONS * 4:
            raise ValueError("unexpected embedding length")
        values = struct.unpack(f"<{BIOMETRIC_EMBEDDING_DIMENSIONS}f", raw)
    except (TypeError, ValueError, struct.error):
        frappe.throw(_("Embedding is invalid"))
    norm = math.sqrt(sum(value * value for value in values))
    if not all(math.isfinite(value) for value in values) or not 0.99 <= norm <= 1.01:
        frappe.throw(_("Embedding must be finite and L2-normalized"))
    return str(encoded), raw, values


def _lease():
    server_time = int(time.time() * 1000)
    return {
        "server_time_epoch_millis": server_time,
        "authorization_expires_at_epoch_millis": server_time + AUTHORIZATION_LEASE_SECONDS * 1000,
    }


def _validate_public_key(public_key_base64):
    try:
        public_key = serialization.load_der_public_key(base64.b64decode(public_key_base64, validate=True))
    except (TypeError, ValueError):
        frappe.throw(_("Invalid public key"))
    if not isinstance(public_key, ec.EllipticCurvePublicKey) or public_key.curve.name != "secp256r1":
        frappe.throw(_("Public key must use the P-256 elliptic curve"))


def _touch_device(device, payload=None):
    """Record a device heartbeat, including the reported app version."""
    device.db_set("last_sync_at", now_datetime(), update_modified=False)
    app_version = str((payload or {}).get("app_version") or "").strip()[:40]
    if app_version and device.get("app_version") != app_version:
        device.db_set("app_version", app_version, update_modified=False)


class _LightDevice:
    """Device snapshot loaded with one db.get_value instead of a full document."""

    def __init__(self, row):
        for field in (
            "name",
            "device_id",
            "enabled",
            "public_key",
            "branch_id",
            "gate_id",
            "assignment_version",
            "last_received_sequence",
            "app_version",
            "last_sync_at",
            "flash_mode",
        ):
            setattr(self, field, row.get(field))

    def get(self, field, default=None):
        return getattr(self, field, default) or default

    def db_set(self, field, value, update_modified=True):
        setattr(self, field, value)
        frappe.db.set_value(
            "Attendance Device",
            self.name,
            field,
            value,
            update_modified=update_modified,
        )


def _authenticated_device(device_id):
    if frappe.session.user == "Guest":
        frappe.throw(_("Authentication required"), frappe.AuthenticationError)
    name = frappe.db.get_value(
        "Attendance Device",
        {"device_id": device_id, "device_user": frappe.session.user},
        "name",
    )
    if not name:
        frappe.throw(_("Device identity does not match authenticated user"), frappe.PermissionError)
    row = frappe.db.get_value(
        "Attendance Device",
        name,
        [
            "name",
            "device_id",
            "enabled",
            "public_key",
            "branch_id",
            "gate_id",
            "assignment_version",
            "last_received_sequence",
            "app_version",
            "last_sync_at",
            "flash_mode",
        ],
        as_dict=True,
    )
    if not row or not row.get("enabled") or not row.get("public_key"):
        frappe.throw(_("Device is disabled or not activated"), frappe.PermissionError)
    return _LightDevice(row)


def _cache_get(key):
    cache = getattr(frappe, "cache", None)
    if cache is None:
        return None
    try:
        getter = getattr(cache, "get_value", None) or cache().get_value
        return getter(key)
    except Exception:
        return None


def _cache_set(key, value, expires_in_sec=60):
    cache = getattr(frappe, "cache", None)
    if cache is None:
        return
    try:
        setter = getattr(cache, "set_value", None) or cache().set_value
        setter(key, value, expires_in_sec=expires_in_sec)
    except Exception:
        pass


def _load_public_key(public_key_base64, device_name=None):
    digest = hashlib.sha256(str(public_key_base64).encode()).hexdigest()[:16]
    cache_key = f"face_attendance:pubkey:{device_name or 'unknown'}:{digest}"
    cached = _cache_get(cache_key)
    encoded = cached or public_key_base64
    public_key = serialization.load_der_public_key(base64.b64decode(encoded, validate=True))
    if cached is None:
        _cache_set(cache_key, encoded, 60)
    return public_key


def _verify_signature(public_key_base64, raw_body, signature_base64, device_name=None):
    if not signature_base64:
        frappe.throw(_("Device signature is required"), frappe.AuthenticationError)
    try:
        public_key = _load_public_key(public_key_base64, device_name)
        if not isinstance(public_key, ec.EllipticCurvePublicKey):
            raise ValueError("Unexpected key type")
        public_key.verify(
            base64.b64decode(signature_base64, validate=True),
            raw_body,
            ec.ECDSA(hashes.SHA256()),
        )
    except (InvalidSignature, TypeError, ValueError):
        frappe.throw(_("Invalid device signature"), frappe.AuthenticationError)


def _ingest_event(device, event):
    if not isinstance(event, dict) or REQUIRED_EVENT_FIELDS - event.keys():
        raise ValueError("Missing required event fields")
    event_id = str(event["event_id"])
    payload_hash = hashlib.sha256(
        json.dumps(event, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    existing = frappe.db.get_value(
        "Face Attendance Event", event_id, ["payload_hash", "disposition"], as_dict=True
    )
    if existing:
        if existing.payload_hash != payload_hash:
            return {"event_id": event_id, "status": "rejected", "reason": "event_id_reused"}
        return {"event_id": event_id, "status": "duplicate"}

    _validate_event(device, event)
    employee = frappe.db.get_value("Employee", {"biometric_person_id": event["person_id"]}, "name")
    if not employee:
        return {"event_id": event_id, "status": "rejected", "reason": "unknown_person"}

    captured_at = _captured_at(event["captured_at"])
    disposition, reason = _disposition(device, event, captured_at)
    flash = flash_fields_helpers.sanitize_flash_fields(event)
    doc = frappe.get_doc({
        "doctype": "Face Attendance Event",
        "event_id": event_id,
        "payload_hash": payload_hash,
        "device": device.name,
        "device_sequence": int(event["device_sequence"]),
        "employee": employee,
        "branch_id": event["branch_id"],
        "gate_id": event["gate_id"],
        "assignment_version": str(event["assignment_version"]),
        "event_type": event["event_type"],
        "captured_at": captured_at,
        "captured_at_iso": event["captured_at"],
        "received_at": now_datetime(),
        "boot_id": event["boot_id"],
        "captured_at_elapsed_ms": event.get("captured_at_elapsed_ms"),
        "timezone_offset_minutes": event.get("timezone_offset_minutes"),
        "timestamp_confidence": event["timestamp_confidence"],
        "match_score": float(event["match_score"]),
        "liveness_score": float(event["liveness_score"]),
        "model_version": event["model_version"],
        "template_version": event["template_version"],
        "roster_version": event["roster_version"],
        "runner_up_score": _optional_float(event.get("runner_up_score")),
        "margin": _non_negative_float(event.get("margin")),
        "capture_mode": flash["capture_mode"],
        "capture_group_id": flash["capture_group_id"],
        "group_size": flash["group_size"],
        "track_age_ms": flash["track_age_ms"],
        "frames_used": flash["frames_used"],
        "escalated": 1 if flash["escalated"] else 0,
        "direction_source": flash["direction_source"],
        "shadow_decision": flash["shadow_decision"],
        "disposition": disposition,
        "disposition_reason": reason,
    }).insert(ignore_permissions=True)

    if disposition == "Accepted" and _managed_attendance():
        _create_checkin(doc)
    return {
        "event_id": event_id,
        "status": "accepted" if disposition == "Accepted" else "quarantined",
        "reason": reason,
    }


def _validate_event(device, event):
    event_id = str(event["event_id"])
    if str(uuid.UUID(event_id)) != event_id.lower():
        raise ValueError("event_id must be a canonical UUID")
    if event["device_id"] != device.device_id:
        raise ValueError("Device mismatch")
    current_assignment = str(event["assignment_version"]) == str(device.assignment_version)
    if current_assignment and (
        event["branch_id"] != device.branch_id or event["gate_id"] != device.gate_id
    ):
        raise ValueError("Gate assignment mismatch")
    if event["event_type"] not in {"IN", "OUT"}:
        raise ValueError("Invalid event type")
    if int(event["device_sequence"]) <= 0:
        raise ValueError("Invalid device sequence")
    if not 0 <= float(event["match_score"]) <= 1 or not 0 <= float(event["liveness_score"]) <= 1:
        raise ValueError("Invalid biometric score")
    for field in ("person_id", "branch_id", "gate_id", "assignment_version", "boot_id"):
        if not str(event[field]).strip() or len(str(event[field])) > 140:
            raise ValueError(f"Invalid {field}")
    for field in ("model_version", "template_version", "roster_version"):
        if not str(event[field]).strip() or len(str(event[field])) > 140:
            raise ValueError(f"Invalid {field}")
    duplicate_sequence = frappe.db.exists(
        "Face Attendance Event",
        {"device": device.name, "device_sequence": int(event["device_sequence"])},
    )
    if duplicate_sequence:
        raise ValueError("Device sequence already used")


def _captured_at(value):
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("captured_at must include a timezone")
    return parsed.astimezone(ZoneInfo(get_system_timezone())).replace(tzinfo=None)


def _disposition(device, event, captured_at):
    now = now_datetime()
    if event["timestamp_confidence"] != "TRUSTED":
        return "Quarantined", "untrusted_timestamp"
    if captured_at > now + timedelta(minutes=5):
        return "Quarantined", "future_timestamp"
    if captured_at < now - timedelta(days=8):
        return "Quarantined", "outside_offline_window"
    if str(event["assignment_version"]) != str(device.assignment_version):
        return "Quarantined", "stale_assignment"
    review_margin_below = frappe.db.get_single_value("Face Attendance Settings", "review_margin_below")
    if recognition_helpers.is_low_confidence(event.get("margin"), review_margin_below):
        return "Quarantined", "low_confidence"
    return "Accepted", None


def _managed_attendance():
    authority = frappe.db.get_single_value("Face Attendance Settings", "attendance_authority")
    return authority != "External Authority"


_create_checkin = ingest_helpers.create_checkin


def _advance_contiguous_sequence(device):
    last = int(device.last_received_sequence or 0)
    stored = {
        int(row[0])
        for row in frappe.db.sql(
            """select device_sequence from `tabFace Attendance Event`
               where device = %s and device_sequence > %s""",
            (device.name, last),
        )
    }
    rejected = set()
    if frappe.db.table_exists("Rejected Sequence"):
        rejected = {
            int(row[0])
            for row in frappe.db.sql(
                """select sequence from `tabRejected Sequence`
                   where device = %s and sequence > %s""",
                (device.name, last),
            )
        }
    sequence = ingest_helpers.next_contiguous(last, stored, rejected)
    if sequence != last:
        device.db_set("last_received_sequence", sequence, update_modified=False)
