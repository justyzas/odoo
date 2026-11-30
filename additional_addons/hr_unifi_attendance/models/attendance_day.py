import logging
from collections import defaultdict
from datetime import datetime, time, timedelta

import pytz
from markupsafe import Markup

from odoo import api, fields, models
from odoo.exceptions import AccessError

_logger = logging.getLogger(__name__)

STATUSES = [
    ("present", "Present"),
    ("absent", "Absent"),
    ("excused", "Excused"),
    ("holiday", "Public holiday / leave"),
    ("non_working", "Non-working day"),
    ("pending", "Pending"),
]


def _daterange(date_from, date_to):
    day = date_from
    while day <= date_to:
        yield day
        day += timedelta(days=1)


class AttendanceDay(models.Model):
    _name = "attendance.day"
    _description = "Daily Attendance (UniFi)"
    _order = "date desc, employee_id"
    _rec_name = "employee_id"

    employee_id = fields.Many2one("hr.employee", required=True, index=True, readonly=True, ondelete="cascade")
    department_id = fields.Many2one("hr.department", readonly=True, index=True)
    calendar_id = fields.Many2one("resource.calendar", "Working Schedule", readonly=True)
    date = fields.Date(required=True, index=True, readonly=True)
    status = fields.Selection(STATUSES, required=True, readonly=True, index=True)
    first_seen = fields.Datetime(readonly=True)
    last_seen = fields.Datetime(readonly=True)
    event_count = fields.Integer("Events", readonly=True)
    span_hours = fields.Float(
        "First–last span (h)", compute="_compute_span_hours", store=True,
        help="Time between the first and the last event of the day. Not worked time.",
    )
    exception_id = fields.Many2one("attendance.exception", readonly=True, ondelete="set null")
    shift_type_id = fields.Many2one(
        "attendance.shift.type", "Shift", readonly=True, ondelete="set null",
        help="Planned shift from the shift roster. Empty when the working schedule applies.",
    )
    alerted = fields.Boolean(
        "Absence Reported", readonly=True, copy=False,
        help="Set once the employee was included in the absence e-mail for this day.",
    )

    _employee_date_uniq = models.Constraint(
        "unique (employee_id, date)",
        "There is already an attendance day for this employee and date.",
    )

    @api.depends("first_seen", "last_seen")
    def _compute_span_hours(self):
        for day in self:
            if day.first_seen and day.last_seen:
                day.span_hours = (day.last_seen - day.first_seen).total_seconds() / 3600
            else:
                day.span_hours = 0.0

    def action_view_events(self):
        self.ensure_one()
        tz = self.employee_id._unifi_tz()
        start = tz.localize(datetime.combine(self.date, time.min)).astimezone(pytz.utc).replace(tzinfo=None)
        action = self.env["ir.actions.act_window"]._for_xml_id("hr_unifi_attendance.unifi_event_action")
        action["domain"] = [
            ("employee_id", "=", self.employee_id.id),
            ("timestamp", ">=", start),
            ("timestamp", "<", start + timedelta(days=1)),
        ]
        action["context"] = {}
        return action

    def action_create_exception(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "res_model": "attendance.exception",
            "view_mode": "form",
            "target": "new",
            "context": {
                "default_employee_id": self.employee_id.id,
                "default_date_from": self.date,
                "default_date_to": self.date,
            },
        }

    # ------------------------------------------------------------------
    # Status computation
    # ------------------------------------------------------------------

    @api.model
    def _recompute_days(self, employees, date_from, date_to, now=None):
        """(Re)build the attendance days of tracked employees for a date range.

        Rules, in order: any presence event → present; active exception →
        excused. Then the shift roster, when the employee has a shift that day:
        day off → non_working, excused absence → excused, holiday → holiday,
        working shift → pending before its check time today, else absent.
        Without a roster day the working schedule applies: no planned work →
        non_working; planned work fully covered by leave / public holiday →
        holiday; today before the schedule's check time → pending; otherwise
        absent. Non-working days without events get no record.
        """
        now = now or fields.Datetime.now()
        self = self.sudo()
        for employee in employees.sudo().filtered("unifi_user_id"):
            tz = employee._unifi_tz()
            local_now = pytz.utc.localize(now).astimezone(tz)
            today = local_now.date()
            hour_now = local_now.hour + local_now.minute / 60
            last = min(date_to, today)
            if last < date_from:
                continue
            calendar = employee.resource_calendar_id or employee.company_id.resource_calendar_id
            start = tz.localize(datetime.combine(date_from, time.min))
            end = tz.localize(datetime.combine(last + timedelta(days=1), time.min))

            planned_dates, work_dates = set(), set()
            if calendar:
                resource = employee.resource_id
                planned = calendar._attendance_intervals_batch(start, end, resources=resource, tz=tz)[resource.id]
                work = calendar._work_intervals_batch(start, end, resources=resource, tz=tz)[resource.id]
                planned_dates = {s.astimezone(tz).date() for s, _e, _r in planned}
                work_dates = {s.astimezone(tz).date() for s, _e, _r in work}

            seen = defaultdict(list)
            events = self.env["unifi.event"].search([
                ("employee_id", "=", employee.id),
                ("is_presence", "=", True),
                ("timestamp", ">=", start.astimezone(pytz.utc).replace(tzinfo=None)),
                ("timestamp", "<", end.astimezone(pytz.utc).replace(tzinfo=None)),
            ], order="timestamp")
            for event in events:
                seen[pytz.utc.localize(event.timestamp).astimezone(tz).date()].append(event.timestamp)

            exceptions = self.env["attendance.exception"].search([
                ("employee_id", "=", employee.id),
                ("date_from", "<=", last),
                ("date_to", ">=", date_from),
            ], order="date_from desc")
            roster = {r.date: r.shift_type_id for r in self.env["attendance.roster"].search([
                ("employee_id", "=", employee.id),
                ("date", ">=", date_from),
                ("date", "<=", last),
            ])}
            existing = {d.date: d for d in self.search([
                ("employee_id", "=", employee.id),
                ("date", ">=", date_from),
                ("date", "<=", last),
            ])}
            calendar_check = calendar.unifi_check_time if calendar else 8.75

            to_create = []
            for day in _daterange(date_from, last):
                stamps = seen.get(day, [])
                exception = next((e for e in exceptions if e.date_from <= day <= e.date_to), exceptions[:0])
                shift = roster.get(day)
                if stamps:
                    status = "present"
                elif exception:
                    status = "excused"
                elif shift:
                    if shift.kind == "work":
                        status = "pending" if day == today and hour_now < shift.check_time else "absent"
                    else:
                        status = {"off": "non_working", "excused": "excused", "holiday": "holiday"}[shift.kind]
                elif day not in planned_dates:
                    status = "non_working"
                elif day not in work_dates:
                    status = "holiday"
                elif day == today and hour_now < calendar_check:
                    status = "pending"
                else:
                    status = "absent"
                vals = {
                    "status": status,
                    "department_id": employee.department_id.id,
                    "calendar_id": calendar.id if calendar else False,
                    "first_seen": stamps[0] if stamps else False,
                    "last_seen": stamps[-1] if stamps else False,
                    "event_count": len(stamps),
                    "exception_id": exception.id if exception else False,
                    "shift_type_id": shift.id if shift else False,
                }
                record = existing.get(day)
                if record:
                    record.write(vals)
                elif status != "non_working":
                    to_create.append(dict(vals, employee_id=employee.id, date=day))
            if to_create:
                self.create(to_create)

    @api.model
    def _tracked_employees(self):
        return self.env["hr.employee"].sudo().search([("unifi_user_id", "!=", False)])

    # ------------------------------------------------------------------
    # Weekly matrix (client action hr_unifi_attendance.attendance_matrix)
    # ------------------------------------------------------------------

    @api.model
    def get_matrix(self, date_from, date_to, department_id=False):
        """Employees × days for the matrix view.

        Returns dates, departments (for the filter) and one row per tracked
        employee with a cell per date: status, local first/last time, event
        count and the attendance.day id.
        """
        self.check_access("read")
        date_from = fields.Date.to_date(date_from)
        date_to = fields.Date.to_date(date_to)
        employees = self._tracked_employees()
        departments = employees.department_id.sorted("name")
        if department_id:
            employees = employees.filtered(lambda e: e.department_id.id == department_id)
        days = self.sudo().search([
            ("employee_id", "in", employees.ids),
            ("date", ">=", date_from),
            ("date", "<=", date_to),
        ])
        by_key = {(d.employee_id.id, d.date): d for d in days}
        shifts = {(r.employee_id.id, r.date): r.shift_type_id for r in self.env["attendance.roster"].sudo().search([
            ("employee_id", "in", employees.ids),
            ("date", ">=", date_from),
            ("date", "<=", date_to),
        ])}
        dates = list(_daterange(date_from, date_to))

        def local_time(employee, value):
            if not value:
                return False
            return pytz.utc.localize(value).astimezone(employee._unifi_tz()).strftime("%H:%M")

        rows = []
        for employee in employees.sorted(lambda e: (e.department_id.name or "", e.name or "")):
            cells = {}
            totals = defaultdict(int)
            for day in dates:
                record = by_key.get((employee.id, day))
                shift = shifts.get((employee.id, day))
                if not record and not shift:
                    continue
                cell = {
                    "id": False,
                    "status": False,
                    "shift": shift.code if shift and shift.kind != "off" else False,
                    "shift_name": shift.display_name if shift else False,
                }
                if record:
                    totals[record.status] += 1
                    cell.update({
                        "id": record.id,
                        "status": record.status,
                        "first": local_time(employee, record.first_seen),
                        "last": local_time(employee, record.last_seen),
                        "count": record.event_count,
                        "exception": record.exception_id.display_name or False,
                    })
                cells[fields.Date.to_string(day)] = cell
            rows.append({
                "employee_id": employee.id,
                "name": employee.name,
                "department": employee.department_id.name or "",
                "cells": cells,
                "totals": dict(totals),
            })
        return {
            "dates": [fields.Date.to_string(d) for d in dates],
            "departments": [{"id": d.id, "name": d.name} for d in departments],
            "rows": rows,
            "can_manage": self.env.user.has_group("hr_unifi_attendance.group_unifi_attendance_manager"),
        }

    @api.model
    def action_recompute_range(self, date_from, date_to):
        """Rebuild the days of all tracked employees (matrix 'Recompute' button)."""
        if not self.env.user.has_group("hr_unifi_attendance.group_unifi_attendance_manager"):
            raise AccessError(self.env._("Only UniFi Attendance managers can recompute attendance."))
        self._recompute_days(
            self._tracked_employees(), fields.Date.to_date(date_from), fields.Date.to_date(date_to),
        )
        return True

    # ------------------------------------------------------------------
    # Absence check (cron every 15 minutes)
    # ------------------------------------------------------------------

    @api.model
    def _due_employees(self, employees, now):
        """Employees whose check time today has passed: the rostered shift's
        check time, or the working schedule's when there is no roster day.
        Returns {employee: local today}."""
        rosters = self.env["attendance.roster"].sudo().search([
            ("employee_id", "in", employees.ids),
            ("date", ">=", (now - timedelta(days=1)).date()),
            ("date", "<=", (now + timedelta(days=1)).date()),
        ])
        by_key = {(r.employee_id.id, r.date): r for r in rosters}
        due = {}
        for employee in employees:
            local_now = pytz.utc.localize(now).astimezone(employee._unifi_tz())
            today = local_now.date()
            roster = by_key.get((employee.id, today))
            if roster:
                if roster.kind != "work":
                    check_time = 0.0
                else:
                    check_time = roster.shift_type_id.check_time
            else:
                calendar = employee.resource_calendar_id or employee.company_id.resource_calendar_id
                check_time = calendar.unifi_check_time if calendar else 8.75
            if local_now.hour + local_now.minute / 60 >= check_time:
                due[employee] = today
        return due

    @api.model
    def _cron_morning_check(self, now=None):
        """Turn days into absences once the check time has passed and e-mail them.

        Each run rebuilds today for employees whose check time (shift or
        working schedule) has passed and whose day is still missing or
        pending, plus any older day left pending. New absences are reported
        once (``alerted``), so evening shifts get their own e-mail.
        """
        now = now or fields.Datetime.now()
        self = self.sudo()
        employees = self._tracked_employees()
        if not employees:
            return
        due = self._due_employees(employees, now)

        current = {(d.employee_id.id, d.date): d for d in self.search([
            ("employee_id", "in", [e.id for e in due]),
            ("date", "in", list(set(due.values()))),
        ])}
        stale = [e for e, today in due.items()
                 if (e.id, today) not in current or current[(e.id, today)].status == "pending"]
        for employee in stale:
            self._recompute_days(employee, due[employee], due[employee], now=now)

        oldest_today = min(due.values()) if due else fields.Date.context_today(self)
        left_pending = self.search([("status", "=", "pending"), ("date", "<", oldest_today),
                                    ("employee_id", "in", employees.ids)])
        for employee in left_pending.employee_id:
            first = min(left_pending.filtered(lambda d: d.employee_id == employee).mapped("date"))
            self._recompute_days(employee, first, oldest_today, now=now)

        absent = self.search([
            ("employee_id", "in", [e.id for e in due]),
            ("date", "in", list(set(due.values()))),
            ("status", "=", "absent"),
            ("alerted", "=", False),
        ]).filtered(lambda d: due.get(d.employee_id) == d.date)
        if not absent:
            return
        alerts_enabled = self.env["ir.config_parameter"].get_param("hr_unifi_attendance.alert_enabled") == "True"
        if alerts_enabled:
            absent._send_absence_digest(min(absent.mapped("date")))
        absent.alerted = True

    def _send_absence_digest(self, day):
        group = self.env.ref("hr_unifi_attendance.group_unifi_attendance_manager", raise_if_not_found=False)
        recipients = group.sudo().user_ids.partner_id.filtered("email") if group else self.env["res.partner"]
        if not recipients:
            _logger.info("UniFi absence check: %s absent, but no manager with an e-mail to notify", len(self))
            return
        rows = Markup("").join(
            Markup("<tr><td>%s</td><td>%s</td><td>%s</td></tr>") % (
                d.employee_id.name, d.department_id.name or "",
                d.shift_type_id.display_name or d.calendar_id.name or "",
            )
            for d in self.sorted(lambda d: (d.department_id.name or "", d.employee_id.name or ""))
        )
        body = Markup(
            "<p>%s</p><table border='1' cellpadding='4' style='border-collapse:collapse'>"
            "<tr><th>%s</th><th>%s</th><th>%s</th></tr>%s</table>"
        ) % (
            self.env._("No UniFi gate/barrier event and no exception on %(day)s:", day=day),
            self.env._("Employee"), self.env._("Department"), self.env._("Shift / schedule"), rows,
        )
        self.env["mail.mail"].sudo().create({
            "subject": self.env._("Attendance %(day)s: %(count)s without a UniFi event", day=day, count=len(self)),
            "body_html": body,
            "recipient_ids": [(6, 0, recipients.ids)],
            "auto_delete": True,
        })
        _logger.info("UniFi absence check: digest of %s absent sent to %s recipients", len(self), len(recipients))
