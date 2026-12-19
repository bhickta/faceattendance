try:
    import frappe
    from frappe.model.document import Document
except ImportError:  # keeps pure helpers testable without Frappe installed
    frappe = None

    class Document:  # type: ignore[no-redef]
        pass

DEFAULT_DUPLICATE_SIMILARITY_THRESHOLD = 0.72
DEFAULT_DUPLICATE_REVIEW_FLOOR = 0.60


def validate_duplicate_thresholds(threshold, review_floor):
    """Return (threshold, floor) or raise ValueError when outside 0 < floor < threshold <= 1."""
    threshold = float(threshold if threshold is not None else DEFAULT_DUPLICATE_SIMILARITY_THRESHOLD)
    review_floor = float(review_floor if review_floor is not None else DEFAULT_DUPLICATE_REVIEW_FLOOR)
    if not (0 < review_floor < threshold <= 1):
        raise ValueError(
            "duplicate_review_floor and duplicate_similarity_threshold must satisfy "
            "0 < floor < threshold <= 1"
        )
    return threshold, review_floor


class FaceAttendanceSettings(Document):
    def validate(self):
        try:
            threshold, floor = validate_duplicate_thresholds(
                self.duplicate_similarity_threshold,
                self.duplicate_review_floor,
            )
        except ValueError as error:
            frappe.throw(str(error))
        self.duplicate_similarity_threshold = threshold
        self.duplicate_review_floor = floor
