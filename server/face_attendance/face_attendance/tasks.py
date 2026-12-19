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


PURGE_CHUNK_SIZE = 5000
PURGE_BUDGET_SECONDS = 50


def _retention_days():
    return int(frappe.db.get_single_value("Face Attendance Settings", "event_retention_days") or 0)


def _purge_candidates(cutoff, limit=PURGE_CHUNK_SIZE):
    return frappe.db.sql(
        """select e.name from `tabFace Attendance Event` e
           where e.creation < %s
             and not exists (
                 select 1 from `tabAttendance Delivery` d
                 where d.event = e.name and d.status in ('Pending', 'Retry', 'Processing')
             )
           order by e.creation asc
           limit %s""",
        (cutoff, limit),
        as_dict=True,
    )


def _active_delivery_events(names):
    if not names:
        return set()
    placeholders = ", ".join(["%s"] * len(names))
    rows = frappe.db.sql(
        f"""select distinct event from `tabAttendance Delivery`
            where event in ({placeholders})
              and status in ('Pending', 'Retry', 'Processing')""",
        tuple(names),
        as_dict=True,
    )
    return {row.event for row in rows}


def purge_expired_events(budget_seconds=PURGE_BUDGET_SECONDS):
    """Set-based purge in chunks; keeps checkins and never deletes active deliveries."""
    from face_attendance import jobs as job_helpers

    retention_days = _retention_days()
    if retention_days <= 0:
        return 0
    cutoff = frappe.utils.add_days(frappe.utils.now_datetime(), -retention_days)

    def step():
        candidates = [row.name for row in _purge_candidates(cutoff)]
        if not candidates:
            return 0
        names = job_helpers.plan_purge_chunk(candidates, _active_delivery_events(candidates))
        if not names:
            return 0
        placeholders = ", ".join(["%s"] * len(names))
        frappe.flags.face_attendance_maintenance = True
        try:
            frappe.db.sql(
                f"""delete from `tabAttendance Delivery`
                    where event in ({placeholders}) and status in ('Delivered', 'Failed')""",
                tuple(names),
            )
            frappe.db.sql(
                f"""update `tabEmployee Checkin`
                    set face_attendance_event_id = null
                    where face_attendance_event_id in ({placeholders})""",
                tuple(names),
            )
            frappe.db.sql(
                f"delete from `tabFace Attendance Event` where name in ({placeholders})",
                tuple(names),
            )
            frappe.db.commit()
        finally:
            frappe.flags.face_attendance_maintenance = False
        return len(names)

    return job_helpers.time_boxed(budget_seconds, step)


@frappe.whitelist()
def purge_preview():
    """Dry-run count of rows a purge would remove."""
    frappe.only_for("System Manager")
    retention_days = _retention_days()
    if retention_days <= 0:
        return {"retention_days": retention_days, "candidate_events": 0, "protected_events": 0}
    cutoff = frappe.utils.add_days(frappe.utils.now_datetime(), -retention_days)
    candidates = frappe.db.sql(
        """select e.name from `tabFace Attendance Event` e
           where e.creation < %s""",
        (cutoff,),
        as_dict=True,
    )
    names = [row.name for row in candidates]
    protected = _active_delivery_events(names)
    return {
        "retention_days": retention_days,
        "cutoff": str(cutoff),
        "candidate_events": len(names) - len(protected),
        "protected_events": len(protected),
    }

