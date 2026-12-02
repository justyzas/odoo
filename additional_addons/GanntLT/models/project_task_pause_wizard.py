import math

from odoo import models, fields, api, _
from odoo.exceptions import UserError

from .project_task import format_duration_minutes, get_user_tz, utc_to_local_dt, working_seconds_by_day


class ProjectTaskPauseWizard(models.TransientModel):
    _name = "project.task.pause.wizard"
    _description = "Pristabdyti užduotį / Pause Task Wizard"

    task_id = fields.Many2one(
        "project.task",
        string="Užduotis / Task",
        required=True,
        readonly=True,
    )
    timer_start = fields.Datetime(
        string="Laikmačio pradžia / Timer Start",
        readonly=True,
    )
    duration_display = fields.Char(
        string="Užfiksuota trukmė / Elapsed Duration",
        compute="_compute_duration",
    )
    reason = fields.Text(
        string="Priežastis kodėl stabdoma / Pause Reason",
        required=True,
    )
    next_task_id = fields.Many2one(
        "project.task",
        string="Pradedama užduotis / Task to start",
        readonly=True,
        help="Set when the worker pressed Pradėti on another task while this one was still running: "
             "after the pause is confirmed, this task is started.",
    )

    @api.depends("timer_start", "task_id")
    def _compute_duration(self):
        """Shows what will really be booked: WORKING time only (I–V 08:00–17:00 without lunch, holidays
        excluded), one line per day rounded up to whole minutes - the same rule as the timesheet booking.
        Wall-clock time outside working hours is mentioned separately as not counted."""
        now = fields.Datetime.now()
        user_tz = get_user_tz(self.env)
        for rec in self:
            t_start = rec.timer_start or (rec.task_id and rec.task_id.timer_start)
            if not t_start:
                rec.duration_display = "0 min."
                continue
            wall_sec = max(0, int((now - t_start).total_seconds()))
            per_day = working_seconds_by_day(
                utc_to_local_dt(self.env, t_start, user_tz=user_tz),
                utc_to_local_dt(self.env, now, user_tz=user_tz),
            )
            booked_min = sum(max(1, int(math.ceil(s / 60.0 - 1e-9))) for s in per_day.values())
            worked_sec = sum(per_day.values())
            text = _("%s darbo laiko (%s val.)") % (
                format_duration_minutes(booked_min), round(booked_min / 60.0, 2))
            if wall_sec - worked_sec >= 60:
                text += _(" · už darbo valandų neįskaitoma: %s") % format_duration_minutes(
                    (wall_sec - worked_sec) // 60)
            rec.duration_display = text

    def action_confirm_pause(self):
        self.ensure_one()
        task = self.task_id
        if not task:
            return {"type": "ir.actions.act_window_close"}

        task._check_gannt_lt_timer_access()
        task.check_access("write")

        if task.active_user_id and task.active_user_id != self.env.user:
            can_manage = task._has_timer_override_rights()
            if not can_manage:
                raise UserError(
                    _("Pristabdyti užduotį gali tik ją vykdantis vartotojas (%s) arba projekto vadovas.")
                    % task.active_user_id.name
                )

        # Timer already stopped (double click / stale dialog): never log time twice.
        if task.is_timer_running:
            # Books the session (working time only, one timesheet line per day), posts the chatter line
            # "[User] Pristabdyta YYYY.MM.DD -HH:MM [Priežastis]" and writes the R1 plan.
            task._gannt_lt_do_pause(self.reason)

        if self.next_task_id:
            # The worker switched tasks: start the new one now (may return another wizard if yet another
            # timer of this user still runs).
            res = self.next_task_id.action_timer_start()
            if isinstance(res, dict):
                return res
        return {"type": "ir.actions.act_window_close"}
