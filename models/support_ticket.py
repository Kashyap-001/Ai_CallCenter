# -*- coding: utf-8 -*-
from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import html2plaintext


class AICallcenterSupportTicket(models.Model):
    _name = "ai.callcenter.support.ticket"
    _description = "AI Call Center Support Ticket"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "priority desc, create_date desc, id desc"

    name = fields.Char(
        string="Subject", required=True, tracking=True,
        help="Short summary of the customer's issue.",
    )
    description = fields.Html(
        string="Description",
        help="Detailed description including context from the AI conversation.",
    )
    partner_id = fields.Many2one(
        "res.partner", string="Customer", tracking=True, index=True,
        help="Customer who reported this issue.",
    )
    team_id = fields.Many2one(
        "ai.callcenter.support.team", string="Team", tracking=True, index=True,
        help="Support team responsible for handling this ticket.",
    )
    stage_id = fields.Many2one(
        "ai.callcenter.support.stage",
        string="Stage",
        tracking=True,
        index=True,
        group_expand="_read_group_stage_ids",
        default=lambda self: self._default_stage_id(),
        help="Current stage in the team's support pipeline.",
    )
    priority = fields.Selection(
        [
            ("0", "Low"),
            ("1", "Medium"),
            ("2", "High"),
            ("3", "Urgent"),
        ],
        default="1",
        tracking=True,
        help="Urgency level set by the AI or adjusted by agents.",
    )
    category = fields.Char(
        string="Category", tracking=True,
        help="Issue category, e.g. Billing, Technical, Delivery.",
    )
    ai_conversation_id = fields.Many2one(
        "ai.callcenter.conversation", string="AI Conversation", ondelete="set null",
        help="Conversation that led to this ticket, if created by the AI.",
    )
    ai_generated = fields.Boolean(
        string="Created by AI Agent", default=False,
        help="Checked when the AI agent auto-created this ticket.",
    )
    company_id = fields.Many2one(
        "res.company", default=lambda self: self.env.company,
        help="Company this ticket belongs to in multi-company setups.",
    )
    active = fields.Boolean(
        default=True,
        help="Uncheck to archive closed tickets while keeping history.",
    )
    verified_solution = fields.Boolean(
        string="Verified Good Example",
        default=False,
        tracking=True,
        help="Marked by a human agent as a resolution worth learning from. "
             "Adds the exchange to the AI's knowledge base.",
    )
    partner_sale_order_count = fields.Integer(compute="_compute_partner_stat_counts")
    partner_invoice_count = fields.Integer(compute="_compute_partner_stat_counts")
    partner_open_ticket_count = fields.Integer(compute="_compute_partner_stat_counts")

    @api.depends("partner_id")
    def _compute_partner_stat_counts(self):
        has_sale = "sale.order" in self.env
        has_invoice = "account.move" in self.env
        for ticket in self:
            partner = ticket.partner_id
            ticket.partner_sale_order_count = (
                self.env["sale.order"].search_count([("partner_id", "=", partner.id)])
                if partner and has_sale else 0
            )
            ticket.partner_invoice_count = (
                self.env["account.move"].search_count([
                    ("partner_id", "=", partner.id),
                    ("move_type", "in", ["out_invoice", "out_refund"]),
                ])
                if partner and has_invoice else 0
            )
            ticket.partner_open_ticket_count = (
                self.search_count([
                    ("partner_id", "=", partner.id),
                    ("id", "!=", ticket._origin.id),
                    ("stage_id.is_close", "=", False),
                ])
                if partner else 0
            )

    def action_view_partner_sale_orders(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": "Sales Orders",
            "res_model": "sale.order",
            "view_mode": "list,form",
            "domain": [("partner_id", "=", self.partner_id.id)],
        }

    def action_view_partner_invoices(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": "Invoices",
            "res_model": "account.move",
            "view_mode": "list,form",
            "domain": [
                ("partner_id", "=", self.partner_id.id),
                ("move_type", "in", ["out_invoice", "out_refund"]),
            ],
        }

    def action_view_partner_open_tickets(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": "Open Tickets",
            "res_model": "ai.callcenter.support.ticket",
            "view_mode": "list,form",
            "domain": [
                ("partner_id", "=", self.partner_id.id),
                ("id", "!=", self.id),
                ("stage_id.is_close", "=", False),
            ],
        }

    @api.model
    def _default_stage_id(self):
        team_id = self.env.context.get("default_team_id")
        domain = [("is_close", "=", False)]
        if team_id:
            domain.append(("team_id", "=", team_id))
        stage = self.env["ai.callcenter.support.stage"].search(domain, order="sequence", limit=1)
        return stage.id if stage else False

    @api.model
    def _read_group_stage_ids(self, stages, domain):
        team_id = self.env.context.get("default_team_id")
        search_domain = []
        if team_id:
            search_domain.append(("team_id", "=", team_id))
        return self.env["ai.callcenter.support.stage"].search(search_domain, order="sequence")

    def _last_agent_chatter_reply(self):
        """Return the last manually-written chatter note/comment from a real internal user.

        Odoo's own "Log a note" defaults message_type to "notification" (not "comment"),
        so this doesn't filter on message_type — it excludes automated field-tracking
        entries (stage/priority changes, etc.) via tracking_value_ids instead.
        """
        self.ensure_one()
        comments = self.message_ids.filtered(
            lambda m: m.body and not m.tracking_value_ids and m.author_id and m.author_id.user_ids
        ).sorted(key=lambda m: m.id)
        return html2plaintext(comments[-1].body) if comments else ""

    def action_mark_verified_solution(self):
        """Mark this ticket as a good resolution and learn a Q&A from it.

        Prefers the linked AI conversation's own transcript (customer question +
        AI/agent answer); falls back to the ticket's description + last chatter
        comment when there's no conversation or it has no clean Q&A pair to learn.
        """
        for rec in self:
            if rec.verified_solution:
                continue
            learned = bool(rec.ai_conversation_id and rec.ai_conversation_id.verified_solution)
            if rec.ai_conversation_id and not learned:
                try:
                    rec.ai_conversation_id.action_mark_verified_solution()
                    learned = True
                except UserError:
                    learned = False
            if not learned:
                question = html2plaintext(rec.description or "") or rec.name
                answer = rec._last_agent_chatter_reply()
                chunk = self.env["ai.callcenter.knowledge.chunk"]._create_auto_learned_qa(
                    question,
                    answer,
                    company_id=rec.company_id.id,
                    source_conversation=rec.ai_conversation_id,
                )
                if not chunk:
                    raise UserError(_(
                        "Add a resolution note in the chatter before marking this ticket "
                        "as a verified solution."
                    ))
            rec.write({"verified_solution": True})
            rec.message_post(body=_("Marked as a verified solution and added to the AI knowledge base."))

from odoo.addons.pways_ai_callcenter.models.log_utils import apply_method_logging

apply_method_logging(AICallcenterSupportTicket)
