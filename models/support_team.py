# -*- coding: utf-8 -*-
from odoo import api, fields, models


class AICallcenterSupportTeam(models.Model):
    _name = "ai.callcenter.support.team"
    _description = "AI Call Center Support Team"
    _order = "sequence, name"

    name = fields.Char(
        required=True, translate=True,
        help="Team name shown when assigning support tickets.",
    )
    sequence = fields.Integer(
        default=10,
        help="Display order in configuration lists.",
    )
    active = fields.Boolean(
        default=True,
        help="Uncheck to hide inactive teams from selection lists.",
    )
    member_ids = fields.Many2many(
        "res.users", string="Team Members",
        help="Agents who handle tickets for this team.",
    )
    stage_ids = fields.One2many(
        "ai.callcenter.support.stage", "team_id", string="Stages",
        help="Kanban pipeline stages for this team's tickets.",
    )
    ticket_count = fields.Integer(
        compute="_compute_ticket_count",
        help="Total number of tickets assigned to this team.",
    )
    company_id = fields.Many2one(
        "res.company", default=lambda self: self.env.company,
        help="Company this support team belongs to.",
    )

    @api.depends()
    def _compute_ticket_count(self):
        Ticket = self.env["ai.callcenter.support.ticket"]
        if not self.ids:
            for team in self:
                team.ticket_count = 0
            return
        counts = Ticket._read_group(
            [("team_id", "in", self.ids)],
            ["team_id"],
            ["__count"],
        )
        count_map = {team.id: count for team, count in counts}
        for team in self:
            team.ticket_count = count_map.get(team.id, 0)

from odoo.addons.pways_ai_callcenter.models.log_utils import apply_method_logging

apply_method_logging(AICallcenterSupportTeam)
