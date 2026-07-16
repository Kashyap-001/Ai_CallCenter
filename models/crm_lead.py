# -*- coding: utf-8 -*-
from odoo import fields, models


class CrmLead(models.Model):
    _inherit = ["crm.lead"]

    ai_conversation_id = fields.Many2one(
        "ai.callcenter.conversation", string="AI Conversation", ondelete="set null",
        help="Conversation that originated this lead or opportunity.",
    )
    ai_generated = fields.Boolean(
        string="Created by AI Agent", default=False,
        help="Checked when the AI agent created this CRM record.",
    )

from odoo.addons.pways_ai_callcenter.models.log_utils import apply_method_logging

apply_method_logging(CrmLead)
