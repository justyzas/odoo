from datetime import date, datetime
from unittest.mock import patch

import pytz

from odoo import fields
from odoo.tests import TransactionCase, tagged

from odoo.addons.hr_unifi_attendance.models.resource_calendar import lt_public_holidays
from odoo.addons.hr_unifi_attendance.models.unifi_client import normalize_host

VILNIUS = pytz.timezone("Europe/Vilnius")
# Mon 2026-11-16 .. Sun 2026-11-22, no LT public holidays that week.
MON, TUE, WED, THU, FRI, SAT = (date(2026, 11, d) for d in range(16, 22))


def hit(key, local_dt, actor_id="u-1", name="Jonas Jonaitis", result="ACCESS", door="Varteliai",
        credential="NFC"):
    utc = VILNIUS.localize(local_dt).astimezone(pytz.utc)
    return {
        "@timestamp": utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "_id": key,
        "_source": {
            "actor": {"id": actor_id, "display_name": name, "type": "user"},
            "event": {
                "published": int(utc.timestamp() * 1000),
                "result": result,
                "type": "access.door.unlock",
                "display_message": "Access Granted (Mobile)",
            },
            "authentication": {"credential_provider": credential},
            "target": [{"type": "door", "id": "door-1", "display_name": door}],
        },
    }


@tagged("post_install", "-at_install")
class TestUnifiAttendance(TransactionCase):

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
        cls.unifi_user = cls.env["unifi.user"].create({"name": "Jonas Jonaitis", "unifi_id": "u-1"})
        cls.employee = cls.env["hr.employee"].create({
            "name": "Jonas Jonaitis",
            "tz": "Europe/Vilnius",
            "resource_calendar_id": cls.calendar.id,
            "unifi_user_id": cls.unifi_user.id,
        })
        cls.Event = cls.env["unifi.event"]
        cls.Day = cls.env["attendance.day"]

    def _day(self, day):
        return self.Day.search([("employee_id", "=", self.employee.id), ("date", "=", day)])

    def _recompute(self, date_from=MON, date_to=SAT):
        self.Day._recompute_days(self.employee, date_from, date_to, now=datetime(2026, 11, 25, 12, 0))

    # ------------------------------------------------------------------

    def test_normalize_host(self):
        self.assertEqual(normalize_host("192.168.1.254"), "https://192.168.1.254:12445")
        self.assertEqual(normalize_host("https://unifi.local:443/"), "https://unifi.local:443")

    def test_lt_public_holidays(self):
        holidays = lt_public_holidays(2026)
        self.assertIn(date(2026, 4, 6), holidays)  # Easter Monday 2026
        self.assertIn(date(2026, 12, 24), holidays)
        self.assertIn(date(2026, 5, 3), holidays)  # Mother's Day, first Sunday of May
        self.assertNotIn(date(2026, 4, 7), holidays)

    def test_import_is_idempotent(self):
        hits = [hit("a", datetime(2026, 11, 16, 7, 55)), hit("b", datetime(2026, 11, 16, 15, 40))]
        self.assertEqual(len(self.Event._import_hits(hits)), 2)
        self.assertFalse(self.Event._import_hits(hits))
        self.assertEqual(self.Event.search_count([("unifi_key", "in", ["a", "b"])]), 2)

    def test_import_without_id_uses_content_hash(self):
        h = hit("", datetime(2026, 11, 16, 7, 55))
        first = self.Event._import_hits([h])
        self.assertTrue(first.unifi_key.startswith("sha1:"))
        self.assertFalse(self.Event._import_hits([h]))

    def test_remote_unlock_and_rex_are_not_presence(self):
        rex = hit("r1", datetime(2026, 11, 17, 8, 0), credential="REX")
        rex["_source"]["actor"] = {"id": "", "display_name": "N/A", "type": "user"}
        self.Event._import_hits([
            hit("rm1", datetime(2026, 11, 17, 8, 5), credential="REMOTE_THROUGH_UAH"),
            rex,
            hit("lp1", datetime(2026, 11, 18, 7, 40), credential="LICENSEPLATE"),
        ])
        by_key = {e.unifi_key: e for e in self.Event.search([("unifi_key", "in", ["rm1", "r1", "lp1"])])}
        self.assertFalse(by_key["rm1"].is_presence)
        self.assertFalse(by_key["r1"].is_presence)
        self.assertTrue(by_key["lp1"].is_presence)
        self._recompute(TUE, WED)
        self.assertEqual(self._day(TUE).status, "absent")
        self.assertEqual(self._day(WED).status, "present")

    def test_statuses(self):
        self.Event._import_hits([
            hit("m1", datetime(2026, 11, 16, 7, 50)),
            hit("m2", datetime(2026, 11, 16, 12, 5)),
            hit("m3", datetime(2026, 11, 16, 15, 35)),
            # Denied access does not count as presence.
            hit("t1", datetime(2026, 11, 17, 8, 0), result="BLOCKED"),
            # Saturday visit: present even on a non-working day.
            hit("s1", datetime(2026, 11, 21, 10, 0)),
        ])
        self.env["attendance.exception"].create({
            "employee_id": self.employee.id, "date_from": WED, "date_to": WED, "reason": "sick",
        })
        self.env["resource.calendar.leaves"].create({
            "name": "Test holiday", "calendar_id": False, "resource_id": False,
            "date_from": datetime(2026, 11, 18, 22, 0), "date_to": datetime(2026, 11, 19, 21, 59, 59),
        })
        self._recompute()

        mon = self._day(MON)
        self.assertEqual(mon.status, "present")
        self.assertEqual(mon.event_count, 3)
        self.assertEqual(mon.first_seen, datetime(2026, 11, 16, 5, 50))  # UTC
        self.assertAlmostEqual(mon.span_hours, 7.75)
        self.assertEqual(self._day(TUE).status, "absent")
        self.assertEqual(self._day(WED).status, "excused")
        self.assertEqual(self._day(THU).status, "holiday")
        self.assertEqual(self._day(FRI).status, "absent")
        self.assertEqual(self._day(SAT).status, "present")
        # Sunday without events gets no record.
        self.assertFalse(self._day(date(2026, 11, 22)))

    def test_matrix(self):
        self.Event._import_hits([
            hit("mx1", datetime(2026, 11, 16, 7, 52)),
            hit("mx2", datetime(2026, 11, 16, 15, 41)),
        ])
        self._recompute(MON, date(2026, 11, 22))
        data = self.Day.get_matrix("2026-11-16", "2026-11-22", self.employee.department_id.id or False)
        self.assertEqual(len(data["dates"]), 7)
        row = next(r for r in data["rows"] if r["employee_id"] == self.employee.id)
        self.assertEqual(row["cells"]["2026-11-16"]["status"], "present")
        self.assertEqual(row["cells"]["2026-11-16"]["first"], "07:52")  # local time
        self.assertEqual(row["cells"]["2026-11-16"]["last"], "15:41")
        self.assertEqual(row["cells"]["2026-11-17"]["status"], "absent")
        self.assertNotIn("2026-11-22", row["cells"])  # Sunday: no record
        self.assertEqual(row["totals"], {"present": 1, "absent": 4})
        self.assertTrue(data["can_manage"])

    def test_today_status_on_employee(self):
        today = fields.Date.context_today(self.employee)
        self.Day.create({"employee_id": self.employee.id, "date": today, "status": "absent"})
        self.assertEqual(self.employee.unifi_today_status, "absent")
        Employee = self.env["hr.employee"]
        self.assertIn(self.employee, Employee.search([("unifi_today_status", "=", "absent")]))
        self.assertNotIn(self.employee, Employee.search([("unifi_today_status", "=", "present")]))

    def test_event_near_midnight_uses_local_date(self):
        # 00:30 Vilnius on Tuesday is 22:30 UTC on Monday.
        self.Event._import_hits([hit("n1", datetime(2026, 11, 17, 0, 30))])
        self._recompute()
        self.assertEqual(self._day(TUE).status, "present")
        self.assertEqual(self._day(MON).status, "absent")

    def test_pending_before_check_time(self):
        early = VILNIUS.localize(datetime(2026, 11, 16, 8, 30)).astimezone(pytz.utc).replace(tzinfo=None)
        self.Day._recompute_days(self.employee, MON, MON, now=early)
        self.assertEqual(self._day(MON).status, "pending")
        late = VILNIUS.localize(datetime(2026, 11, 16, 9, 0)).astimezone(pytz.utc).replace(tzinfo=None)
        self.Day._recompute_days(self.employee, MON, MON, now=late)
        self.assertEqual(self._day(MON).status, "absent")

    def test_exception_change_recomputes(self):
        self._recompute(TUE, TUE)
        self.assertEqual(self._day(TUE).status, "absent")
        exc = self.env["attendance.exception"].create({
            "employee_id": self.employee.id, "date_from": TUE, "date_to": TUE, "reason": "forgot_phone",
        })
        self.assertEqual(self._day(TUE).status, "excused")
        exc.unlink()
        self.assertEqual(self._day(TUE).status, "absent")

    def test_linking_unifi_user_later(self):
        stranger = self.env["unifi.user"].create({"name": "Petras Petraitis", "unifi_id": "u-2"})
        self.Event._import_hits([hit("p1", datetime(2026, 11, 16, 8, 0), actor_id="u-2", name="Petras Petraitis")])
        event = self.Event.search([("unifi_key", "=", "p1")])
        self.assertEqual(event.unifi_user_id, stranger)
        self.assertFalse(event.employee_id)

        petras = self.env["hr.employee"].create({
            "name": "Petras Petraitis", "tz": "Europe/Vilnius", "resource_calendar_id": self.calendar.id,
        })
        petras.unifi_user_id = stranger
        self.assertEqual(event.employee_id, petras)
        day = self.Day.search([("employee_id", "=", petras.id), ("date", "=", MON)])
        self.assertEqual(day.status, "present")

    def test_sync_users_auto_link(self):
        ona = self.env["hr.employee"].create({"name": "Ona Onaitė"})
        badge = self.env["hr.employee"].create({"name": "Kitas Vardas", "barcode": "7777"})
        created, _updated, linked = self.env["unifi.user"]._sync_from_api([
            {"id": "u-10", "first_name": "Ona", "last_name": "Onaite"},  # accent-insensitive
            {"id": "u-11", "first_name": "Visai", "last_name": "Kitas", "employee_number": "7777"},
            {"id": "u-12", "first_name": "Nėra", "last_name": "Tokio"},
        ])
        self.assertEqual(created, 3)
        self.assertEqual(linked, 2)
        self.assertEqual(ona.unifi_user_id.unifi_id, "u-10")
        self.assertEqual(badge.unifi_user_id.unifi_id, "u-11")

    def test_sync_events_and_morning_check(self):
        self.env["ir.config_parameter"].sudo().set_param("hr_unifi_attendance.host", "192.0.2.1")
        self.env["ir.config_parameter"].sudo().set_param("hr_unifi_attendance.api_token", "test-token")
        self.env["ir.config_parameter"].sudo().set_param("hr_unifi_attendance.alert_enabled", "True")
        # A second employee who does not come in.
        absent_user = self.env["unifi.user"].create({"name": "Absent Person", "unifi_id": "u-3"})
        absent_emp = self.env["hr.employee"].create({
            "name": "Absent Person", "tz": "Europe/Vilnius",
            "resource_calendar_id": self.calendar.id, "unifi_user_id": absent_user.id,
        })
        self.env.ref("hr_unifi_attendance.group_unifi_attendance_manager").user_ids.partner_id.email = "boss@example.com"

        with patch.object(type(self.Event), "_fetch_hits", return_value=[hit("x1", datetime(2026, 11, 16, 7, 45))]):
            self.assertEqual(self.Event._sync_events(), 1)

        now = VILNIUS.localize(datetime(2026, 11, 16, 9, 0)).astimezone(pytz.utc).replace(tzinfo=None)
        mails_before = self.env["mail.mail"].search_count([])
        # Ignore employees already tracked in the database the tests run on.
        only_ours = patch.object(type(self.Day), "_tracked_employees", lambda s: self.employee | absent_emp)
        only_ours.start()
        self.addCleanup(only_ours.stop)
        self.Day._cron_morning_check(now=now)
        self.assertEqual(self._day(MON).status, "present")
        absent_day = self.Day.search([("employee_id", "=", absent_emp.id), ("date", "=", MON)])
        self.assertEqual(absent_day.status, "absent")
        self.assertTrue(absent_day.alerted)
        mails = self.env["mail.mail"].search([], order="id desc", limit=1)
        self.assertEqual(self.env["mail.mail"].search_count([]), mails_before + 1)
        self.assertIn("Absent Person", mails.body_html)
        self.assertNotIn("Jonas Jonaitis", mails.body_html)

        # Second run on the same day does nothing.
        self.Day._cron_morning_check(now=now)
        self.assertEqual(self.env["mail.mail"].search_count([]), mails_before + 1)
