from collections import defaultdict

from odoo import api, fields, models

SHIFT_KINDS = [
    ("work", "Working shift"),
    ("excused", "Absence (excused)"),
    ("holiday", "Holiday"),
    ("off", "Day off"),
]


class AttendanceShiftType(models.Model):
    """A code used in the monthly shift roster (e.g. I, II, IA, A, L)."""

    _name = "attendance.shift.type"
    _description = "Shift Type"
    _order = "sequence, code"

    name = fields.Char(required=True)
    code = fields.Char(
        required=True,
        help="Code as written in the roster file. Day off is used for empty cells.",
    )
    kind = fields.Selection(SHIFT_KINDS, required=True, default="work")
    hour_from = fields.Float("Starts", help="Local start time of a working shift.")
    hour_to = fields.Float("Ends", help="Local end time of a working shift.")
    check_time = fields.Float(
        "Attendance Check Time", compute="_compute_check_time", store=True, readonly=False,
        help="Local time after which an employee on this shift without a UniFi event is reported absent.",
    )
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)

    _code_uniq = models.Constraint("unique (code)", "Shift codes must be unique.")

    @api.depends("hour_from", "kind")
    def _compute_check_time(self):
        for shift in self:
            shift.check_time = min(shift.hour_from + 0.75, 23.99) if shift.kind == "work" else 0.0

    @api.depends("code", "name")
    def _compute_display_name(self):
        for shift in self:
            shift.display_name = f"{shift.code} – {shift.name}" if shift.code else shift.name

    @staticmethod
    def _clean_code(code):
        return (code or "").strip().upper()

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if "code" in vals:
                vals["code"] = self._clean_code(vals["code"])
        return super().create(vals_list)

    def write(self, vals):
        if "code" in vals:
            vals["code"] = self._clean_code(vals["code"])
        return super().write(vals)

    @api.model
    def _by_code(self):
        return {shift.code: shift for shift in self.search([])}

    @api.model
    def _day_off(self):
        return self.search([("kind", "=", "off")], limit=1)


class AttendanceRoster(models.Model):
    """Planned shift of one employee on one day. Overrides the working schedule."""

    _name = "attendance.roster"
    _description = "Shift Roster Day"
    _order = "date desc, employee_id"
    _rec_name = "employee_id"

    employee_id = fields.Many2one("hr.employee", required=True, index=True, ondelete="cascade")
    department_id = fields.Many2one(related="employee_id.department_id", store=True)
    date = fields.Date(required=True, index=True)
    shift_type_id = fields.Many2one("attendance.shift.type", "Shift", required=True, ondelete="restrict")
    kind = fields.Selection(related="shift_type_id.kind", store=True)

    _employee_date_uniq = models.Constraint(
        "unique (employee_id, date)",
        "An employee can have only one shift per day.",
    )

    def _ranges(self):
        ranges = defaultdict(list)
        for line in self:
            ranges[line.employee_id].append(line.date)
        return {emp: (min(dates), max(dates)) for emp, dates in ranges.items()}

    @api.model
    def _recompute_ranges(self, ranges):
        if self.env.context.get("unifi_skip_recompute"):
            return
        Day = self.env["attendance.day"]
        for employee, (date_from, date_to) in ranges.items():
            Day._recompute_days(employee, date_from, date_to)

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        self._recompute_ranges(lines._ranges())
        return lines

    def write(self, vals):
        before = self._ranges()
        res = super().write(vals)
        self._recompute_ranges(before)
        self._recompute_ranges(self._ranges())
        return res

    def unlink(self):
        ranges = self._ranges()
        res = super().unlink()
        self._recompute_ranges(ranges)
        return res
