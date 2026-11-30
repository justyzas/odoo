"""Import a monthly shift roster from an Excel sheet.

Expected layout (as kept by Armetlina, e.g. "Grafikas 10 mėn..xlsx"):

    2026 spalis                                  <- title with year and month
    Vardas, Pavardė | 1 | 2 | 3 | ... | 31       <- header: day numbers
    Andrius Grinbergas | II | II |  |  | I | ... <- one row per employee
    ...
    IA pamaina - 6:00 - 14:30                    <- legend rows (no codes) are skipped

Empty cells are days off. Codes are matched to attendance.shift.type codes.
"""

import base64
import calendar
import io
import json
import re
from collections import Counter
from datetime import date

from odoo import api, fields, models
from odoo.exceptions import UserError

from ..models.unifi_user import normalize_name

LT_MONTHS = {
    "sausis": 1, "sausio": 1,
    "vasaris": 2, "vasario": 2,
    "kovas": 3, "kovo": 3,
    "balandis": 4, "balandzio": 4,
    "geguze": 5, "geguzes": 5,
    "birzelis": 6, "birzelio": 6,
    "liepa": 7, "liepos": 7,
    "rugpjutis": 8, "rugpjucio": 8,
    "rugsejis": 9, "rugsejo": 9,
    "spalis": 10, "spalio": 10,
    "lapkritis": 11, "lapkricio": 11,
    "gruodis": 12, "gruodzio": 12,
}


def name_key(name):
    """Order-insensitive name key: 'Pavardė Vardas' matches 'Vardas Pavardė'."""
    return " ".join(sorted(normalize_name(name).split()))


def _day_number(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)) and float(value).is_integer():
        return int(value)
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None


def _cell_code(value):
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return str(value).strip().upper()


def parse_period(texts):
    """Find (year, month) in title texts such as '2026 spalis' or 'Spalis 2026 m.'."""
    for text in texts:
        norm = normalize_name(str(text))
        year = re.search(r"\b(20\d\d)\b", norm)
        if not year:
            continue
        for word in re.findall(r"[a-z]+", norm):
            if word in LT_MONTHS:
                return int(year.group(1)), LT_MONTHS[word]
    return None


def parse_roster_rows(rows):
    """Parse sheet rows (lists of cell values).

    Returns (period, lines): period is (year, month) or None; lines is a list
    of {"row", "name", "cells": {day: code}} for rows that carry at least one code.
    """
    header_idx, day_cols, name_col = None, {}, 0
    for idx, row in enumerate(rows):
        numbers = {col: _day_number(v) for col, v in enumerate(row)}
        days = {col: n for col, n in numbers.items() if n and 1 <= n <= 31}
        if 1 in days.values() and len(days) >= 28:
            header_idx, day_cols = idx, days
            first_day_col = min(col for col, n in days.items() if n == 1)
            name_col = next(
                (col for col in range(first_day_col) if isinstance(row[col], str) and row[col].strip()),
                max(first_day_col - 1, 0),
            )
            break
    if header_idx is None:
        raise UserError("The sheet has no header row with day numbers 1, 2, 3 …")

    titles = [v for row in rows[:header_idx] for v in row if isinstance(v, str)]
    period = parse_period(titles)

    lines = []
    for idx in range(header_idx + 1, len(rows)):
        row = rows[idx]
        name = row[name_col] if name_col < len(row) else None
        if not isinstance(name, str) or not name.strip():
            continue
        cells = {day: _cell_code(row[col]) for col, day in day_cols.items() if col < len(row)}
        if not any(cells.values()):
            continue  # legend or empty row
        lines.append({"row": idx + 1, "name": " ".join(name.split()), "cells": cells})
    return period, lines


def read_xlsx_rows(content):
    try:
        import openpyxl
    except ImportError as e:
        raise UserError("The Python library openpyxl is required to import Excel files.") from e
    try:
        workbook = openpyxl.load_workbook(io.BytesIO(content), data_only=True, read_only=True)
    except Exception as e:
        raise UserError(f"Cannot read the file as an Excel (.xlsx) workbook: {e}") from e
    sheet = workbook.worksheets[0]
    return [list(row) for row in sheet.iter_rows(values_only=True)]


class AttendanceRosterImport(models.TransientModel):
    _name = "attendance.roster.import"
    _description = "Import Shift Roster"

    file = fields.Binary("Excel File", required=True)
    filename = fields.Char()
    period = fields.Date("Month", help="Any day of the month the roster is for. Read from the sheet title.")
    state = fields.Selection([("upload", "Upload"), ("preview", "Preview")], default="upload")
    line_ids = fields.One2many("attendance.roster.import.line", "wizard_id")

    def _reopen(self):
        return {
            "type": "ir.actions.act_window",
            "res_model": self._name,
            "res_id": self.id,
            "view_mode": "form",
            "target": "new",
            "name": self.env._("Import Shift Roster"),
        }

    def action_preview(self):
        self.ensure_one()
        period, parsed = parse_roster_rows(read_xlsx_rows(base64.b64decode(self.file)))
        if period:
            self.period = date(period[0], period[1], 1)
        if not parsed:
            raise UserError(self.env._("No employee rows with shift codes were found."))

        employees = self.env["hr.employee"].search([])
        by_key = {}
        for employee in employees:
            by_key.setdefault(name_key(employee.name), self.env["hr.employee"])
            by_key[name_key(employee.name)] |= employee
        shift_codes = set(self.env["attendance.shift.type"]._by_code())

        self.line_ids.unlink()
        lines = []
        for item in parsed:
            matches = by_key.get(name_key(item["name"]), self.env["hr.employee"])
            issues = []
            if not matches:
                issues.append(self.env._("employee not found"))
            elif len(matches) > 1:
                issues.append(self.env._("several employees with this name"))
            unknown = sorted({c for c in item["cells"].values() if c and c not in shift_codes})
            if unknown:
                issues.append(self.env._("unknown codes: %s", ", ".join(unknown)))
            counts = Counter(c for c in item["cells"].values() if c)
            lines.append({
                "wizard_id": self.id,
                "row": item["row"],
                "name": item["name"],
                "employee_id": matches.id if len(matches) == 1 else False,
                "codes": ", ".join(f"{code}×{n}" for code, n in sorted(counts.items())),
                "issue": "; ".join(issues),
                "cells_json": json.dumps(item["cells"]),
            })
        self.env["attendance.roster.import.line"].create(lines)
        self.state = "preview"
        return self._reopen()

    def action_back(self):
        self.ensure_one()
        self.line_ids.unlink()
        self.state = "upload"
        return self._reopen()

    def action_import(self):
        self.ensure_one()
        if not self.period:
            raise UserError(self.env._("Set the month the roster is for."))
        year, month = self.period.year, self.period.month
        last_day = calendar.monthrange(year, month)[1]
        date_from, date_to = date(year, month, 1), date(year, month, last_day)

        shifts = self.env["attendance.shift.type"]._by_code()
        day_off = self.env["attendance.shift.type"]._day_off()
        if not day_off:
            raise UserError(self.env._("Create a shift type of kind 'Day off' first; it is used for empty cells."))

        lines = self.line_ids.filtered("employee_id")
        duplicates = [e.name for e, n in Counter(lines.mapped("employee_id")).items() if n > 1]
        if duplicates:
            raise UserError(self.env._("These employees appear on several rows: %s", ", ".join(duplicates)))
        unknown = sorted({
            code for line in lines for code in json.loads(line.cells_json).values()
            if code and code not in shifts
        })
        if unknown:
            raise UserError(self.env._(
                "Unknown shift codes: %s. Add them under Configuration → Shift Types and preview again.",
                ", ".join(unknown),
            ))

        Roster = self.env["attendance.roster"].with_context(unifi_skip_recompute=True)
        Roster.search([
            ("employee_id", "in", lines.employee_id.ids),
            ("date", ">=", date_from),
            ("date", "<=", date_to),
        ]).unlink()
        vals_list = []
        for line in lines:
            cells = {int(day): code for day, code in json.loads(line.cells_json).items()}
            for day in range(1, last_day + 1):
                code = cells.get(day, "")
                shift = shifts[code] if code else day_off
                vals_list.append({
                    "employee_id": line.employee_id.id,
                    "date": date(year, month, day),
                    "shift_type_id": shift.id,
                })
        Roster.create(vals_list)
        self.env["attendance.day"]._recompute_days(lines.employee_id, date_from, date_to)

        skipped = len(self.line_ids) - len(lines)
        message = self.env._(
            "%(count)s employees imported for %(month)s.", count=len(lines), month=date_from.strftime("%Y-%m"),
        )
        if skipped:
            message += " " + self.env._("%s rows without an employee were skipped.", skipped)
        action = self.env["ir.actions.act_window"]._for_xml_id("hr_unifi_attendance.attendance_roster_action")
        action["domain"] = [("date", ">=", date_from), ("date", "<=", date_to)]
        action["context"] = {}
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {"message": message, "type": "success", "sticky": False, "next": action},
        }


class AttendanceRosterImportLine(models.TransientModel):
    _name = "attendance.roster.import.line"
    _description = "Import Shift Roster Line"
    _order = "row"

    wizard_id = fields.Many2one("attendance.roster.import", required=True, ondelete="cascade")
    row = fields.Integer(readonly=True)
    name = fields.Char("Name in file", readonly=True)
    employee_id = fields.Many2one("hr.employee")
    codes = fields.Char(readonly=True)
    issue = fields.Char(readonly=True)
    cells_json = fields.Text(readonly=True)

    @api.onchange("employee_id")
    def _onchange_employee_id(self):
        if self.employee_id and self.issue:
            self.issue = "; ".join(
                part for part in self.issue.split("; ")
                if part not in (self.env._("employee not found"), self.env._("several employees with this name"))
            )
