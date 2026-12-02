import hashlib
import json
import logging
from collections import defaultdict
from datetime import datetime, timedelta

import pytz

from odoo import api, fields, models

from .unifi_client import UnifiApiError, UnifiClient

_logger = logging.getLogger(__name__)

PARAM_PREFIX = "hr_unifi_attendance."
# Re-read a window before the last sync so late-indexed events are not missed.
SYNC_OVERLAP = timedelta(hours=1)
# One API request window at most; the log API is paginated within it.
SYNC_CHUNK = timedelta(days=7)


class UnifiEvent(models.Model):
    _name = "unifi.event"
    _description = "UniFi Door Event"
    _order = "timestamp desc, id desc"
    _rec_name = "unifi_key"

    unifi_key = fields.Char(
        "UniFi Event Key", required=True, readonly=True,
        help="UniFi log _id, or a hash of the event content when UniFi returns no id.",
    )
    timestamp = fields.Datetime(required=True, readonly=True, index=True)
    actor_id = fields.Char("UniFi Actor ID", readonly=True, index=True)
    actor_name = fields.Char(readonly=True)
    actor_type = fields.Char(readonly=True)
    unifi_user_id = fields.Many2one("unifi.user", "UniFi User", readonly=True, index=True, ondelete="set null")
    employee_id = fields.Many2one(
        "hr.employee", compute="_compute_employee_id", store=True, index=True, readonly=True,
    )
    door_id = fields.Char("UniFi Door ID", readonly=True)
    door_name = fields.Char("Door / Gate", readonly=True)
    result = fields.Char(readonly=True, help="ACCESS = granted; BLOCKED = denied.")
    event_type = fields.Char(readonly=True)
    message = fields.Char(readonly=True)
    credential_provider = fields.Char("Credential", readonly=True)
    is_presence = fields.Boolean(
        compute="_compute_is_presence", store=True,
        help="Granted access by an identified person: counts as presence for the day. "
             "Remote unlocks are excluded: the actor is whoever pressed the button in the app, "
             "not the person passing the gate.",
    )
    raw = fields.Text("Raw JSON", readonly=True)

    _unifi_key_uniq = models.Constraint(
        "unique (unifi_key)",
        "This UniFi event was already imported.",
    )

    @api.depends("unifi_user_id.employee_ids")
    def _compute_employee_id(self):
        for event in self:
            event.employee_id = event.unifi_user_id.employee_ids[:1]

    @api.depends("result", "unifi_user_id", "credential_provider")
    def _compute_is_presence(self):
        for event in self:
            event.is_presence = (
                bool(event.unifi_user_id)
                and event.result == "ACCESS"
                and not (event.credential_provider or "").startswith("REMOTE")
            )

    # ------------------------------------------------------------------
    # Import
    # ------------------------------------------------------------------

    @api.model
    def _hit_key(self, hit):
        if hit.get("_id"):
            return hit["_id"]
        src = hit.get("_source") or {}
        door = self._hit_door(hit) or {}
        parts = [
            str((src.get("event") or {}).get("published") or hit.get("@timestamp") or ""),
            (src.get("actor") or {}).get("id") or "",
            door.get("id") or "",
            (src.get("event") or {}).get("type") or "",
            (src.get("event") or {}).get("display_message") or "",
        ]
        return "sha1:" + hashlib.sha1("|".join(parts).encode()).hexdigest()

    @api.model
    def _hit_door(self, hit):
        targets = (hit.get("_source") or {}).get("target") or []
        return next((t for t in targets if t.get("type") == "door"), None)

    @api.model
    def _hit_timestamp(self, hit):
        published = ((hit.get("_source") or {}).get("event") or {}).get("published")
        if published:
            return datetime.fromtimestamp(int(published) / 1000, pytz.utc).replace(tzinfo=None)
        stamp = hit.get("@timestamp")
        if stamp:
            return datetime.fromisoformat(stamp.replace("Z", "+00:00")).astimezone(pytz.utc).replace(tzinfo=None)
        return None

    @api.model
    def _import_hits(self, hits):
        """Store new hits (idempotent on the event key); return created events."""
        keyed = {}
        for hit in hits:
            keyed.setdefault(self._hit_key(hit), hit)
        if not keyed:
            return self.browse()
        existing = set(self.with_context(active_test=False).search(
            [("unifi_key", "in", list(keyed))]
        ).mapped("unifi_key"))
        UnifiUser = self.env["unifi.user"]
        vals_list = []
        for key, hit in keyed.items():
            if key in existing:
                continue
            timestamp = self._hit_timestamp(hit)
            if not timestamp:
                _logger.warning("UniFi: skipping event without timestamp: %s", key)
                continue
            src = hit.get("_source") or {}
            actor = src.get("actor") or {}
            event = src.get("event") or {}
            door = self._hit_door(hit) or {}
            unifi_user = UnifiUser
            if actor.get("id") and actor.get("type") == "user":
                unifi_user = UnifiUser._get_or_create(actor["id"], actor.get("display_name"))
            vals_list.append({
                "unifi_key": key,
                "timestamp": timestamp,
                "actor_id": actor.get("id") or False,
                "actor_name": actor.get("display_name") or False,
                "actor_type": actor.get("type") or False,
                "unifi_user_id": unifi_user.id,
                "door_id": door.get("id") or False,
                "door_name": door.get("display_name") or False,
                "result": event.get("result") or False,
                "event_type": event.get("type") or False,
                "message": event.get("display_message") or False,
                "credential_provider": (src.get("authentication") or {}).get("credential_provider") or False,
                "raw": json.dumps(hit, ensure_ascii=False),
            })
        return self.create(vals_list)

    def _recompute_affected_days(self):
        """Recompute attendance days touched by these events."""
        presence = self.filtered("is_presence").filtered("employee_id")
        per_employee = defaultdict(list)
        for event in presence:
            per_employee[event.employee_id].append(event.timestamp)
        Day = self.env["attendance.day"]
        for employee, stamps in per_employee.items():
            tz = employee._unifi_tz()
            dates = [pytz.utc.localize(s).astimezone(tz).date() for s in stamps]
            Day._recompute_days(employee, min(dates), max(dates))

    # ------------------------------------------------------------------
    # Sync
    # ------------------------------------------------------------------

    @api.model
    def _get_client(self):
        ICP = self.env["ir.config_parameter"].sudo()
        return UnifiClient(
            ICP.get_param(PARAM_PREFIX + "host"),
            ICP.get_param(PARAM_PREFIX + "api_token"),
            verify_ssl=ICP.get_param(PARAM_PREFIX + "verify_ssl") == "True",
        )

    @api.model
    def _fetch_hits(self, client, since, until):
        return client.get_door_openings(since, until)

    @api.model
    def _sync_events(self, raise_errors=False):
        """Pull door openings since the last sync and update attendance days."""
        ICP = self.env["ir.config_parameter"].sudo()
        try:
            client = self._get_client()
        except UnifiApiError as e:
            if raise_errors:
                raise
            _logger.info("UniFi sync skipped: %s", e)
            return 0
        now = fields.Datetime.now()
        last_sync = ICP.get_param(PARAM_PREFIX + "last_sync")
        if last_sync:
            start = fields.Datetime.to_datetime(last_sync) - SYNC_OVERLAP
        else:
            lookback = int(ICP.get_param(PARAM_PREFIX + "lookback_days") or 2)
            start = now - timedelta(days=lookback)
        created = self.browse()
        chunk_start = start
        try:
            while chunk_start < now:
                chunk_end = min(chunk_start + SYNC_CHUNK, now)
                hits = self._fetch_hits(
                    client,
                    pytz.utc.localize(chunk_start).timestamp(),
                    pytz.utc.localize(chunk_end).timestamp(),
                )
                created |= self._import_hits(hits)
                chunk_start = chunk_end
        except UnifiApiError as e:
            if raise_errors:
                raise
            _logger.error("UniFi sync failed: %s", e)
            created._recompute_affected_days()
            return len(created)
        ICP.set_param(PARAM_PREFIX + "last_sync", fields.Datetime.to_string(now))
        created._recompute_affected_days()
        _logger.info("UniFi sync: %s new events", len(created))
        return len(created)

    @api.model
    def _cron_sync_events(self):
        self._sync_events()
