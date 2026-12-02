# -*- coding: utf-8 -*-
from datetime import timedelta
from odoo import api, fields, models, _
from odoo.exceptions import AccessError, ValidationError

from .project_task import gannt_lt_migration_once


class ProjectMilestone(models.Model):
    _inherit = "project.milestone"

    date_start = fields.Date(string="Start Date", copy=False, index=True)
    planned_date_end = fields.Date(string="Planned End Date", copy=False, index=True)
    deadline_is_auto = fields.Boolean(copy=False, default=False)
    can_edit_deadline = fields.Boolean(
        compute="_compute_can_edit_deadline",
        string="Can Edit Deadline Stamp",
    )

    # NOTE: the milestone `deadline` is the REAL reach date: it is stamped when the milestone is marked
    # Reached and cleared when it is un-reached. Planning lives in date_start / planned_date_end.
    # The timeline draws a red tail when deadline > planned_date_end and a green one when it is earlier.

    @api.depends_context("uid")
    def _compute_can_edit_deadline(self):
        can_edit = self.env["project.task"]._has_edit_rights()
        for ms in self:
            ms.can_edit_deadline = can_edit

    def _auto_init(self):
        res = super()._auto_init()
        cr = self.env.cr
        if gannt_lt_migration_once(cr, "GanntLT.deadline_stamp_v1.milestone"):
            # A deadline on an unreached milestone was a plan -> planned end; reached ones get the reach date.
            cr.execute("""
                UPDATE project_milestone
                SET planned_date_end = deadline
                WHERE deadline IS NOT NULL AND is_reached IS NOT TRUE AND planned_date_end IS NULL
                  AND (date_start IS NULL OR date_start <= deadline)
            """)
            cr.execute("""
                UPDATE project_milestone
                SET deadline = NULL, deadline_is_auto = FALSE
                WHERE deadline IS NOT NULL AND is_reached IS NOT TRUE
            """)
            cr.execute("""
                UPDATE project_milestone
                SET deadline = reached_date, deadline_is_auto = TRUE
                WHERE is_reached = TRUE AND reached_date IS NOT NULL
                  AND (deadline IS NULL OR deadline_is_auto IS NOT TRUE)
            """)
        return res

    @api.constrains("date_start", "planned_date_end")
    def _check_planned_dates(self):
        for ms in self:
            if ms.date_start and ms.planned_date_end and ms.planned_date_end < ms.date_start:
                raise ValidationError(
                    _("Gairės pabaigos data negali būti ankstesnė už pradžios datą. (Planned End Date must be on or after Start Date.)")
                )

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get("is_reached"):
                if not vals.get("deadline"):
                    vals["deadline"] = fields.Date.context_today(self)
                    vals["deadline_is_auto"] = True
            elif "deadline" in vals:
                # Deadline = Reached stamp. On an unreached milestone a deadline is a plan -> planned end.
                new_dl = vals.pop("deadline")
                vals.pop("deadline_is_auto", None)
                if new_dl and not vals.get("planned_date_end"):
                    vals["planned_date_end"] = new_dl
            if vals.get("planned_date_end") and not vals.get("date_start"):
                p_end = fields.Date.to_date(vals["planned_date_end"])
                if p_end:
                    vals["date_start"] = p_end - timedelta(days=7)
            elif vals.get("date_start") and not vals.get("planned_date_end"):
                p_start = fields.Date.to_date(vals["date_start"])
                if p_start:
                    vals["planned_date_end"] = p_start + timedelta(days=7)
        return super().create(vals_list)

    def write(self, vals):
        vals = dict(vals)
        is_system = bool(self.env.su or self.env.context.get("gannt_milestone_stamp"))
        if "deadline" in vals and not is_system:
            # Deadline = Reached stamp: open milestones turn it into the planned end; reached ones may only be
            # corrected by GanntLT Can Edit.
            new_dl = vals.get("deadline")
            reached = self.filtered(lambda m: vals.get("is_reached", m.is_reached))
            if reached and not self.env["project.task"]._has_edit_rights():
                raise AccessError(_("Terminą (faktinę pabaigą) gali taisyti tik „GanntLT: Can Edit“ vartotojas."))
            open_ms = self - reached
            if open_ms:
                vals.pop("deadline")
                vals.pop("deadline_is_auto", None)
                if new_dl and "planned_date_end" not in vals:
                    dl_d = fields.Date.to_date(new_dl)
                    no_end = open_ms.filtered(lambda m: not m.planned_date_end and (not m.date_start or m.date_start <= dl_d))
                    if no_end:
                        no_end.write({"planned_date_end": dl_d})
                if reached:
                    reached.write(dict(vals, deadline=new_dl))
                return open_ms.write(vals) if vals else True
        marking_reached = bool(vals.get("is_reached"))
        unmarking_reached = "is_reached" in vals and not vals["is_reached"]
        pre_unreached = self.filtered(lambda m: not m.is_reached) if marking_reached else self.browse()
        pre_reached = self.filtered(lambda m: m.is_reached) if unmarking_reached else self.browse()
        if "deadline" in vals and "deadline_is_auto" not in vals:
            vals["deadline_is_auto"] = False
        res = super().write(vals)
        stamp_ctx = self.with_context(gannt_milestone_stamp=True)
        if marking_reached and pre_unreached:
            fin_date = fields.Date.context_today(self)
            for ms in pre_unreached.with_context(gannt_milestone_stamp=True):
                upd = {}
                if not ms.planned_date_end:
                    upd["planned_date_end"] = fin_date
                    if not ms.date_start:
                        upd["date_start"] = fin_date - timedelta(days=7)
                if "deadline" not in vals:
                    upd["deadline"] = fin_date
                    upd["deadline_is_auto"] = True
                if upd:
                    super(ProjectMilestone, ms).write(upd)
        if unmarking_reached and pre_reached:
            for ms in pre_reached.with_context(gannt_milestone_stamp=True):
                if ms.deadline or ms.deadline_is_auto:
                    super(ProjectMilestone, ms).write({"deadline": False, "deadline_is_auto": False})
        if any(k in vals for k in ("planned_date_end", "date_start")):
            for ms in stamp_ctx:
                sync_vals = {}
                eff_end = ms.planned_date_end
                eff_start = ms.date_start
                if eff_end and not eff_start and "date_start" not in vals:
                    sync_vals["date_start"] = eff_end - timedelta(days=7)
                elif eff_start and not eff_end and "planned_date_end" not in vals:
                    sync_vals["planned_date_end"] = eff_start + timedelta(days=7)
                if sync_vals:
                    super(ProjectMilestone, ms).write(sync_vals)
        return res

    @api.onchange("planned_date_end")
    def _onchange_planned_date_end(self):
        for ms in self:
            if ms.planned_date_end and not ms.date_start:
                ms.date_start = ms.planned_date_end - timedelta(days=7)
