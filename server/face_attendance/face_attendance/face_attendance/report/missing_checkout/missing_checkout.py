import frappe
from frappe import _
from frappe.utils import add_days, getdate

from face_attendance import paging as paging_helpers

MAXIMUM_WINDOW_DAYS = 92


def execute(filters=None):
    filters = filters or {}
    columns = [
        {
            "label": _("Employee"),
            "fieldname": "employee",
            "fieldtype": "Link",
            "options": "Employee",
            "width": 130,
        },
        {"label": _("Employee Name"), "fieldname": "employee_name", "fieldtype": "Data", "width": 200},
        {"label": _("Date"), "fieldname": "day", "fieldtype": "Date", "width": 110},
        {"label": _("First In"), "fieldname": "first_in", "fieldtype": "Datetime", "width": 170},
        {"label": _("Last In"), "fieldname": "last_in", "fieldtype": "Datetime", "width": 170},
    ]
    from_date = getdate(filters.get("from_date")) if filters.get("from_date") else None
    to_date = getdate(filters.get("to_date")) if filters.get("to_date") else None
    if not from_date or not to_date:
        return columns, []
    try:
        paging_helpers.validate_window(from_date, to_date, MAXIMUM_WINDOW_DAYS)
    except ValueError as error:
        frappe.throw(_(str(error)))

    params = {"from_date": from_date, "to_date": add_days(to_date, 1)}
    conditions = ["ec.time >= %(from_date)s", "ec.time < %(to_date)s"]
    if filters.get("employee"):
        conditions.append("ec.employee = %(employee)s")
        params["employee"] = filters["employee"]
    if filters.get("branch"):
        conditions.append("d.branch_id = %(branch)s")
        params["branch"] = filters["branch"]
    where = " and ".join(conditions)

    data = frappe.db.sql(
        f"""
        select ec.employee,
               e.employee_name,
               date(ec.time) as day,
               min(case when ec.log_type = 'IN' then ec.time end) as first_in,
               max(case when ec.log_type = 'IN' then ec.time end) as last_in,
               sum(case when ec.log_type = 'OUT' then 1 else 0 end) as out_count
        from `tabEmployee Checkin` ec
        inner join `tabEmployee` e on e.name = ec.employee
        left join `tabAttendance Device` d on d.name = ec.device_id
        where {where}
        group by ec.employee, e.employee_name, date(ec.time)
        having out_count = 0
        order by day desc, e.employee_name asc
        """,
        params,
        as_dict=True,
    )
    for row in data:
        row.pop("out_count", None)
    return columns, data
