from odoo import fields, models
from odoo.exceptions import UserError

from .unifi_client import UnifiApiError

PARAM = "hr_unifi_attendance."


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    unifi_host = fields.Char(
        "UniFi Host", config_parameter=PARAM + "host",
        help="IP or URL of the UniFi Access console, e.g. 192.168.1.254 (https and port 12445 are added).",
    )
    unifi_api_token = fields.Char("UniFi API Token", config_parameter=PARAM + "api_token")
    unifi_verify_ssl = fields.Boolean(
        "Verify SSL Certificate", config_parameter=PARAM + "verify_ssl",
        help="UniFi Access uses a self-signed certificate by default; leave off unless a trusted certificate is installed.",
    )
    unifi_lookback_days = fields.Integer(
        "Initial Import (days)", config_parameter=PARAM + "lookback_days", default=2,
        help="How many days back the first synchronization reads.",
    )
    # No default here: an unchecked boolean deletes the parameter, so a default
    # of True would come back as checked. data/ir_cron_data.xml enables it on install.
    unifi_alert_enabled = fields.Boolean(
        "E-mail Absence Digest", config_parameter=PARAM + "alert_enabled",
        help="After each schedule's check time, e-mail Attendance Managers the employees without any event.",
    )
    unifi_last_sync = fields.Datetime("Last Synchronization", compute="_compute_unifi_last_sync")

    def _compute_unifi_last_sync(self):
        value = self.env["ir.config_parameter"].sudo().get_param(PARAM + "last_sync")
        for settings in self:
            settings.unifi_last_sync = fields.Datetime.to_datetime(value) if value else False

    def _unifi_notify(self, message, kind="success"):
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {"message": message, "type": kind, "sticky": kind != "success"},
        }

    def action_unifi_test_connection(self):
        try:
            doors = self.env["unifi.event"]._get_client().get_doors()
        except UnifiApiError as e:
            raise UserError(str(e)) from e
        return self._unifi_notify(self.env._("Connected. %(count)s doors/gates found.", count=len(doors)))

    def action_unifi_sync_users(self):
        try:
            users = self.env["unifi.event"]._get_client().get_users()
        except UnifiApiError as e:
            raise UserError(str(e)) from e
        created, updated, linked = self.env["unifi.user"]._sync_from_api(users)
        return self._unifi_notify(self.env._(
            "UniFi users: %(created)s new, %(updated)s updated, %(linked)s linked to employees.",
            created=created, updated=updated, linked=linked,
        ))

    def action_unifi_fetch_events(self):
        try:
            count = self.env["unifi.event"]._sync_events(raise_errors=True)
        except UnifiApiError as e:
            raise UserError(str(e)) from e
        return self._unifi_notify(self.env._("%(count)s new UniFi events imported.", count=count))

    def action_unifi_create_holidays(self):
        leaves = self.env["resource.calendar.leaves"]._unifi_create_lt_public_holidays()
        return self._unifi_notify(self.env._("%(count)s public holidays created.", count=len(leaves)))
