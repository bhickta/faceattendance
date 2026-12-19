import frappe
from frappe.model.document import Document


class AttendanceDevice(Document):
    def autoname(self):
        self.name = self.device_id

    def validate(self):
        if self.device_user == "Administrator" or not self.device_user:
            frappe.throw("A dedicated, non-Administrator device user is required")

    def on_update(self):
        # Public-key cache keys also include the key digest, so a rotation is
        # immediately visible; clearing the base key keeps old entries tidy.
        cache = getattr(frappe, "cache", None)
        if cache is None:
            return
        try:
            deleter = getattr(cache, "delete_value", None) or cache().delete_value
            deleter(f"face_attendance:pubkey:{self.name}")
        except Exception:
            pass
