# -*- coding: utf-8 -*-
"""Quote and ticket creation actions."""
from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import config as odoo_config
from odoo.tools import html2plaintext

from odoo.addons.pways_ai_callcenter.models.engine_constants import (
    DEFAULT_REPLY_MAX_CHARS,
    RESPONSE_SCHEMA_INSTRUCTIONS,
)
from odoo.addons.pways_ai_callcenter.models.log_utils import apply_method_logging


class AICallcenterEngine(models.AbstractModel):
    _inherit = "ai.callcenter.engine"

    def _create_quote(self, conversation, partner, config, quote_lines):
        if not partner:
            return None
        Product = self.env["product.product"].sudo()
        order_lines = []
        for line in quote_lines or []:
            name = (line.get("product_name") or "").strip()
            qty = line.get("quantity") or 1
            if not name:
                continue
            product = Product.search([("name", "ilike", name)], limit=1)
            if product:
                order_lines.append((0, 0, {"product_id": product.id, "product_uom_qty": qty}))
        if not order_lines:
            return None

        sale_order = self.env["sale.order"].sudo().create(
            {
                "partner_id": partner.id,
                "order_line": order_lines,
                "ai_conversation_id": conversation.id,
                "ai_generated": True,
            }
        )
        if config["quote_approval_limit"] and sale_order.amount_untaxed > config["quote_approval_limit"]:
            sale_order.message_post(
                body="This AI-drafted quotation exceeds the auto-approval limit "
                     "and is awaiting human review before being sent."
            )
        return sale_order

    def _create_ticket(self, conversation, partner, config, ai_data):
        Ticket = self.env["ai.callcenter.support.ticket"].sudo()
        priority = str(ai_data.get("ticket_priority") or "1")
        if priority not in ("0", "1", "2", "3"):
            priority = "1"
        vals = {
            "name": ai_data.get("ticket_category") or "Customer Query via AI Agent",
            "description": ai_data.get("ticket_summary") or ai_data.get("reply") or "",
            "partner_id": partner.id if partner else False,
            "priority": priority,
            "category": ai_data.get("ticket_category") or "",
            "ai_conversation_id": conversation.id,
            "ai_generated": True,
        }
        team = self.env["ai.callcenter.support.team"].sudo().resolve_team_for_intent(
            ai_data.get("intent"),
            company_id=self.env.company.id,
            fallback_team_id=config.get("support_team_id"),
        )
        if team:
            vals["team_id"] = team.id
        return Ticket.create(vals)

apply_method_logging(AICallcenterEngine)
