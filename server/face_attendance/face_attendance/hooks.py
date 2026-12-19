app_name = "face_attendance"
app_title = "Face Attendance"
app_publisher = "Nishant Bhickta"
app_description = "Offline-first face attendance device management for Frappe HR"
app_email = "nishant.bhickta@gmail.com"
app_license = "MIT"

required_apps = ["hrms"]

doctype_js = {"Employee": "public/js/employee.js"}

portal_menu_items = [
    {"title": "Face registration", "route": "/face-registration"},
    {"title": "My attendance", "route": "/my-attendance"},
    {"title": "Pending face registrations", "route": "/face-registrations", "role": "HR Manager"},
]

after_install = "face_attendance.setup.install.after_install"
after_migrate = "face_attendance.setup.install.after_migrate"

scheduler_events = {
    "cron": {
        "* * * * *": [
            "face_attendance.tasks.reconcile_pending_checkins",
            "face_attendance.integrations.webhook.process_due_deliveries",
        ],
    },
    "hourly": ["face_attendance.tasks.purge_expired_events"],
    "daily": [
        "face_attendance.tasks.expire_provisioning_tokens",
        "face_attendance.tasks.verify_roster_versions",
        "face_attendance.tasks.prune_rejected_sequences",
    ],
}

doc_events = {
    "Face Attendance Event": {
        "before_cancel": "face_attendance.immutability.reject_mutation",
        "on_trash": "face_attendance.immutability.reject_mutation",
    },
    "Employee": {
        "on_update": (
            "face_attendance.face_attendance.doctype.biometric_template."
            "biometric_template.on_employee_update"
        ),
    },
}
