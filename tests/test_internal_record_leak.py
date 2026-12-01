# -*- coding: utf-8 -*-
"""Real bug, 2026-08-10 live behavioral check: process_incoming_message unconditionally
appended the internal record's own identifier (quotation number, ticket id, or a generic
data-access record's display_name) to the customer-facing reply, regardless of what the
LLM itself said - a deterministic, code-level instance of the exact leak the system
prompt's "never mention the internal record" rule (engine_constants.py) is meant to
prevent, not just an LLM instruction-following gap. Confirmed live: a real reply ended
with "I've created AI Check Customer - keyboard catalog inquiry for you." - matching this
code's append template exactly."""
from unittest.mock import patch

from odoo.tests import TransactionCase, tagged


def _llm_payload(*, action, reply="Sure, here's what you need to know.", **extra):
    payload = {
        "reply": reply, "full_answer": reply, "intent": "general_question",
        "sentiment": "neutral", "confidence": 0.95, "action": action,
        "quote_lines": [], "ticket_priority": "1", "ticket_category": "General",
        "ticket_summary": "Customer issue",
    }
    payload.update(extra)
    return payload


@tagged("post_install", "-at_install")
class TestInternalRecordNotLeakedInReply(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        icp = cls.env["ir.config_parameter"].sudo()
        icp.set_param("kashyap_ai_callcenter.enabled", "True")
        icp.set_param("kashyap_ai_callcenter.instant_ack_enabled", "False")
        icp.set_param("kashyap_ai_callcenter.knowledge_enabled", "False")
        icp.set_param("kashyap_ai_callcenter.quick_answer_enabled", "False")
        icp.set_param("kashyap_ai_callcenter.auto_create_quote", "True")
        icp.set_param("kashyap_ai_callcenter.auto_create_ticket", "True")
        icp.set_param("kashyap_ai_callcenter.data_access_enabled", "True")
        cls.product = cls.env["product.product"].create({
            "name": "Leak Test Widget", "list_price": 25.0, "sale_ok": True,
        })
        cls.partner = cls.env["res.partner"].create({"name": "Leak Test Customer"})
        cls.engine = cls.env["ai.callcenter.engine"].sudo()

    def _process(self, action, **extra):
        payload = _llm_payload(action=action, **extra)
        with patch.object(type(self.engine), "_call_llm", return_value=(payload, None)):
            return self.engine.process_incoming_message(self.partner, False, "whatsapp", "hi")

    def test_quote_reply_does_not_leak_the_quotation_number(self):
        reply = self._process(
            "create_quote", quote_lines=[{"product_name": "Leak Test Widget", "quantity": 1}],
        )
        order = self.env["sale.order"].search([("partner_id", "=", self.partner.id)], limit=1)
        self.assertTrue(order)
        self.assertNotIn(order.name, reply)

    def test_ticket_reply_does_not_leak_the_ticket_id(self):
        reply = self._process("create_ticket")
        ticket = self.env["ai.callcenter.support.ticket"].search(
            [("partner_id", "=", self.partner.id)], limit=1
        )
        self.assertTrue(ticket)
        self.assertNotIn(f"#{ticket.id}", reply)

    def test_generic_create_lead_reply_does_not_leak_the_lead_name(self):
        reply = self._process(
            "create_lead", create_vals={"name": "Very Specific Internal Lead Title"},
        )
        lead = self.env["crm.lead"].search([("partner_id", "=", self.partner.id)], limit=1)
        self.assertTrue(lead)
        self.assertNotIn(lead.name, reply)
        self.assertNotIn("Very Specific Internal Lead Title", reply)
