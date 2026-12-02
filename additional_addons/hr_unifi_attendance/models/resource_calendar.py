from datetime import date, datetime, time, timedelta

import pytz
from dateutil.easter import easter

from odoo import api, fields, models


def lt_public_holidays(year):
    """Lithuanian public holidays (Darbo kodeksas, art. 123) as {date: name}."""
    easter_sunday = easter(year)
    holidays = {
        date(year, 1, 1): "Naujieji metai",
        date(year, 2, 16): "Lietuvos valstybės atkūrimo diena",
        date(year, 3, 11): "Lietuvos nepriklausomybės atkūrimo diena",
        easter_sunday: "Velykos",
        easter_sunday + timedelta(days=1): "Antroji Velykų diena",
        date(year, 5, 1): "Tarptautinė darbo diena",
        date(year, 6, 24): "Joninės",
        date(year, 7, 6): "Valstybės (Lietuvos karaliaus Mindaugo karūnavimo) diena",
        date(year, 8, 15): "Žolinė",
        date(year, 11, 1): "Visų šventųjų diena",
        date(year, 11, 2): "Mirusiųjų atminimo diena",
        date(year, 12, 24): "Kūčios",
        date(year, 12, 25): "Kalėdos",
        date(year, 12, 26): "Antroji Kalėdų diena",
    }
    # Mother's and Father's Day: first Sunday of May / June.
    for month, name in ((5, "Motinos diena"), (6, "Tėvo diena")):
        first = date(year, month, 1)
        holidays[first + timedelta(days=(6 - first.weekday()) % 7)] = name
    return holidays


class ResourceCalendar(models.Model):
    _inherit = "resource.calendar"

    unifi_check_time = fields.Float(
        "Attendance Check Time", default=8.75,
        help="Local time after which employees on this schedule without a UniFi event are reported absent.",
    )


class ResourceCalendarLeaves(models.Model):
    _inherit = "resource.calendar.leaves"

    @api.model
    def _unifi_create_lt_public_holidays(self, years=None, tz_name="Europe/Vilnius"):
        """Create missing LT public holidays as global leaves for every company.

        A holiday is skipped when a global leave already covers its day, so the
        method is safe to run repeatedly. Returns the created leaves.
        """
        if years is None:
            this_year = fields.Date.context_today(self).year
            years = [this_year, this_year + 1]
        tz = pytz.timezone(tz_name)
        created = self.browse()
        for company in self.env["res.company"].sudo().search([]):
            for year in years:
                for day, name in sorted(lt_public_holidays(year).items()):
                    start = tz.localize(datetime.combine(day, time.min)).astimezone(pytz.utc).replace(tzinfo=None)
                    stop = tz.localize(datetime.combine(day, time(23, 59, 59))).astimezone(pytz.utc).replace(tzinfo=None)
                    exists = self.sudo().search_count([
                        ("resource_id", "=", False),
                        ("company_id", "=", company.id),
                        ("date_from", "<=", stop),
                        ("date_to", ">=", start),
                    ], limit=1)
                    if exists:
                        continue
                    # company_id is computed from env.company for global leaves.
                    created |= self.sudo().with_company(company).create({
                        "name": name,
                        "calendar_id": False,
                        "resource_id": False,
                        "date_from": start,
                        "date_to": stop,
                        "time_type": "leave",
                    })
        return created
