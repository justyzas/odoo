from odoo import api, fields, models
from odoo.exceptions import ValidationError


class AttendanceException(models.Model):
    _name = "attendance.exception"
    _description = "Attendance Exception"
    _inherit = ["mail.thread"]
    _order = "date_from desc, id desc"

    employee_id = fields.Many2one("hr.employee", required=True, index=True, tracking=True)
    department_id = fields.Many2one(related="employee_id.department_id", store=True)
    date_from = fields.Date("From", required=True, default=fields.Date.context_today, tracking=True)
    date_to = fields.Date(
        "To", required=True, default=fields.Date.context_today, tracking=True,
        help="Exceptions always end: open-ended absences would silence alerts forever.",
    )
    reason = fields.Selection(
        [
            ("vacation", "Vacation"),
            ("sick", "Sick leave"),
            ("business_trip", "Business trip"),
            ("remote", "Remote work"),
            ("forgot_phone", "Forgot phone / no scan"),
            ("other", "Other"),
        ],
        required=True, default="other", tracking=True,
    )
    note = fields.Char()

    @api.constrains("date_from", "date_to")
    def _check_dates(self):
        for exc in self:
            if exc.date_to < exc.date_from:
                raise ValidationError(self.env._("The end date cannot be before the start date."))

    @api.depends("employee_id", "date_from", "date_to", "reason")
    def _compute_display_name(self):
        reasons = dict(self._fields["reason"]._description_selection(self.env))
        for exc in self:
            exc.display_name = f"{exc.employee_id.name or ''}: {reasons.get(exc.reason, '')} {exc.date_from} – {exc.date_to}"

    def _recompute_days(self, ranges=None):
        Day = self.env["attendance.day"]
        for employee, date_from, date_to in ranges or [(e.employee_id, e.date_from, e.date_to) for e in self]:
            Day._recompute_days(employee, date_from, date_to)

    @api.model_create_multi
    def create(self, vals_list):
        exceptions = super().create(vals_list)
        exceptions._recompute_days()
        return exceptions

    def write(self, vals):
        before = [(e.employee_id, e.date_from, e.date_to) for e in self]
        res = super().write(vals)
        if {"employee_id", "date_from", "date_to"} & set(vals):
            self._recompute_days(before)
            self._recompute_days()
        return res

    def unlink(self):
        ranges = [(e.employee_id, e.date_from, e.date_to) for e in self]
        res = super().unlink()
        self.env["attendance.exception"]._recompute_days(ranges)
        return res
