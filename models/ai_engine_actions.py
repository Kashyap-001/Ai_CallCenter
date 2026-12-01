# -*- coding: utf-8 -*-
"""Quote and ticket creation actions."""
import logging

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import config as odoo_config
from odoo.tools import html2plaintext

from odoo.addons.kashyap_ai_callcenter.models.engine_constants import (
    DEFAULT_REPLY_MAX_CHARS,
    RESPONSE_SCHEMA_INSTRUCTIONS,
)
from odoo.addons.kashyap_ai_callcenter.models.log_utils import apply_method_logging

_logger = logging.getLogger(__name__)


class AICallcenterEngine(models.AbstractModel):
    _inherit = "ai.callcenter.engine"

    def _find_product_for_quote(self, name):
        """Token-based match (same approach as _build_catalog_snippet) instead of blind
        substring on the raw LLM-echoed name — avoids picking an arbitrary DB-order match
        when the catalog has near-duplicate names (e.g. "Office Chair" vs "Office Chair —
        Deluxe Leather")."""
        Product = self.env["product.product"].sudo()
        tokens = self.env["ai.callcenter.knowledge.chunk"]._tokenize_query(name)
        candidates = Product.browse()
        if tokens:
            match_fields = ["name", "default_code", "barcode"]
            field_terms = [(field, "ilike", token) for token in tokens for field in match_fields]
            domain = [("sale_ok", "=", True)] + ["|"] * (len(field_terms) - 1) + field_terms
            candidates = Product.search(domain, limit=20)
        if not candidates:
            return Product.browse()
        exact = candidates.filtered(lambda p: p.name.strip().lower() == name.strip().lower())
        return exact[:1] or candidates[:1]

    def _create_quote(self, conversation, partner, config, quote_lines):
        if not partner:
            return None
        order_lines = []
        for line in quote_lines or []:
            name = (line.get("product_name") or "").strip()
            qty = line.get("quantity") or 1
            if not name:
                continue
            product = self._find_product_for_quote(name)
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
            try:
                sale_order.message_post(
                    body="This AI-drafted quotation exceeds the auto-approval limit "
                         "and is awaiting human review before being sent."
                )
            except Exception:
                # A failure here is just a non-critical annotation - must never sink an
                # already-successful quote creation and cause the customer to be told
                # "something went wrong" when a real quote was in fact created.
                _logger.exception(
                    "AI Call Center: failed to post approval-limit note on quote %s", sale_order.id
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
