# -*- coding: utf-8 -*-
from odoo import api, fields, models


class ResPartner(models.Model):
    _inherit = "res.partner"

    ai_cc_conversation_count = fields.Integer(compute="_compute_ai_cc_conversation_count")
    ai_cc_vip = fields.Boolean(
        string="VIP Customer (AI Priority)",
        help="VIP customers' messages are processed first in the AI reply queue, ahead "
             "of other pending messages.",
    )

    @api.depends()
    def _compute_ai_cc_conversation_count(self):
        counts = self.env["ai.callcenter.conversation"].sudo()._read_group(
            [("partner_id", "in", self.ids)], ["partner_id"], ["__count"],
        )
        count_map = {partner.id: count for partner, count in counts}
        for partner in self:
            partner.ai_cc_conversation_count = count_map.get(partner.id, 0)

    def action_view_ai_cc_conversations(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": "AI Conversations",
            "res_model": "ai.callcenter.conversation",
            "view_mode": "list,form",
            "domain": [("partner_id", "=", self.id)],
        }
