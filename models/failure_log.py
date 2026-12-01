# -*- coding: utf-8 -*-
from odoo import api, fields, models


class AICallcenterFailureLog(models.Model):
    _name = "ai.callcenter.failure.log"
    _description = "AI Call Center Failure Log"
    _order = "create_date desc"

    name = fields.Char(string="Reference", compute="_compute_name", store=True)
    failure_type = fields.Selection(
        [
            ("llm_failure", "LLM / AI Failure"),
            ("budget_exceeded", "Daily Budget Exceeded"),
            ("outside_business_hours", "Outside Business Hours"),
            ("queue_failure", "Queue Processing Failure"),
            ("whatsapp_delivery", "WhatsApp Delivery Failure"),
            ("configuration", "Configuration Error"),
            ("other", "Other"),
        ],
        string="Failure Type",
        required=True,
        default="llm_failure",
        index=True,
    )
    state = fields.Selection(
        [("open", "Open"), ("handled", "Handled")],
        string="Status",
        default="open",
        index=True,
    )
    conversation_id = fields.Many2one(
        "ai.callcenter.conversation",
        string="Conversation",
        ondelete="set null",
        index=True,
    )
    queue_id = fields.Many2one(
        "ai.callcenter.queue",
        string="Queue Job",
        ondelete="set null",
    )
    partner_id = fields.Many2one("res.partner", string="Customer", index=True)
    channel_id = fields.Many2one("discuss.channel", string="Chat Channel")
    channel_type = fields.Selection(
        [("livechat", "Live Chat"), ("whatsapp", "WhatsApp"), ("other", "Other")],
        string="Channel",
    )
    customer_message = fields.Text(string="Customer Message")
    error_message = fields.Text(string="Error Summary", required=True)
    technical_detail = fields.Text(string="Technical Detail")
    handoff_message = fields.Text(
        string="Message Sent to Customer",
        help="The redirect / handoff message posted to the customer when this failure occurred.",
    )
    company_id = fields.Many2one(
        "res.company",
        string="Company",
        default=lambda self: self.env.company,
    )

    @api.depends("failure_type", "partner_id", "create_date")
    def _compute_name(self):
        for log in self:
            customer = log.partner_id.name or "Visitor"
            label = dict(log._fields["failure_type"].selection).get(
                log.failure_type, log.failure_type
            )
            when = fields.Datetime.to_string(log.create_date) if log.create_date else ""
            log.name = f"{label} — {customer} ({when})" if when else f"{label} — {customer}"

    def action_mark_handled(self):
        self.write({"state": "handled"})

from odoo.addons.kashyap_ai_callcenter.models.log_utils import apply_method_logging

apply_method_logging(AICallcenterFailureLog)
