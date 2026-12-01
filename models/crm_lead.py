# -*- coding: utf-8 -*-
import logging
from datetime import timedelta

from odoo import api, fields, models
from odoo.tools import config as odoo_config

_logger = logging.getLogger(__name__)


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
    ai_followup_sent = fields.Boolean(
        string="AI Follow-up Sent", default=False,
        help="Set once a stale-lead follow-up reminder has been sent, so it's only sent once.",
    )

    @api.model_create_multi
    def create(self, vals_list):
        leads = super().create(vals_list)
        webhook = self.env["ai.callcenter.webhook"].sudo()
        for lead in leads.filtered("ai_generated"):
            webhook.fire(
                "lead_created",
                {
                    "lead_id": lead.id,
                    "name": lead.name,
                    "partner_id": lead.partner_id.id,
                    "email_from": lead.email_from,
                },
                company_id=self.env.company.id,
            )
        return leads

    def _cron_ai_followup_stale_leads(self, days_threshold=3):
        """8.2 — extends the sale.order quote-reminder pattern to AI-generated leads
        that have gone quiet (still in an open, non-won, non-lost stage)."""
        cutoff = fields.Datetime.now() - timedelta(days=days_threshold)
        # Real bug, 2026-08-10 audit (M7, bounded part): this search had no company_id
        # filter at all - in a multi-company install, a single daily run would pick up
        # and message EVERY company's stale leads under whichever company this cron
        # happens to run as. Scoped to the cron's own running company for now.
        # ponytail: doesn't loop over every company (full multi-company cron execution
        # + ir.rule row-level isolation is the larger, separately-scoped M7 item) - a
        # second company's stale leads simply won't be picked up by this cron at all
        # until that larger fix lands, which is strictly safer than the current
        # cross-company leak.
        leads = self.search([
            ("ai_generated", "=", True),
            ("ai_followup_sent", "=", False),
            ("active", "=", True),
            ("stage_id.is_won", "=", False),
            ("create_date", "<=", cutoff),
            "|", ("company_id", "=", False), ("company_id", "=", self.env.company.id),
        ])
        engine = self.env["ai.callcenter.engine"]
        for lead in leads:
            try:
                # A DB-level error (not just a Python exception) leaves the cursor's
                # transaction aborted - every query after it, including the commit()
                # below, fails with InFailedSqlTransaction until rolled back. The
                # savepoint auto-rolls-back just this record's work on any exception,
                # so the except/commit below always run against a clean transaction.
                with self.env.cr.savepoint():
                    reminder = (
                        f"Hi! Just following up on your interest — is there anything I can help "
                        f"clarify about {lead.name}, or would you like to move forward?"
                    )
                    if engine._send_followup_reminder(lead.ai_conversation_id, reminder):
                        lead.ai_followup_sent = True
            except Exception:
                _logger.exception(
                    "AI Call Center: failed to send stale-lead follow-up for lead %s", lead.id
                )
            finally:
                if not odoo_config["test_enable"]:
                    self.env.cr.commit()

from odoo.addons.kashyap_ai_callcenter.models.log_utils import apply_method_logging

apply_method_logging(CrmLead)
