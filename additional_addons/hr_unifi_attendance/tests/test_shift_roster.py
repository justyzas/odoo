import base64
import io
from datetime import date, datetime
from unittest.mock import patch

import pytz

from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged

from odoo.addons.hr_unifi_attendance.wizard.roster_import import parse_period, parse_roster_rows

from .test_unifi_attendance import VILNIUS, hit

# November 2026: Mon 16 .. Sun 22, no LT public holidays that week.
MON, TUE, WED, THU, FRI = (date(2026, 11, d) for d in range(16, 21))


def utc(local_dt):
    return VILNIUS.localize(local_dt).astimezone(pytz.utc).replace(tzinfo=None)


def roster_rows(title="2026 lapkritis", people=None):
    """Rows laid out like Armetlina's 'Grafikas' sheet."""
    people = people or {}
    rows = [[title] + [None] * 31, [None] * 32, ["Vardas, Pavardė"] + list(range(1, 31)) + [None]]
    for name, codes in people.items():
        rows.append([name] + [codes.get(d) for d in range(1, 31)] + [None])
    rows += [[None] * 32, ["IA pamaina - 6:00 - 14:30"] + [None] * 31, ["S- šventės"] + [None] * 31]
    return rows


def xlsx(rows):
    import openpyxl
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    for row in rows:
        sheet.append(row)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return base64.b64encode(buffer.getvalue())


@tagged("post_install", "-at_install")
class TestShiftRoster(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.calendar = cls.env["resource.calendar"].create({
            "name": "Test 08:00-15:30",
            "tz": "Europe/Vilnius",
            "unifi_check_time": 8.75,
            "attendance_ids": [
                (0, 0, {"name": f"Day {d}", "dayofweek": str(d), "hour_from": 8.0, "hour_to": 15.5,
                        "day_period": "full_day"})
                for d in range(5)
            ],
        })

        def employee(name, unifi_id):
            user = cls.env["unifi.user"].create({"name": name, "unifi_id": unifi_id})
            return cls.env["hr.employee"].create({
                "name": name, "tz": "Europe/Vilnius",
                "resource_calendar_id": cls.calendar.id, "unifi_user_id": user.id,
            })

        cls.shifter = employee("Jonas Žilinskas-Test", "u-s1")
        cls.office = employee("Ona Biuro-Test", "u-s2")
        cls.Day = cls.env["attendance.day"]
        cls.Shift = cls.env["attendance.shift.type"]
        cls.codes = cls.Shift._by_code()

    def _day(self, employee, day):
        return self.Day.search([("employee_id", "=", employee.id), ("date", "=", day)])

    def _import(self, people, title="2026 lapkritis"):
        wizard = self.env["attendance.roster.import"].create({"file": xlsx(roster_rows(title, people))})
        wizard.action_preview()
        return wizard

    # ------------------------------------------------------------------

    def test_parse_period(self):
        self.assertEqual(parse_period(["2026 spalis"]), (2026, 10))
        self.assertEqual(parse_period(["Spalis 2026 m."]), (2026, 10))
        self.assertEqual(parse_period(["2026 m. lapkričio mėn. grafikas"]), (2026, 11))
        self.assertIsNone(parse_period(["Grafikas"]))

    def test_parse_rows(self):
        rows = roster_rows("2026 spalis", {"Deividas  Šemetulskis": {1: "I", 2: "ii", 5: " A "}})
        period, lines = parse_roster_rows(rows)
        self.assertEqual(period, (2026, 10))
        self.assertEqual(len(lines), 1, "legend rows without codes are skipped")
        self.assertEqual(lines[0]["name"], "Deividas Šemetulskis")
        self.assertEqual(lines[0]["cells"][1], "I")
        self.assertEqual(lines[0]["cells"][2], "II")
        self.assertEqual(lines[0]["cells"][5], "A")
        self.assertEqual(lines[0]["cells"][3], "")

    def test_parse_rows_without_header(self):
        with self.assertRaises(UserError):
            parse_roster_rows([["Vardas"], ["Jonas", "I"]])

    def test_default_shift_types(self):
        self.assertEqual(self.codes["II"].check_time, 14.75)
        self.assertEqual(self.codes["-"].kind, "off")
        shift = self.Shift.create({"code": " x1 ", "name": "Test", "hour_from": 10.0})
        self.assertEqual(shift.code, "X1")
        self.assertEqual(shift.check_time, 10.75)

    def test_import_preview_and_statuses(self):
        wizard = self._import({
            "Žilinskas-Test Jonas": {16: "II", 17: "I", 18: "A", 20: "S", 23: "II"},  # reversed order
            "Nežinomas Žmogus": {16: "I"},
        })
        self.assertEqual(wizard.period, date(2026, 11, 1))
        self.assertEqual(wizard.state, "preview")
        known, unknown = wizard.line_ids.sorted("row")
        self.assertEqual(known.employee_id, self.shifter)
        self.assertFalse(known.issue)
        self.assertIn("II×2", known.codes)
        self.assertFalse(unknown.employee_id)
        self.assertIn("not found", unknown.issue)

        with patch("odoo.fields.Datetime.now", return_value=datetime(2026, 11, 25, 12, 0)):
            wizard.action_import()
        roster = self.env["attendance.roster"].search([("employee_id", "=", self.shifter.id)])
        self.assertEqual(len(roster), 30, "every day of the month, empty cells as day off")
        self.assertEqual(roster.filtered(lambda r: r.date == THU).shift_type_id, self.codes["-"])

        self.Day._recompute_days(self.shifter, MON, FRI, now=datetime(2026, 11, 25, 12, 0))
        self.assertEqual(self._day(self.shifter, MON).status, "absent")
        self.assertEqual(self._day(self.shifter, MON).shift_type_id, self.codes["II"])
        self.assertEqual(self._day(self.shifter, WED).status, "excused")
        self.assertFalse(self._day(self.shifter, THU), "day off overrides the Mon-Fri schedule")
        self.assertEqual(self._day(self.shifter, FRI).status, "holiday")

        # Re-importing the month replaces it.
        wizard2 = self._import({"Jonas Žilinskas-Test": {16: "I"}})
        wizard2.action_import()
        roster = self.env["attendance.roster"].search([("employee_id", "=", self.shifter.id)])
        self.assertEqual(len(roster), 30)
        self.assertEqual(roster.filtered(lambda r: r.date == MON).shift_type_id, self.codes["I"])

    def test_unknown_code_blocks_import(self):
        wizard = self._import({"Jonas Žilinskas-Test": {16: "ZZ"}})
        self.assertIn("ZZ", wizard.line_ids.issue)
        with self.assertRaises(UserError):
            wizard.action_import()

    def test_evening_shift_pending_until_its_check_time(self):
        self.env["attendance.roster"].create({
            "employee_id": self.shifter.id, "date": MON, "shift_type_id": self.codes["II"].id,
        })
        self.Day._recompute_days(self.shifter, MON, MON, now=utc(datetime(2026, 11, 16, 10, 0)))
        self.assertEqual(self._day(self.shifter, MON).status, "pending")
        self.Day._recompute_days(self.shifter, MON, MON, now=utc(datetime(2026, 11, 16, 15, 0)))
        self.assertEqual(self._day(self.shifter, MON).status, "absent")
        # An event during the shift makes the day present.
        self.env["unifi.event"]._import_hits([hit("ev1", datetime(2026, 11, 16, 13, 55), actor_id="u-s1",
                                                  name="Jonas Žilinskas-Test")])._recompute_affected_days()
        self.assertEqual(self._day(self.shifter, MON).status, "present")

    def test_roster_change_recomputes(self):
        self.Day._recompute_days(self.shifter, TUE, TUE, now=datetime(2026, 11, 25, 12, 0))
        self.assertEqual(self._day(self.shifter, TUE).status, "absent")
        with patch("odoo.fields.Datetime.now", return_value=datetime(2026, 11, 25, 12, 0)):
            line = self.env["attendance.roster"].create({
                "employee_id": self.shifter.id, "date": TUE, "shift_type_id": self.codes["L"].id,
            })
            self.assertEqual(self._day(self.shifter, TUE).status, "excused")
            line.unlink()
        self.assertEqual(self._day(self.shifter, TUE).status, "absent")

    def test_absence_check_per_shift(self):
        self.env["ir.config_parameter"].sudo().set_param("hr_unifi_attendance.alert_enabled", "True")
        self.env.ref("hr_unifi_attendance.group_unifi_attendance_manager").user_ids.partner_id.email = "boss@example.com"
        self.env["attendance.roster"].with_context(unifi_skip_recompute=True).create({
            "employee_id": self.shifter.id, "date": MON, "shift_type_id": self.codes["II"].id,
        })
        only_ours = patch.object(type(self.Day), "_tracked_employees", lambda s: self.shifter | self.office)
        only_ours.start()
        self.addCleanup(only_ours.stop)
        Mail = self.env["mail.mail"]

        before = Mail.search_count([])
        self.Day._cron_morning_check(now=utc(datetime(2026, 11, 16, 9, 0)))
        self.assertEqual(self._day(self.office, MON).status, "absent")
        self.assertFalse(self._day(self.shifter, MON), "evening shift not checked in the morning")
        self.assertEqual(Mail.search_count([]), before + 1)
        morning = Mail.search([], order="id desc", limit=1)
        self.assertIn("Ona Biuro-Test", morning.body_html)
        self.assertNotIn("Žilinskas", morning.body_html)

        self.Day._cron_morning_check(now=utc(datetime(2026, 11, 16, 12, 0)))
        self.assertEqual(Mail.search_count([]), before + 1, "nothing new before the evening check time")

        self.Day._cron_morning_check(now=utc(datetime(2026, 11, 16, 15, 0)))
        self.assertEqual(self._day(self.shifter, MON).status, "absent")
        self.assertEqual(Mail.search_count([]), before + 2)
        evening = Mail.search([], order="id desc", limit=1)
        self.assertIn("Jonas Žilinskas-Test", evening.body_html)
        self.assertNotIn("Ona Biuro-Test", evening.body_html)

        self.Day._cron_morning_check(now=utc(datetime(2026, 11, 16, 15, 15)))
        self.assertEqual(Mail.search_count([]), before + 2, "each absence is reported once")

    def test_matrix_shows_planned_shifts(self):
        self.env["attendance.roster"].create([
            {"employee_id": self.shifter.id, "date": MON, "shift_type_id": self.codes["II"].id},
            {"employee_id": self.shifter.id, "date": THU, "shift_type_id": self.codes["-"].id},
        ])
        with patch.object(type(self.Day), "_tracked_employees", lambda s: self.shifter):
            data = self.Day.get_matrix("2026-11-16", "2026-11-22")
        cells = data["rows"][0]["cells"]
        self.assertEqual(cells["2026-11-16"]["shift"], "II")
        self.assertFalse(cells["2026-11-19"]["shift"], "day off code is not shown")
