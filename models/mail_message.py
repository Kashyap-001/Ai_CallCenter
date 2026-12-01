# -*- coding: utf-8 -*-
from odoo import fields, models
from odoo.addons.mail.tools.discuss import Store


class MailMessage(models.Model):
    _inherit = "mail.message"

    ai_cc_typewriter = fields.Boolean(
        string="AI Typewriter Reply",
        default=False,
        index=True,
        help="Live Chat embed shows a typewriter effect only for AI-generated replies "
             "posted by the call center engine (not welcome/chatbot menu messages).",
    )
    ai_cc_quick_replies = fields.Text(
        string="Suggested Quick Replies",
        help="JSON list of {id, label} Quick Answer suggestions shown as clickable chips "
             "below this message in the Live Chat embed.",
    )

    def _to_store_defaults(self, target):
        defaults = super()._to_store_defaults(target)
        return defaults + [
            Store.Attr(
                "ai_cc_typewriter",
                predicate=lambda message: bool(message.ai_cc_typewriter),
            ),
            Store.Attr(
                "ai_cc_quick_replies",
                predicate=lambda message: bool(message.ai_cc_quick_replies),
            ),
        ]

    def _to_store(self, store: Store, fields, **kwargs):
        super()._to_store(store, fields, **kwargs)
        if "chatbot_current_step" not in fields:
            return
        channel_messages = self.filtered(lambda message: message.channel_id)
        channel_by_message = channel_messages._record_by_message()
        for message in channel_messages.filtered(
            lambda message: channel_by_message[message].channel_type == "livechat"
        ):
            channel = channel_by_message[message]
            chatbot = channel.chatbot_current_step_id.sudo().chatbot_script_id.operator_partner_id
            if not channel.chatbot_current_step_id or message.author_id != chatbot:
                continue
            chatbot_message = (
                self.env["chatbot.message"]
                .sudo()
                .search([("mail_message_id", "=", message.id)], limit=1)
            )
            step = chatbot_message.script_step_id
            if step and step.step_type == "forward_ai":
                store.add_model_values(
                    "ChatbotStep",
                    {
                        "id": (step.id, message.id),
                        "isLast": False,
                        "operatorFound": False,
                    },
                )


from odoo.addons.kashyap_ai_callcenter.models.log_utils import apply_method_logging

apply_method_logging(MailMessage)
