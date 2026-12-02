{
    "name": "UniFi Attendance",
    "version": "19.0.1.0.0",
    "category": "Human Resources/Attendances",
    "summary": "Record daily employee presence from UniFi Access gate and barrier events",
    "description": """
Pulls door-opening events from the UniFi Access API and derives a daily
attendance status per employee: any granted access event during the day means
the employee was at work. Working days come from the employee's working
schedule (resource.calendar) and public holidays; short absences are recorded
as attendance exceptions. A morning check e-mails the list of employees
without any event to the attendance managers.
""",
    "author": "SEFU, MB developers",
    "license": "LGPL-3",
    "depends": ["hr", "mail"],
    "external_dependencies": {"python": ["requests", "openpyxl"]},
    "data": [
        "security/hr_unifi_attendance_security.xml",
        "security/ir.model.access.csv",
        "data/ir_cron_data.xml",
        "data/attendance_shift_type_data.xml",
        "views/unifi_user_views.xml",
        "views/unifi_event_views.xml",
        "views/attendance_day_views.xml",
        "views/attendance_exception_views.xml",
        "views/attendance_roster_views.xml",
        "views/hr_employee_views.xml",
        "views/resource_calendar_views.xml",
        "views/res_config_settings_views.xml",
        "views/hr_unifi_attendance_menus.xml",
    ],
    "assets": {
        "web.assets_backend": [
            "hr_unifi_attendance/static/src/**/*",
        ],
    },
    "post_init_hook": "post_init_hook",
    "installable": True,
    "application": True,
}
