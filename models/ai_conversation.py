# -*- coding: utf-8 -*-
import logging
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import config as odoo_config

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
    handoff_summary = fields.Text(
        string="Handoff Summary",
        readonly=True,
        help="AI-generated summary of the conversation, written when escalating to a human "
             "agent (if enabled in Settings), so the agent doesn't have to re-read the thread.",
    )
    csat_rating = fields.Float(
        string="Customer Rating",
        readonly=True,
        help="Post-chat satisfaction rating (0-5) submitted via Live Chat's native rating "
             "widget, logged here for AI-vs-human performance comparison.",
    )
    internal_notes = fields.Text(
        string="Internal Notes",
        help="Agent-only notes about this conversation. Never sent to the customer.",
    )
    abandonment_recovery_sent = fields.Boolean(
        default=False,
        help="Set once an abandoned-chat recovery message has been sent, so it's only sent once.",
    )
    user_id = fields.Many2one(
        "res.users", string="Assigned Agent",
        help="Human agent currently handling this conversation.",
    )
    escalated_at = fields.Datetime(
        readonly=True,
        help="When this conversation first became escalated. Cleared if it returns to "
             "AI Handling/Resolved, so a later re-escalation gets a fresh SLA timer.",
    )
    escalated_hours_ago = fields.Float(
        string="Escalated (h ago)",
        compute="_compute_escalated_hours_ago",
        help="Hours since this conversation was escalated — the SLA clock for the agent queue.",
    )

    @api.depends("escalated_at")
    def _compute_escalated_hours_ago(self):
        now = fields.Datetime.now()
        for rec in self:
            rec.escalated_hours_ago = (
                (now - rec.escalated_at).total_seconds() / 3600.0 if rec.escalated_at else 0.0
            )

    def write(self, vals):
        if vals.get("state") == "escalated":
            newly_escalated = self.filtered(lambda r: r.state != "escalated")
            if newly_escalated:
                super(AICallcenterConversation, newly_escalated).write(
                    dict(vals, escalated_at=fields.Datetime.now())
                )
                remaining = self - newly_escalated
                return super(AICallcenterConversation, remaining).write(vals) if remaining else True
        elif "state" in vals and vals["state"] != "escalated" and "escalated_at" not in vals:
            vals = dict(vals, escalated_at=False)
        return super().write(vals)
    last_customer_message_at = fields.Datetime(
        string="Last Customer Message At",
        help="Timestamp of the last inbound message from the customer. Used "
             "to check WhatsApp's 24-hour free-form messaging window.",
    )
    whatsapp_window_hours_left = fields.Float(
        string="WhatsApp Window Left (h)",
        compute="_compute_whatsapp_window_hours_left",
        help="Hours remaining in WhatsApp's 24h free-form messaging window before a "
             "template message is required to reach back out. WhatsApp conversations only.",
    )

    @api.depends("channel_type", "last_customer_message_at")
    def _compute_whatsapp_window_hours_left(self):
        now = fields.Datetime.now()
        for rec in self:
            if rec.channel_type != "whatsapp" or not rec.last_customer_message_at:
                rec.whatsapp_window_hours_left = 0.0
                continue
            elapsed_hours = (now - rec.last_customer_message_at).total_seconds() / 3600.0
            rec.whatsapp_window_hours_left = max(0.0, 24.0 - elapsed_hours)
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

    @api.model
    def _cron_recover_abandoned_conversations(self, minutes_threshold=15):
        """8.3 — if the AI replied and the customer never came back, send one
        re-engagement nudge. Only targets conversations still being AI-handled
        (not already escalated/resolved) whose most recent message was the AI's own
        (i.e. genuinely waiting on the customer, not mid-escalation or already closed)."""
        cutoff = fields.Datetime.now() - timedelta(minutes=minutes_threshold)
        candidates = self.search([
            ("state", "=", "active"),
            ("abandonment_recovery_sent", "=", False),
            ("last_customer_message_at", "<=", cutoff),
        ])
        engine = self.env["ai.callcenter.engine"]
        recovery_text = "Are you still there? Let me know if you need anything else!"
        for conversation in candidates:
            try:
                # The savepoint auto-rolls-back just this record's work on any
                # exception (including a DB-level error, which would otherwise leave
                # the whole transaction aborted and crash the commit() below).
                with self.env.cr.savepoint():
                    last_message = (
                        conversation.message_ids.sorted("id")[-1:] if conversation.message_ids else False
                    )
                    if not last_message or last_message.author_type != "ai":
                        continue
                    if engine._send_followup_reminder(
                        conversation, recovery_text, action_taken="abandonment_recovery"
                    ):
                        conversation.abandonment_recovery_sent = True
            except Exception:
                _logger.exception(
                    "AI Call Center: failed to send abandonment-recovery nudge for "
                    "conversation %s", conversation.id,
                )
            finally:
                if not odoo_config["test_enable"]:
                    self.env.cr.commit()

    def action_mark_resolved(self):
        icp = self.env["ir.config_parameter"].sudo()
        closing_enabled = icp.get_param(
            "kashyap_ai_callcenter.closing_message_enabled", "True"
        ) in ("True", "1", True)
        closing_message = icp.get_param(
            "kashyap_ai_callcenter.closing_message",
            "Thanks for chatting with us! If you need anything else, feel free to reach out again.",
        ).strip()
        engine = self.env["ai.callcenter.engine"]
        webhook = self.env["ai.callcenter.webhook"].sudo()
        for rec in self:
            if rec.state != "resolved":
                webhook.fire("resolve", rec._webhook_payload(), company_id=self.env.company.id)
            if closing_enabled and closing_message and rec.state != "resolved":
                if rec.channel_id and rec.channel_type == "livechat" and not rec.channel_id.livechat_end_dt:
                    author = rec.channel_id._kashyap_ai_author_partner()
                    rec.channel_id.sudo().message_post(
                        body=closing_message,
                        message_type="comment",
                        subtype_xmlid="mail.mt_comment",
                        author_id=author.id if author else False,
                    )
                elif rec.channel_type == "whatsapp" and rec.partner_id:
                    if engine._within_whatsapp_window(rec):
                        engine._deliver_whatsapp_message(rec, rec.partner_id, closing_message)
                    else:
                        _logger.warning(
                            "AI Call Center: WhatsApp 24h window expired for conversation %s — "
                            "closing message not sent to the customer.",
                            rec.id,
                        )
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

    def _webhook_payload(self):
        self.ensure_one()
        return {
            "conversation_id": self.id,
            "partner_id": self.partner_id.id,
            "partner_name": self.partner_id.name,
            "channel_type": self.channel_type,
            "state": self.state,
            "last_intent": self.last_intent,
            "sentiment": self.sentiment,
        }

    def _run_escalation_server_action(self):
        """8.5 — optional admin-configured ir.actions.server, run once per real escalation."""
        self.ensure_one()
        action_id = self.env["ir.config_parameter"].sudo().get_param(
            "kashyap_ai_callcenter.escalation_server_action_id"
        )
        if not action_id:
            return
        action = self.env["ir.actions.server"].sudo().browse(int(action_id)).exists()
        if not action:
            return
        action.with_context(active_model=self._name, active_id=self.id, active_ids=self.ids).run()

    def _maybe_generate_handoff_summary(self):
        self.ensure_one()
        engine = self.env["ai.callcenter.engine"]
        config = engine._get_config()
        summary = engine._generate_handoff_summary(self, config)
        if summary:
            self.handoff_summary = summary

    def action_take_over(self):
        """6.2 — one-click: escalate (pausing the AI) + assign this conversation to me."""
        self.ensure_one()
        if self.state != "escalated":
            self.action_escalate()
        self.user_id = self.env.user

    def action_escalate(self, customer_message=None, forward_operator=True, failure_escalation=False):
        default_message = (
            "This conversation has been escalated to a human agent. "
            "An agent will join shortly."
        )
        message = (customer_message or default_message).strip()
        for rec in self:
            if rec.state != "escalated":
                if not rec.handoff_summary:
                    rec._maybe_generate_handoff_summary()
                rec._run_escalation_server_action()
                self.env["ai.callcenter.webhook"].sudo().fire(
                    "escalate", rec._webhook_payload(), company_id=self.env.company.id
                )
            if rec.channel_id and rec.channel_type == "livechat":
                # human_took_over used to gate the state write below - that's the bug:
                # with no operator online, state never flipped to "escalated", so every
                # later qualifying turn re-ran the once-per-escalation block above
                # (webhook, server action, handoff summary) again. State now always
                # flips once the once-per-escalation actions have run, matching the
                # WhatsApp branch below - human_took_over still only gates whether the
                # AI is force-deactivated on this channel via failure_escalation.
                rec.channel_id._kashyap_handoff_to_human_agent(
                    message,
                    forward_operator=forward_operator,
                )
                if failure_escalation:
                    rec.channel_id.sudo()._kashyap_ai_deactivate()
                rec.write({"state": "escalated"})
            elif rec.channel_type == "whatsapp" and rec.partner_id:
                engine = self.env["ai.callcenter.engine"]
                if engine._within_whatsapp_window(rec):
                    engine._deliver_whatsapp_message(
                        rec, rec.partner_id, message, already_escalating=True
                    )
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
    sentiment = fields.Selection(
        [("positive", "Positive"), ("neutral", "Neutral"), ("negative", "Negative")],
        help="AI-detected sentiment for this turn (AI messages only), used to detect "
             "sustained negative sentiment across consecutive turns.",
    )

    def action_promote_to_quick_answer(self):
        """One-click: turn a good AI/agent reply into a draft Quick Answer for review."""
        self.ensure_one()
        if self.author_type not in ("ai", "human_agent"):
            raise UserError(_("Only AI or agent replies can be promoted to a quick answer."))
        ordered = self.conversation_id.message_ids
        idx = list(ordered.ids).index(self.id)
        customer_msgs_before = ordered[:idx].filtered(lambda m: m.author_type == "customer")
        question = (customer_msgs_before[-1].body if customer_msgs_before else "").strip()
        if not question:
            raise UserError(_("Could not find the customer's question for this reply."))
        quick_answer = self.env["ai.callcenter.quick.answer"].create({
            "name": _("Promoted: %s", question[:60]),
            "trigger_type": "contains",
            "trigger_value": question[:200],
            "reply": self.body or "",
            "active": False,
        })
        return {
            "type": "ir.actions.act_window",
            "name": _("Review Promoted Quick Answer"),
            "res_model": "ai.callcenter.quick.answer",
            "res_id": quick_answer.id,
            "view_mode": "form",
            "target": "current",
        }

from odoo.addons.kashyap_ai_callcenter.models.log_utils import apply_method_logging

apply_method_logging(AICallcenterConversation)
apply_method_logging(AICallcenterMessage)
