# -*- coding: utf-8 -*-
from odoo import fields, models


class AICallcenterSupportStage(models.Model):
    _name = "ai.callcenter.support.stage"
    _description = "AI Call Center Support Stage"
    _order = "sequence, id"

    name = fields.Char(
        required=True, translate=True,
        help="Stage label shown on kanban columns and status bar.",
    )
    sequence = fields.Integer(
        default=10,
        help="Order of stages in the support pipeline.",
    )
    is_close = fields.Boolean(
        string="Closing Stage", default=False,
        help="Tickets in this stage are considered closed or resolved.",
    )
    team_id = fields.Many2one(
        "ai.callcenter.support.team", string="Team", ondelete="cascade",
        help="Team that uses this stage in its kanban pipeline.",
    )
    fold = fields.Boolean(
        string="Folded in Kanban",
        help="Fold this column in kanban when empty to save space.",
    )
    # LOW finding, 2026-08-10 audit: unlike its sibling config models
    # (support_team.py, support_category.py), this had no active field - a stage
    # could only be removed entirely (cascade-deleted with its team), never
    # individually archived.
    active = fields.Boolean(
        default=True,
        help="Uncheck to hide this stage from selection lists without deleting it.",
    )

from odoo.addons.kashyap_ai_callcenter.models.log_utils import apply_method_logging

apply_method_logging(AICallcenterSupportStage)
