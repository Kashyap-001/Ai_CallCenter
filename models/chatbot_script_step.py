# -*- coding: utf-8 -*-
from odoo import fields, models

from odoo.addons.kashyap_ai_callcenter.models.log_utils import apply_method_logging


class ChatbotScriptStep(models.Model):
    _inherit = ["chatbot.script.step"]

    step_type = fields.Selection(
        selection_add=[("forward_ai", "Forward to AI Assistant")],
        ondelete={"forward_ai": "set default"},
    )
    is_forward_ai = fields.Boolean(compute="_compute_is_forward_ai")

    def _compute_is_forward_ai(self):
        for step in self:
            step.is_forward_ai = step.step_type == "forward_ai"

    def _is_last_step(self, discuss_channel=False):
        self.ensure_one()
        if self.step_type == "forward_ai":
            # Keep the livechat session open for free-form AI conversation.
            return False
        return super()._is_last_step(discuss_channel=discuss_channel)

    def _chatbot_operator_found(self, discuss_channel):
        """Whether the livechat UI should treat this step as handed off to an agent."""
        self.ensure_one()
        if self.step_type == "forward_ai":
            return False
        return (
            self.is_forward_operator
            and discuss_channel.livechat_operator_id != self.chatbot_script_id.operator_partner_id
        )

    def _process_step(self, discuss_channel):
        self.ensure_one()
        if self.step_type == "forward_ai":
            return discuss_channel._kashyap_forward_ai_assistant(self)
        return super()._process_step(discuss_channel)


apply_method_logging(ChatbotScriptStep)
