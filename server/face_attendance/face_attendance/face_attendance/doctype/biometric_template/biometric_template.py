import base64
import math
import struct

try:
    import frappe
    from frappe.model.document import Document
except ImportError:  # keeps pure helpers testable without Frappe installed
    frappe = None

    class Document:  # type: ignore[no-redef]
        pass

EMBEDDING_DIMENSIONS = 256
GLOBAL_BRANCH = "__global__"


def _allowed_branches(state):
    raw = state.get("allowed_branches") or []
    branches = set()
    for item in raw:
        value = item.get("branch") if isinstance(item, dict) else item
        if value:
            branches.add(str(value))
    return branches


def visibility_branches(state):
    """Branch keys whose kiosks can see a template in this state."""
    if not int(state.get("enabled") or 0):
        return set()
    if int(state.get("all_branches") or 0):
        return {GLOBAL_BRANCH}
    return _allowed_branches(state)


def plan_roster_bump(old_state, new_state):
    """Return sorted branch keys whose roster version must be bumped.

    Handles branch added/removed, enabled/disabled, all_branches toggled and
    employee person id changes.
    """
    old = old_state or {}
    new = new_state or {}
    old_branches = visibility_branches(old)
    new_branches = visibility_branches(new)
    branches = set(old_branches) | set(new_branches)
    if not int(old.get("enabled") or 0) and not int(new.get("enabled") or 0):
        return []
    if str(old.get("person_id") or "") != str(new.get("person_id") or ""):
        branches |= old_branches | new_branches
    return sorted(branches)


def _doc_state(doc):
    person_id = None
    if doc.get("employee"):
        person_id = frappe.db.get_value("Employee", doc.employee, "biometric_person_id")
    return {
        "enabled": int(doc.get("enabled") or 0),
        "all_branches": int(doc.get("all_branches") or 0),
        "person_id": person_id,
        "allowed_branches": [
            {"branch": row.get("branch")} for row in (doc.get("allowed_branches") or [])
        ],
    }


def _bump_branch(branch, person_id, action, enabled_branches):
    """Atomically bump a branch roster version and append one change row."""
    frappe.db.sql(
        """insert into `tabRoster Version`
            (name, branch, version, creation, modified, modified_by, owner, docstatus, idx)
        values (%s, %s, 1, now(), now(), 'Administrator', 'Administrator', 0, 0)
        on duplicate key update version = version + 1""",
        (branch, branch),
    )
    version = frappe.db.get_value("Roster Version", branch, "version") or 1
    if not person_id:
        return
    change_action = action if branch in enabled_branches else "Remove"
    frappe.get_doc(
        {
            "doctype": "Roster Change",
            "branch": branch,
            "person_id": str(person_id),
            "version": int(version),
            "action": change_action,
        }
    ).insert(ignore_permissions=True)


def _apply_bump(old_state, new_state):
    branches = plan_roster_bump(old_state, new_state)
    if not branches:
        return []
    new_visible = visibility_branches(new_state)
    person_id = new_state.get("person_id") or old_state.get("person_id")
    for branch in branches:
        _bump_branch(branch, person_id, "Upsert", new_visible)
    return branches


def on_employee_update(doc, method=None):
    """Hook for Employee.on_update: bump rosters when the person id or status changes."""
    if not frappe.db.table_exists("Roster Version"):
        return
    before = doc.get_doc_before_save()
    old_status = before.status if before else None
    old_person_id = before.biometric_person_id if before else None
    if old_status == doc.status and old_person_id == doc.biometric_person_id:
        return
    templates = frappe.get_all(
        "Biometric Template",
        filters={"employee": doc.name},
        fields=["name"],
    )
    for row in templates:
        template = frappe.get_doc("Biometric Template", row.name)
        old_state = {
            "enabled": int(template.enabled or 0),
            "all_branches": int(template.all_branches or 0),
            "person_id": old_person_id,
            "allowed_branches": [{"branch": item.branch} for item in template.allowed_branches],
        }
        new_state = {
            "enabled": int(template.enabled or 0) if doc.status == "Active" else 0,
            "all_branches": int(template.all_branches or 0),
            "person_id": doc.biometric_person_id,
            "allowed_branches": [{"branch": item.branch} for item in template.allowed_branches],
        }
        _apply_bump(old_state, new_state)


class BiometricTemplate(Document):
    def validate(self):
        person_id = frappe.db.get_value("Employee", self.employee, "biometric_person_id")
        if not person_id:
            frappe.throw("Employee must have a Biometric Person ID")
        try:
            raw = base64.b64decode(self.embedding, validate=True)
            if len(raw) != EMBEDDING_DIMENSIONS * 4:
                raise ValueError("unexpected embedding length")
            values = struct.unpack(f"<{EMBEDDING_DIMENSIONS}f", raw)
        except (TypeError, ValueError, struct.error):
            frappe.throw("Embedding must contain 256 little-endian float32 values in base64")
        norm = math.sqrt(sum(value * value for value in values))
        if not all(math.isfinite(value) for value in values) or not 0.99 <= norm <= 1.01:
            frappe.throw("Embedding must be finite and L2-normalized")

    def on_update(self):
        if not frappe.db.table_exists("Roster Version"):
            return
        before = self.get_doc_before_save()
        old_state = _doc_state(before) if before else _doc_state(self)
        _apply_bump(old_state, _doc_state(self))

    def on_trash(self):
        if not frappe.db.table_exists("Roster Version"):
            return
        state = _doc_state(self)
        state_without = {**state, "enabled": 0}
        for branch in plan_roster_bump(state, state_without):
            _bump_branch(branch, state.get("person_id"), "Remove", set())
