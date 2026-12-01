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

    def _kashyap_ai_followup_unconfirmed_quotes(self, days_threshold=3):
        """Called by a daily cron. Sends a gentle AI-drafted reminder on the
        original conversation channel for AI-generated quotations that are
        still in draft/sent state after `days_threshold` days."""
        cutoff = fields.Datetime.now() - timedelta(days=days_threshold)
        # Real bug, 2026-08-10 audit (M7, bounded part): no company_id filter at all -
        # see the identical fix + ponytail note in crm_lead.py's stale-lead cron.
        orders = self.search(
            [
                ("ai_generated", "=", True),
                ("ai_followup_sent", "=", False),
                ("state", "in", ("draft", "sent")),
                ("create_date", "<=", cutoff),
                "|", ("company_id", "=", False), ("company_id", "=", self.env.company.id),
            ]
        )
        engine = self.env["ai.callcenter.engine"]
        for order in orders:
            try:
                # The savepoint auto-rolls-back just this record's work on any
                # exception (including a DB-level error, which would otherwise leave
                # the whole transaction aborted and crash the commit() below).
                with self.env.cr.savepoint():
                    reminder = (
                        f"Hi! Just checking in about quotation {order.name} "
                        f"({order.amount_total} {order.currency_id.name}) - "
                        "would you like me to confirm the order, or is there "
                        "anything you'd like to adjust?"
                    )
                    # Real bug, 2026-08-10 audit (H3): this method used to duplicate
                    # the livechat/whatsapp branching inline, calling
                    # _deliver_whatsapp_message directly with no 24h-window check -
                    # unlike the shared _send_followup_reminder helper the other 3
                    # follow-up crons already use, which now handles that correctly.
                    # Consolidated onto the shared helper instead of duplicating the
                    # fix a second time; also correctly leaves ai_followup_sent False
                    # (retried next run) when delivery genuinely fails.
                    if engine._send_followup_reminder(order.ai_conversation_id, reminder):
                        order.ai_followup_sent = True
            except Exception:
                _logger.exception(
                    "AI Call Center: failed to send quote follow-up for order %s", order.id
                )
            finally:
                if not odoo_config["test_enable"]:
                    self.env.cr.commit()

from odoo.addons.kashyap_ai_callcenter.models.log_utils import apply_method_logging

apply_method_logging(SaleOrder)
