from datetime import timedelta

import pytz

from odoo import fields, models

from .attendance_day import STATUSES

DEFAULT_TZ = "Europe/Vilnius"


class HrEmployee(models.Model):
    _inherit = "hr.employee"

    unifi_user_id = fields.Many2one(
        "unifi.user", "UniFi User", index="btree_not_null", copy=False,
        help="UniFi Access user whose gate/barrier events count as this employee's presence.",
    )

    unifi_today_status = fields.Selection(
        STATUSES, string="Today (UniFi)", compute="_compute_unifi_today",
        search="_search_unifi_today_status",
    )
    unifi_today_first_seen = fields.Datetime("First Seen Today", compute="_compute_unifi_today")

    _unifi_user_uniq = models.Constraint(
        "unique (unifi_user_id)",
        "This UniFi user is already linked to another employee.",
    )

    def _unifi_today_days(self, domain=None):
        today = fields.Date.context_today(self)
        return self.env["attendance.day"].sudo().search(
            [("date", "=", today)] + (domain or []) + ([("employee_id", "in", self.ids)] if self else [])
        )

    def _compute_unifi_today(self):
        days = {d.employee_id.id: d for d in self._unifi_today_days()}
        for employee in self:
            day = days.get(employee.id)
            employee.unifi_today_status = day.status if day else False
            employee.unifi_today_first_seen = day.first_seen if day else False

    def _search_unifi_today_status(self, operator, value):
        if operator not in ("=", "in"):
            return NotImplemented
        values = [value] if operator == "=" else list(value)
        days = self.browse()._unifi_today_days([("status", "in", values)])
        return [("id", "in", days.employee_id.ids)]

    def _unifi_tz(self):
        self.ensure_one()
        calendar = self.resource_calendar_id or self.company_id.resource_calendar_id
        return pytz.timezone(self.tz or calendar.tz or DEFAULT_TZ)

    def write(self, vals):
        res = super().write(vals)
        if "unifi_user_id" in vals:
            self.sudo()._unifi_rebuild_days()
        return res

    def _unifi_rebuild_days(self):
        """After (re)linking a UniFi user, rebuild the days covered by its events."""
        Day = self.env["attendance.day"]
        for employee in self:
            Day.search([("employee_id", "=", employee.id)]).unlink()
            if not employee.unifi_user_id:
                continue
            events = self.env["unifi.event"].search(
                [("employee_id", "=", employee.id), ("is_presence", "=", True)], order="timestamp",
            )
            tz = employee._unifi_tz()
            today = pytz.utc.localize(fields.Datetime.now()).astimezone(tz).date()
            date_from = (
                pytz.utc.localize(events[0].timestamp).astimezone(tz).date()
                if events else today - timedelta(days=1)
            )
            Day._recompute_days(employee, date_from, today)
