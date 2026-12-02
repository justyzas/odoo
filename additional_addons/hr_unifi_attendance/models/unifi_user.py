import unicodedata

from odoo import api, fields, models


def normalize_name(name):
    """Case- and accent-insensitive, whitespace-collapsed name used for matching."""
    text = unicodedata.normalize("NFKD", name or "")
    text = "".join(c for c in text if not unicodedata.combining(c))
    return " ".join(text.casefold().split())


class UnifiUser(models.Model):
    _name = "unifi.user"
    _description = "UniFi Access User"
    _order = "name"

    name = fields.Char(required=True)
    unifi_id = fields.Char("UniFi ID", required=True, index=True, readonly=True)
    employee_number = fields.Char(readonly=True)
    email = fields.Char(readonly=True)
    status = fields.Char(readonly=True)
    employee_ids = fields.One2many("hr.employee", "unifi_user_id", string="Employees")
    employee_id = fields.Many2one(
        "hr.employee", compute="_compute_employee_id", inverse="_inverse_employee_id",
        search="_search_employee_id", string="Employee",
    )
    event_count = fields.Integer(compute="_compute_event_count")
    active = fields.Boolean(default=True)

    _unifi_id_uniq = models.Constraint(
        "unique (unifi_id)",
        "This UniFi user already exists.",
    )

    @api.depends("employee_ids")
    def _compute_employee_id(self):
        for user in self:
            user.employee_id = user.employee_ids[:1]

    def _inverse_employee_id(self):
        for user in self:
            user.employee_ids.filtered(lambda e: e != user.employee_id).unifi_user_id = False
            if user.employee_id:
                user.employee_id.unifi_user_id = user

    def _search_employee_id(self, operator, value):
        return [("employee_ids", operator, value)]

    def _compute_event_count(self):
        counts = dict(self.env["unifi.event"]._read_group(
            [("unifi_user_id", "in", self.ids)], ["unifi_user_id"], ["__count"],
        ))
        for user in self:
            user.event_count = counts.get(user, 0)

    def action_view_events(self):
        self.ensure_one()
        action = self.env["ir.actions.act_window"]._for_xml_id("hr_unifi_attendance.unifi_event_action")
        action["domain"] = [("unifi_user_id", "=", self.id)]
        return action

    @api.model
    def _get_or_create(self, unifi_id, name):
        user = self.with_context(active_test=False).search([("unifi_id", "=", unifi_id)], limit=1)
        if not user:
            user = self.create({"unifi_id": unifi_id, "name": name or unifi_id})
        return user

    @api.model
    def _sync_from_api(self, users_data):
        """Create/update UniFi users and auto-link unmatched ones to employees.

        Matching: UniFi ``employee_number`` = employee Badge ID first, then a
        unique normalized full name ("First Last" or "Last First").
        Returns (created, updated, linked) counts.
        """
        created = updated = linked = 0
        existing = {u.unifi_id: u for u in self.with_context(active_test=False).search([])}
        for data in users_data:
            unifi_id = data.get("id")
            if not unifi_id:
                continue
            name = data.get("full_name") or " ".join(
                filter(None, [data.get("first_name"), data.get("last_name")])
            ) or unifi_id
            vals = {
                "name": name,
                "employee_number": data.get("employee_number") or False,
                "email": data.get("user_email") or data.get("email") or False,
                "status": data.get("status") or False,
            }
            user = existing.get(unifi_id)
            if user:
                user.write(vals)
                updated += 1
            else:
                user = self.create(dict(vals, unifi_id=unifi_id))
                created += 1
            if not user.employee_ids and user._auto_link_employee(data):
                linked += 1
        return created, updated, linked

    def _auto_link_employee(self, data):
        self.ensure_one()
        Employee = self.env["hr.employee"]
        free = [("unifi_user_id", "=", False)]
        if self.employee_number:
            match = Employee.search(free + [("barcode", "=", self.employee_number)])
            if len(match) == 1:
                match.unifi_user_id = self
                return True
        first, last = data.get("first_name") or "", data.get("last_name") or ""
        keys = {normalize_name(self.name), normalize_name(f"{first} {last}"), normalize_name(f"{last} {first}")}
        keys.discard("")
        if not keys:
            return False
        candidates = Employee.search(free).filtered(lambda e: normalize_name(e.name) in keys)
        if len(candidates) == 1:
            candidates.unifi_user_id = self
            return True
        return False
