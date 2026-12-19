"""Operational and integration APIs for the Face Attendance service.

These endpoints are the supported surface for customer HR systems, dashboards
and the employee portal. They are read-only except where a handler says
otherwise, always paginated, and role-checked.
"""

from datetime import datetime, timedelta

import frappe
from frappe import _
from frappe.utils import add_days, cint, get_system_timezone, getdate, now_datetime

from face_attendance import jobs as job_helpers
from face_attendance import paging as paging_helpers

DEFAULT_PAGE_SIZE = 100
MAXIMUM_PAGE_SIZE = 1000
HEALTHY_DEVICE_AGE_MINUTES = 60
MANAGED_ROLES = ["System Manager", "HR Manager"]


def _page(page, page_size):
    size = max(1, min(int(page_size or DEFAULT_PAGE_SIZE), MAXIMUM_PAGE_SIZE))
    number = max(1, int(page or 1))
    return size, (number - 1) * size


MAXIMUM_WINDOW_DAYS = 92
MAXIMUM_OFFSET_ROWS = 10000


def _window(from_date, to_date):
    start = getdate(from_date) if from_date else add_days(getdate(), -30)
    end = getdate(to_date) if to_date else getdate()
    try:
        paging_helpers.validate_window(start, end, MAXIMUM_WINDOW_DAYS)
    except ValueError as error:
        frappe.throw(_(str(error)))
    return start, add_days(end, 1)


def _cursor_secret():
    conf = frappe.conf
    secret = conf.get("secret_key") if hasattr(conf, "get") else getattr(conf, "secret_key", None)
    if not secret:
        frappe.throw(_("Site secret is not configured for cursor signing"))
    return secret


def _managed_attendance():
    authority = frappe.db.get_single_value("Face Attendance Settings", "attendance_authority")
    return authority != "External Authority"


def _health_cache_key():
    site = getattr(getattr(frappe, "local", None), "site", None) or "default"
    return f"face_attendance:health:{site}"


def _health_cache_get(key):
    cache = getattr(frappe, "cache", None)
    if cache is None:
        return None
    try:
        getter = getattr(cache, "get_value", None) or cache().get_value
        return getter(key)
    except Exception:
        return None


def _health_cache_set(key, value, ttl=30):
    cache = getattr(frappe, "cache", None)
    if cache is None:
        return
    try:
        setter = getattr(cache, "set_value", None) or cache().set_value
        setter(key, value, expires_in_sec=ttl)
    except Exception:
        pass


@frappe.whitelist()
def health():
    """Compact service health snapshot for dashboards and monitoring (cached 30 s)."""
    frappe.only_for(MANAGED_ROLES)
    cache_key = _health_cache_key()
    cached = _health_cache_get(cache_key)
    if cached:
        return cached
    devices = frappe.get_all(
        "Attendance Device",
        filters={"enabled": 1},
        fields=["name", "last_sync_at"],
    )
    now = now_datetime()
    stale = [
        device.name
        for device in devices
        if not device.last_sync_at
        or (now - device.last_sync_at).total_seconds() > HEALTHY_DEVICE_AGE_MINUTES * 60
    ]
    events_last_day = frappe.db.count(
        "Face Attendance Event",
        {"creation": [">=", add_days(now, -1)]},
    )
    backlog = _job_backlog_metrics(now, events_last_day)
    thresholds = {
        "purge_backlog_rows": job_helpers.purge_backlog_threshold(events_last_day),
    }
    jobs_status = job_helpers.backlog_status(backlog, thresholds)
    status = "degraded" if stale or jobs_status == "degraded" else "ok"
    response = {
        "status": status,
        "server_time": str(now),
        "timezone": get_system_timezone(),
        "scheduler_enabled": bool(cint(frappe.db.get_single_value("System Settings", "enable_scheduler"))),
        "devices": {
            "enabled": len(devices),
            "stale": len(stale),
            "stale_devices": stale[:25],
        },
        "templates": frappe.db.count("Biometric Template", {"enabled": 1}),
        "employees_with_biometrics": frappe.db.count(
            "Employee", {"status": "Active", "biometric_person_id": ["is", "set"]}
        ),
        "registrations_pending": frappe.db.count("Face Attendance Registration", {"status": "Pending"}),
        "deliveries_pending": frappe.db.count(
            "Attendance Delivery", {"status": ["in", ["Pending", "Retry", "Processing"]]}
        ),
        "events_last_24h": events_last_day,
        "events_awaiting_checkin": frappe.db.count(
            "Face Attendance Event",
            {"disposition": "Accepted", "employee_checkin": ["is", "not set"]},
        ),
        **backlog,
    }
    _health_cache_set(cache_key, response, 30)
    return response


def _age_seconds(oldest, now):
    if not oldest:
        return 0
    return max(0, int((now - oldest).total_seconds()))


def _job_backlog_metrics(now, events_last_day):
    delivery_backlog = frappe.db.count(
        "Attendance Delivery",
        {"status": ["in", ["Pending", "Retry", "Processing"]]},
    )
    oldest_delivery = frappe.db.sql(
        """select min(creation) from `tabAttendance Delivery`
           where status in ('Pending', 'Retry', 'Processing')"""
    )[0][0]
    oldest_checkin = frappe.db.sql(
        """select min(creation) from `tabFace Attendance Event`
           where disposition = 'Accepted' and employee_checkin is null"""
    )[0][0]
    retention_days = int(cint(frappe.db.get_single_value("Face Attendance Settings", "event_retention_days")))
    purge_backlog_rows = 0
    if retention_days > 0:
        cutoff = add_days(now, -retention_days)
        purge_backlog_rows = frappe.db.sql(
            """select count(*) from `tabFace Attendance Event` e
               where e.creation < %s
                 and not exists (
                     select 1 from `tabAttendance Delivery` d
                     where d.event = e.name and d.status in ('Pending', 'Retry', 'Processing')
                 )""",
            (cutoff,),
        )[0][0]
    return {
        "delivery_backlog": delivery_backlog,
        "oldest_pending_delivery_age_seconds": _age_seconds(oldest_delivery, now),
        "events_awaiting_checkin_age_seconds": _age_seconds(oldest_checkin, now),
        "purge_backlog_rows": purge_backlog_rows,
    }


@frappe.whitelist()
def device_status(page=1, page_size=1000, branch=None, healthy=None):
    """Fleet view with a boolean key flag, filters and pagination."""
    frappe.only_for(MANAGED_ROLES)
    now = now_datetime()
    size, offset = _page(page, page_size)
    healthy_cutoff = add_days(now, -HEALTHY_DEVICE_AGE_MINUTES / 1440.0)
    conditions = ["1 = 1"]
    params = {"limit": size, "offset": offset, "healthy_cutoff": healthy_cutoff}
    if branch:
        conditions.append("branch_id = %(branch)s")
        params["branch"] = branch
    if healthy not in (None, ""):
        wants_healthy = str(healthy).lower() in {"1", "true", "yes"}
        healthy_condition = (
            "(enabled = 1 and last_sync_at is not null and last_sync_at >= %(healthy_cutoff)s)"
        )
        conditions.append(healthy_condition if wants_healthy else f"not {healthy_condition}")
    where = " and ".join(conditions)
    rows = frappe.db.sql(
        f"""select name, device_id, enabled, branch_id, gate_id, direction_mode,
                   assignment_version, last_sync_at, last_received_sequence, app_version,
                   (public_key is not null) as activated
            from `tabAttendance Device`
            where {where}
            order by name asc
            limit %(limit)s offset %(offset)s""",
        params,
        as_dict=True,
    )
    for row in rows:
        age = None if not row.last_sync_at else int((now - row.last_sync_at).total_seconds() // 60)
        row["age_minutes"] = age
        row["activated"] = bool(row.get("activated"))
        row["healthy"] = bool(
            row.enabled and age is not None and age <= HEALTHY_DEVICE_AGE_MINUTES
        )
    return rows


@frappe.whitelist()
def roster_status():
    """How many employees are fully enrolled, and who is missing a template (O(100) Python)."""
    frappe.only_for(MANAGED_ROLES)
    employee_filter = (
        "e.status = 'Active' and coalesce(e.biometric_person_id, '') != ''"
    )
    enrolled = frappe.db.sql(
        f"""select count(*) from `tabEmployee` e
            where {employee_filter}
              and exists (
                  select 1 from `tabBiometric Template` bt
                  where bt.employee = e.name and bt.enabled = 1
              )"""
    )[0][0]
    missing = frappe.db.sql(
        f"""select count(*) from `tabEmployee` e
            where {employee_filter}
              and not exists (
                  select 1 from `tabBiometric Template` bt
                  where bt.employee = e.name and bt.enabled = 1
              )"""
    )[0][0]
    missing_employees = frappe.db.sql(
        f"""select e.name, e.employee_name, e.biometric_person_id
            from `tabEmployee` e
            where {employee_filter}
              and not exists (
                  select 1 from `tabBiometric Template` bt
                  where bt.employee = e.name and bt.enabled = 1
              )
            order by e.employee_name asc
            limit 100""",
        as_dict=True,
    )
    return {
        "enrolled": int(enrolled),
        "missing": int(missing),
        "missing_employees": missing_employees,
        "branches": frappe.get_all(
            "Branch",
            fields=["name"],
            order_by="name asc",
            limit_page_length=0,
        ),
    }


@frappe.whitelist()
def attendance_events(
    from_date=None,
    to_date=None,
    branch=None,
    disposition=None,
    page=1,
    page_size=DEFAULT_PAGE_SIZE,
    cursor=None,
):
    """Paginated raw events for external synchronisation (keyset cursor preferred)."""
    frappe.only_for(MANAGED_ROLES)
    start, end = _window(from_date, to_date)
    size, offset = _page(page, page_size)
    if not cursor and int(page or 1) * size > MAXIMUM_OFFSET_ROWS:
        frappe.throw(
            _(
                "Offset pagination is limited to {0} rows; use the cursor parameter instead"
            ).format(MAXIMUM_OFFSET_ROWS)
        )
    conditions = ["e.captured_at >= %(start)s", "e.captured_at < %(end)s"]
    params = {"start": start, "end": end, "limit": size + 1}
    if branch:
        conditions.append("e.branch_id = %(branch)s")
        params["branch"] = branch
    if disposition:
        conditions.append("e.disposition = %(disposition)s")
        params["disposition"] = disposition
    if cursor:
        try:
            payload = paging_helpers.decode_cursor(cursor, _cursor_secret())
            cursor_time = payload["captured_at"]
            cursor_name = payload["name"]
        except (KeyError, TypeError, ValueError):
            frappe.throw(_("Invalid or expired cursor"))
        conditions.append(
            """(e.captured_at > %(cursor_time)s
                or (e.captured_at = %(cursor_time)s and e.name > %(cursor_name)s))"""
        )
        params["cursor_time"] = cursor_time
        params["cursor_name"] = cursor_name
        params["limit"] = size + 1
        # Ignore offset when cursor is supplied.
        offset = 0
    where = " and ".join(conditions)
    limit_clause = "limit %(limit)s" if cursor else "limit %(limit)s offset %(offset)s"
    if not cursor:
        params["offset"] = offset
    rows = frappe.db.sql(
        f"""select e.name, e.event_id, e.employee, e.branch_id, e.gate_id, e.device,
                   e.event_type, e.captured_at, e.captured_at_iso, e.received_at,
                   e.disposition, e.disposition_reason, e.match_score, e.liveness_score,
                   e.model_version, e.template_version, e.roster_version, e.employee_checkin
            from `tabFace Attendance Event` e
            where {where}
            order by e.captured_at asc, e.name asc
            {limit_clause}""",
        params,
        as_dict=True,
    )
    page_rows, has_more = paging_helpers.limit_plus_one(rows, size)
    next_cursor = None
    if has_more and page_rows:
        last = page_rows[-1]
        next_cursor = paging_helpers.encode_cursor(
            {"captured_at": str(last["captured_at"]), "name": last["name"]},
            _cursor_secret(),
            expires_at=datetime.now() + timedelta(days=7),
        )
    return {
        "from_date": str(start),
        "to_date": str(add_days(end, -1)),
        "page": int(page or 1),
        "page_size": size,
        "has_more": has_more,
        "next_cursor": next_cursor,
        "rows": page_rows,
    }


@frappe.whitelist()
def attendance_summary(
    from_date=None,
    to_date=None,
    branch=None,
    employee=None,
    page=1,
    page_size=DEFAULT_PAGE_SIZE,
):
    """Per-employee, per-day first check in, last check out and gross hours."""
    frappe.only_for(MANAGED_ROLES)
    return _attendance_summary(from_date, to_date, branch, employee, page, page_size)


def _attendance_summary(from_date, to_date, branch, employee, page, page_size):
    start, end = _window(from_date, to_date)
    size, offset = _page(page, page_size)
    managed = _managed_attendance()

    if managed:
        conditions = ["ec.time >= %(start)s", "ec.time < %(end)s"]
        params = {"start": start, "end": end, "limit": size + 1, "offset": offset}
        if employee:
            conditions.append("ec.employee = %(employee)s")
            params["employee"] = employee
        if branch:
            conditions.append("d.branch_id = %(branch)s")
            params["branch"] = branch
        where = " and ".join(conditions)
        data = frappe.db.sql(
            f"""
            select ec.employee,
                   e.employee_name,
                   date(ec.time) as day,
                   min(case when ec.log_type = 'IN' then ec.time end) as first_in,
                   max(case when ec.log_type = 'OUT' then ec.time end) as last_out,
                   count(*) as punches
            from `tabEmployee Checkin` ec
            inner join `tabEmployee` e on e.name = ec.employee
            left join `tabAttendance Device` d on d.name = ec.device_id
            where {where}
            group by ec.employee, e.employee_name, date(ec.time)
            order by day desc, e.employee_name asc
            limit %(limit)s offset %(offset)s
            """,
            params,
            as_dict=True,
        )
    else:
        conditions = [
            "fe.captured_at >= %(start)s",
            "fe.captured_at < %(end)s",
            "fe.disposition = 'Accepted'",
        ]
        params = {"start": start, "end": end, "limit": size + 1, "offset": offset}
        if employee:
            conditions.append("fe.employee = %(employee)s")
            params["employee"] = employee
        if branch:
            conditions.append("fe.branch_id = %(branch)s")
            params["branch"] = branch
        where = " and ".join(conditions)
        data = frappe.db.sql(
            f"""
            select fe.employee,
                   e.employee_name,
                   date(fe.captured_at) as day,
                   min(case when fe.event_type = 'IN' then fe.captured_at end) as first_in,
                   max(case when fe.event_type = 'OUT' then fe.captured_at end) as last_out,
                   count(*) as punches
            from `tabFace Attendance Event` fe
            inner join `tabEmployee` e on e.name = fe.employee
            where {where}
            group by fe.employee, e.employee_name, date(fe.captured_at)
            order by day desc, e.employee_name asc
            limit %(limit)s offset %(offset)s
            """,
            params,
            as_dict=True,
        )

    data, has_more = paging_helpers.limit_plus_one(data, size)
    for row in data:
        row["gross_hours"] = _gross_hours(row.get("first_in"), row.get("last_out"))
    total = None if has_more else offset + len(data)
    return {
        "source": "employee_checkin" if managed else "face_attendance_event",
        "from_date": str(start),
        "to_date": str(add_days(end, -1)),
        "page": int(page or 1),
        "page_size": size,
        "has_more": has_more,
        "total": total,
        "rows": data,
    }


def _gross_hours(first_in, last_out):
    if not first_in or not last_out:
        return 0.0
    try:
        return round((last_out - first_in).total_seconds() / 3600.0, 2)
    except AttributeError:
        return 0.0


@frappe.whitelist()
def my_attendance(from_date=None, to_date=None):
    """Self-service attendance for the signed-in employee."""
    user = frappe.session.user
    if not user or user == "Guest":
        frappe.throw(_("Sign in required"), frappe.AuthenticationError)
    employee = frappe.db.get_value("Employee", {"user_id": user}, "name")
    if not employee:
        frappe.throw(_("No employee record is linked to your account"))
    summary = _attendance_summary(
        from_date=from_date,
        to_date=to_date,
        branch=None,
        employee=employee,
        page=1,
        page_size=MAXIMUM_PAGE_SIZE,
    )
    return {
        "employee": employee,
        "employee_name": frappe.db.get_value("Employee", employee, "employee_name"),
        **summary,
    }
