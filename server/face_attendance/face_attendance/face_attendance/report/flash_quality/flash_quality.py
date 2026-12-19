import frappe
from frappe import _
from frappe.utils import add_days, getdate

from face_attendance import paging as paging_helpers

MAXIMUM_WINDOW_DAYS = 92


def _median(values):
    if not values:
        return None
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return round((ordered[middle - 1] + ordered[middle]) / 2.0)


def execute(filters=None):
    filters = filters or {}
    columns = [
        {"label": _("Branch"), "fieldname": "branch_id", "fieldtype": "Data", "width": 140},
        {"label": _("Day"), "fieldname": "day", "fieldtype": "Date", "width": 110},
        {"label": _("Capture Mode"), "fieldname": "capture_mode", "fieldtype": "Data", "width": 110},
        {"label": _("Events"), "fieldname": "events", "fieldtype": "Int", "width": 90},
        {"label": _("Escalated"), "fieldname": "escalated", "fieldtype": "Int", "width": 100},
        {"label": _("Escalation Rate"), "fieldname": "escalation_rate", "fieldtype": "Float", "width": 130},
        {
            "label": _("Median Track Age (ms)"),
            "fieldname": "median_track_age_ms",
            "fieldtype": "Int",
            "width": 160,
        },
        {
            "label": _("Group Size Mismatches"),
            "fieldname": "group_size_mismatches",
            "fieldtype": "Int",
            "width": 160,
        },
    ]
    from_date = getdate(filters.get("from_date")) if filters.get("from_date") else None
    to_date = getdate(filters.get("to_date")) if filters.get("to_date") else None
    if not from_date or not to_date:
        return columns, []
    try:
        paging_helpers.validate_window(from_date, to_date, MAXIMUM_WINDOW_DAYS)
    except ValueError as error:
        frappe.throw(_(str(error)))

    params = {"start": from_date, "end": add_days(to_date, 1)}
    conditions = ["e.captured_at >= %(start)s", "e.captured_at < %(end)s"]
    if filters.get("branch"):
        conditions.append("e.branch_id = %(branch)s")
        params["branch"] = filters["branch"]
    where = " and ".join(conditions)
    rows = frappe.db.sql(
        f"""select e.branch_id,
                   date(e.captured_at) as day,
                   coalesce(e.capture_mode, 'LEGACY') as capture_mode,
                   e.escalated,
                   e.track_age_ms,
                   e.capture_group_id,
                   e.group_size
            from `tabFace Attendance Event` e
            where {where}
            order by day asc, e.branch_id asc, capture_mode asc""",
        params,
        as_dict=True,
    )
    actual_group_sizes = {}
    for row in rows:
        group_id = row.get("capture_group_id")
        if group_id:
            actual_group_sizes[group_id] = actual_group_sizes.get(group_id, 0) + 1

    grouped = {}
    for row in rows:
        key = (row["branch_id"], str(row["day"]), row["capture_mode"])
        bucket = grouped.setdefault(
            key,
            {"events": 0, "escalated": 0, "track_ages": [], "group_mismatches": 0},
        )
        bucket["events"] += 1
        if row.get("escalated"):
            bucket["escalated"] += 1
        if row.get("track_age_ms") is not None:
            bucket["track_ages"].append(int(row["track_age_ms"]))
        group_id = row.get("capture_group_id")
        if group_id and int(row.get("group_size") or 0) != actual_group_sizes.get(group_id, 0):
            bucket["group_mismatches"] += 1

    data = []
    for (branch_id, day, capture_mode), bucket in sorted(grouped.items()):
        events = bucket["events"]
        data.append(
            {
                "branch_id": branch_id,
                "day": day,
                "capture_mode": capture_mode,
                "events": events,
                "escalated": bucket["escalated"],
                "escalation_rate": round(bucket["escalated"] / events, 4) if events else 0.0,
                "median_track_age_ms": _median(bucket["track_ages"]),
                "group_size_mismatches": bucket["group_mismatches"],
            }
        )
    return columns, data
