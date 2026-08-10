# -*- coding: utf-8 -*-
import logging
from datetime import timedelta

from odoo import fields, models
from odoo.tools import config as odoo_config

_logger = logging.getLogger(__name__)


class SaleOrder(models.Model):
    _inherit = ["sale.order"]

    ai_conversation_id = fields.Many2one(
        "ai.callcenter.conversation", string="AI Conversation", ondelete="set null",
        help="Conversation where the customer requested this quotation.",
    )
    ai_generated = fields.Boolean(
        string="Drafted by AI Agent", default=False,
        help="Checked when the AI agent created or drafted this quotation.",
    )
    ai_followup_sent = fields.Boolean(
        string="AI Follow-up Sent", default=False,
        help="Set when the daily cron sends a reminder for unconfirmed AI quotes.",
    )

    def _pways_ai_followup_unconfirmed_quotes(self, days_threshold=3):
        """Called by a daily cron. Sends a gentle AI-drafted reminder on the
        original conversation channel for AI-generated quotations that are
        still in draft/sent state after `days_threshold` days."""
        cutoff = fields.Datetime.now() - timedelta(days=days_threshold)
        orders = self.search(
            [
                ("ai_generated", "=", True),
                ("ai_followup_sent", "=", False),
                ("state", "in", ("draft", "sent")),
                ("create_date", "<=", cutoff),
            ]
        )
        for order in orders:
            try:
                # The savepoint auto-rolls-back just this record's work on any
                # exception (including a DB-level error, which would otherwise leave
                # the whole transaction aborted and crash the commit() below).
                with self.env.cr.savepoint():
                    conv = order.ai_conversation_id
                    reminder = (
                        f"Hi! Just checking in about quotation {order.name} "
                        f"({order.amount_total} {order.currency_id.name}) - "
                        "would you like me to confirm the order, or is there "
                        "anything you'd like to adjust?"
                    )
                    if conv and conv.channel_type == "livechat" and conv.channel_id:
                        conv.channel_id.sudo().message_post(
                            body=reminder, message_type="comment", subtype_xmlid="mail.mt_comment"
                        )
                        self.env["ai.callcenter.message"].create(
                            {
                                "conversation_id": conv.id,
                                "author_type": "ai",
                                "body": reminder,
                                "action_taken": "followup_reminder",
                            }
                        )
                    elif conv and conv.channel_type == "whatsapp" and conv.partner_id:
                        engine = self.env["ai.callcenter.engine"]
                        engine._deliver_whatsapp_message(conv, conv.partner_id, reminder)
                        self.env["ai.callcenter.message"].create(
                            {
                                "conversation_id": conv.id,
                                "author_type": "ai",
                                "body": reminder,
                                "action_taken": "followup_reminder",
                            }
                        )
                    order.ai_followup_sent = True
            except Exception:
                _logger.exception(
                    "AI Call Center: failed to send quote follow-up for order %s", order.id
                )
            finally:
                if not odoo_config["test_enable"]:
                    self.env.cr.commit()

from odoo.addons.pways_ai_callcenter.models.log_utils import apply_method_logging

apply_method_logging(SaleOrder)
