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
    if not state.get("enabled"):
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
