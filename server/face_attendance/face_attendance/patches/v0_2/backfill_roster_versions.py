"""Backfill roster versions and preserve today's template visibility.

Pure planning helpers are Frappe-free so they are unit-testable.
"""

from __future__ import annotations

MARKER_BRANCH = "__migrated__"
GLOBAL_BRANCH = "__global__"
OWNER_REVIEW_THRESHOLD = 5000


def templates_to_migrate(rows):
    """Pick templates that have no allowed branches and are not all-branch yet."""
    return sorted(
        row["name"]
        for row in rows
        if not int(row.get("all_branches") or 0) and not int(row.get("has_branches") or 0)
    )


def plan_backfill(rows, branches, marker_present, owner_review_threshold=OWNER_REVIEW_THRESHOLD):
    """Return the migration plan or a review-required marker without touching data."""
    if marker_present:
        return {
            "already_migrated": True,
            "flip": [],
            "versions": [],
            "owner_review": False,
        }
    flip = templates_to_migrate(rows)
    return {
        "already_migrated": False,
        "flip": flip,
        "versions": sorted(set([GLOBAL_BRANCH, *branches])),
        "owner_review": len(flip) > owner_review_threshold,
    }


def _marker_present():
    import frappe

    return bool(frappe.db.exists("Roster Version", MARKER_BRANCH))


def _ensure_version_row(branch):
    import frappe

    if frappe.db.exists("Roster Version", branch):
        return
    frappe.get_doc(
        {
            "doctype": "Roster Version",
            "branch": branch,
            "version": 0,
        }
    ).insert(ignore_permissions=True)


def execute():
    import frappe

    marker = _marker_present()
    rows = []
    if frappe.db.table_exists("Biometric Template"):
        rows = frappe.db.sql(
            """select bt.name, coalesce(bt.all_branches, 0) as all_branches,
                exists(
                    select 1 from `tabAllowed Branch` ab where ab.parent = bt.name
                ) as has_branches
            from `tabBiometric Template` bt""",
            as_dict=True,
        )
    branches = []
    if frappe.db.table_exists("Branch"):
        branches = frappe.get_all("Branch", pluck="name")
    plan = plan_backfill(rows, branches, marker)
    if plan["already_migrated"]:
        return
    if plan["owner_review"]:
        frappe.log_error(
            f"backfill_roster_versions skipped: {len(plan['flip'])} templates without branches "
            "exceed the 5000 owner-review threshold",
            "Roster Version backfill",
        )
        return

    if plan["flip"]:
        placeholders = ", ".join(["%s"] * len(plan["flip"]))
        frappe.db.sql(
            f"""update `tabBiometric Template` set all_branches = 1
            where name in ({placeholders}) and coalesce(all_branches, 0) = 0""",
            tuple(plan["flip"]),
        )
    for branch in plan["versions"]:
        _ensure_version_row(branch)
    _ensure_version_row(MARKER_BRANCH)
