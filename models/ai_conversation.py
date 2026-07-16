# -*- coding: utf-8 -*-
import logging

from odoo import _, api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)


class AICallcenterConversation(models.Model):
    _name = "ai.callcenter.conversation"
    _description = "AI Call Center Conversation"
    _order = "write_date desc"
    _rec_name = "display_name"

    display_name = fields.Char(
        compute="_compute_display_name", store=True,
        help="Customer name and channel shown in lists and links.",
    )
    partner_id = fields.Many2one(
        "res.partner", string="Customer", index=True,
        help="Customer linked to this conversation for quotes, tickets and CRM.",
    )
    channel_id = fields.Many2one(
        "discuss.channel", string="Chat Channel",
        help="Live Chat discuss channel, if this conversation started on web chat.",
    )
    channel_type = fields.Selection(
        [("livechat", "Live Chat"), ("whatsapp", "WhatsApp"), ("other", "Other")],
        string="Channel",
        default="other",
        help="How the customer contacted you: Live Chat, WhatsApp, or other.",
    )
    state = fields.Selection(
        [
            ("active", "AI Handling"),
            ("escalated", "Escalated to Human"),
            ("resolved", "Resolved"),
        ],
        default="active",
        string="Status",
        help="AI Handling → Escalated or Resolved when done or handed off.",
    )
    last_intent = fields.Char(
        string="Last Detected Intent",
        help="AI classification of the latest message, e.g. sales_inquiry or complaint.",
    )
    last_confidence = fields.Float(
        string="Last Confidence",
        help="AI confidence score (0–1) for the last response. Below threshold triggers escalation.",
    )
    last_customer_message_at = fields.Datetime(
        string="Last Customer Message At",
        help="Timestamp of the last inbound message from the customer. Used "
             "to check WhatsApp's 24-hour free-form messaging window.",
    )
    sentiment = fields.Selection(
        [("positive", "Positive"), ("neutral", "Neutral"), ("negative", "Negative")],
        default="neutral",
        help="AI-detected tone of the customer's latest messages.",
    )
    summary = fields.Text(
        string="AI Summary",
        help="Rolling summary of the conversation for agents reviewing escalated chats.",
    )
    message_ids = fields.One2many(
        "ai.callcenter.message", "conversation_id", string="Messages",
        help="Full transcript of customer, AI, and human agent messages.",
    )
    message_count = fields.Integer(
        compute="_compute_message_count",
        help="Number of logged messages in this conversation.",
    )
    sale_order_ids = fields.One2many(
        "sale.order", "ai_conversation_id", string="Generated Quotations",
        help="Sales quotations drafted by the AI during this conversation.",
    )
    ticket_ids = fields.One2many(
        "ai.callcenter.support.ticket", "ai_conversation_id", string="Generated Tickets",
        help="Support tickets created by the AI from this conversation.",
    )
    lead_ids = fields.One2many(
        "crm.lead", "ai_conversation_id", string="Generated Leads",
        help="CRM leads or opportunities created from this conversation.",
    )
    verified_solution = fields.Boolean(
        string="Verified Good Example",
        default=False,
        help="Marked by a human agent as a resolution worth learning from. "
             "Adds the exchange to the AI's knowledge base.",
    )

    @api.depends("partner_id", "channel_type")
    def _compute_display_name(self):
        for rec in self:
            name = rec.partner_id.name or "Unknown Customer"
            rec.display_name = f"{name} ({dict(rec._fields['channel_type'].selection).get(rec.channel_type)})"

    @api.depends("message_ids")
    def _compute_message_count(self):
        for rec in self:
            rec.message_count = len(rec.message_ids)

    def action_mark_resolved(self):
        self.write({"state": "resolved"})

    def _extract_verified_qa(self):
        """Return (question, answer) from the last customer message and the AI's answer to it."""
        self.ensure_one()
        customer_msgs = self.message_ids.filtered(lambda m: m.author_type == "customer")
        answer_msgs = self.message_ids.filtered(
            lambda m: m.author_type in ("ai", "human_agent")
            and not (m.action_taken or "").startswith("escalate")
            and not (m.action_taken or "").startswith("failure")
        )
        question = customer_msgs[-1].body if customer_msgs else ""
        answer = answer_msgs[-1].body if answer_msgs else ""
        return question, answer

    def action_mark_verified_solution(self):
        """Mark this conversation as a good resolution and learn a Q&A from it."""
        for rec in self:
            if rec.verified_solution:
                continue
            question, answer = rec._extract_verified_qa()
            chunk = self.env["ai.callcenter.knowledge.chunk"]._create_auto_learned_qa(
                question, answer, source_conversation=rec,
            )
            if not chunk:
                raise UserError(_(
                    "Could not find a clear customer question and AI/agent answer in this "
                    "conversation to learn from."
                ))
            rec.write({"verified_solution": True})
            self.env["ai.callcenter.message"].create({
                "conversation_id": rec.id,
                "author_type": "ai",
                "body": _("Marked as a verified solution and added to the knowledge base."),
                "action_taken": "learn_verified",
            })

    def action_escalate(self, customer_message=None, forward_operator=True, failure_escalation=False):
        default_message = (
            "This conversation has been escalated to a human agent. "
            "An agent will join shortly."
        )
        message = (customer_message or default_message).strip()
        for rec in self:
            human_took_over = False
            if rec.channel_id and rec.channel_type == "livechat":
                human_took_over = rec.channel_id._pways_handoff_to_human_agent(
                    message,
                    forward_operator=forward_operator,
                )
                if failure_escalation:
                    rec.write({"state": "escalated"})
                    rec.channel_id.sudo()._pways_ai_deactivate()
                elif human_took_over:
                    rec.write({"state": "escalated"})
            elif rec.channel_type == "whatsapp" and rec.partner_id:
                engine = self.env["ai.callcenter.engine"]
                if engine._within_whatsapp_window(rec):
                    engine._deliver_whatsapp_message(rec, rec.partner_id, message)
                else:
                    # Outside the 24h window: WhatsApp rejects free-form messages without
                    # a template, so don't attempt to send this system notice — the
                    # conversation still escalates, the customer just isn't notified here.
                    _logger.warning(
                        "AI Call Center: WhatsApp 24h window expired for conversation %s — "
                        "escalation notice not sent to the customer.",
                        rec.id,
                    )
                rec.write({"state": "escalated"})
            elif failure_escalation:
                rec.write({"state": "escalated"})


class AICallcenterMessage(models.Model):
    _name = "ai.callcenter.message"
    _description = "AI Call Center Message Log"
    _order = "create_date asc"

    conversation_id = fields.Many2one(
        "ai.callcenter.conversation", string="Conversation", ondelete="cascade", index=True,
        help="Parent conversation this message belongs to.",
    )
    author_type = fields.Selection(
        [("customer", "Customer"), ("ai", "AI Agent"), ("human_agent", "Human Agent")],
        required=True,
        help="Who sent this message: the customer, the AI bot, or a human agent.",
    )
    body = fields.Text(
        string="Message",
        help="Short reply sent to the customer (the moral/takeaway).",
    )
    full_body = fields.Text(
        string="Full Answer (internal)",
        help="Complete answer from Odoo data before shortening for the customer.",
    )
    intent = fields.Char(
        string="Detected Intent",
        help="Intent the AI detected for this message, if applicable.",
    )
    confidence = fields.Float(
        string="Confidence",
        help="AI confidence (0–1) when this message was generated or classified.",
    )
    action_taken = fields.Char(
        string="Action Taken",
        help="Automated action triggered, e.g. create_quote, create_ticket, escalate.",
    )

from odoo.addons.pways_ai_callcenter.models.log_utils import apply_method_logging

apply_method_logging(AICallcenterConversation)
apply_method_logging(AICallcenterMessage)
