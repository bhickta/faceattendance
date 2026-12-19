import frappe


def _visible_template_names(branch):
    if branch == "__global__":
        rows = frappe.db.sql(
            """select bt.name from `tabBiometric Template` bt
               inner join `tabEmployee` e on e.name = bt.employee
               where bt.enabled = 1 and coalesce(bt.all_branches, 0) = 1
                 and coalesce(e.biometric_person_id, '') != ''
               order by bt.name""",
            as_dict=True,
        )
    else:
        rows = frappe.db.sql(
            """select bt.name from `tabBiometric Template` bt
               inner join `tabEmployee` e on e.name = bt.employee
               where bt.enabled = 1
                 and coalesce(e.biometric_person_id, '') != ''
                 and (
                     coalesce(bt.all_branches, 0) = 1
                     or exists (
                         select 1 from `tabAllowed Branch` ab
                         where ab.parent = bt.name and ab.branch = %s
                     )
                 )
               order by bt.name""",
            (branch,),
            as_dict=True,
        )
    return [row.name for row in rows]


def verify_roster_versions():
    """Daily drift check: recompute per-branch template names and bump once if stale."""
    from face_attendance import roster as roster_helpers

    if not frappe.db.table_exists("Roster Version"):
        return 0
    rows = frappe.db.sql(
        "select branch, version, coalesce(checksum, '') as checksum from `tabRoster Version`",
        as_dict=True,
    )
    bumped = 0
    for row in rows:
        if row.branch == "__migrated__":
            continue
        names = _visible_template_names(row.branch)
        computed = roster_helpers.roster_checksum(row.branch, names)
        if not roster_helpers.needs_roster_bump(row.checksum, computed):
            continue
        frappe.db.sql(
            """update `tabRoster Version`
               set version = version + 1, checksum = %s
               where branch = %s""",
            (computed, row.branch),
        )
        frappe.log_error(
            f"Roster version drift detected for branch {row.branch}; bumped once",
            "Roster version drift",
        )
        bumped += 1
    return bumped


def prune_rejected_sequences():
    if not frappe.db.table_exists("Rejected Sequence"):
        return 0
    cutoff = frappe.utils.add_days(frappe.utils.now_datetime(), -30)
    frappe.db.delete("Rejected Sequence", {"creation": ["<", cutoff]})
    return 1


def reconcile_pending_checkins():
    if frappe.db.get_single_value("Face Attendance Settings", "attendance_authority") == "External Authority":
        return 0
    from face_attendance.ingest import reconcile_cutoff

    cutoff = reconcile_cutoff(frappe.utils.now_datetime(), 30)
    rows = frappe.db.sql(
        """select name, event_id, employee, device, event_type, captured_at
           from `tabFace Attendance Event`
           where disposition = 'Accepted' and employee_checkin is null
             and creation < %s
           order by creation asc
           limit 1000
           for update""",
        (cutoff,),
        as_dict=True,
    )
    if not rows:
        return 0
    from face_attendance.api.v1 import _create_checkin

    processed = 0
    for row in rows:
        try:
            _create_checkin(row)
            processed += 1
        except Exception:
            frappe.log_error(frappe.get_traceback(), f"Reconcile Face Attendance Event {row.name}")
    return processed


def expire_provisioning_tokens():
    frappe.db.delete(
        "Device Provisioning Token",
        {"expires_at": ["<", frappe.utils.add_days(frappe.utils.now_datetime(), -7)]},
    )


def purge_expired_events(limit=2000):
    """Delete events older than the configured retention while keeping check ins."""
    retention_days = int(
        frappe.db.get_single_value("Face Attendance Settings", "event_retention_days") or 0
    )
    if retention_days <= 0:
        return 0
    cutoff = frappe.utils.add_days(frappe.utils.now_datetime(), -retention_days)
    names = frappe.get_all(
        "Face Attendance Event",
        filters={"creation": ["<", cutoff]},
        pluck="name",
        limit_page_length=limit,
    )
    if not names:
        return 0

    frappe.db.delete("Attendance Delivery", {"event": ["in", names]})
    frappe.db.sql(
        """update `tabEmployee Checkin`
        set face_attendance_event_id = null
        where face_attendance_event_id in %(names)s""",
        {"names": names},
    )
    frappe.flags.face_attendance_maintenance = True
    try:
        for name in names:
            frappe.delete_doc(
                "Face Attendance Event",
                name,
                ignore_permissions=True,
                force=True,
            )
        frappe.db.commit()
    finally:
        frappe.flags.face_attendance_maintenance = False
    return len(names)

