# -*- coding: utf-8 -*-
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestLeadGeneration(TransactionCase):
    """A quote drafted by the AI should also log a CRM lead (pipeline visibility),
    without duplicating leads on repeat quotes in the same conversation, and the
    generic create_lead data-access path must never crash when the LLM's own
    create_vals omits the required "name" field."""

    def setUp(self):
        super().setUp()
        self.env["ir.config_parameter"].sudo().set_param(
            "kashyap_ai_callcenter.data_access_enabled", "True"
        )
        self.partner = self.env["res.partner"].create({"name": "Lead Gen Customer"})
        self.product = self.env["product.product"].create({
            "name": "Lead Gen Widget", "list_price": 10.0, "sale_ok": True,
        })
        self.conversation = self.env["ai.callcenter.conversation"].sudo().create({
            "partner_id": self.partner.id, "channel_type": "livechat",
        })
        self.engine = self.env["ai.callcenter.engine"].sudo()
        self.config = {"quote_approval_limit": 0, "data_access_enabled": True}

    def test_create_quote_also_creates_a_lead(self):
        order = self.engine._create_quote(
            self.conversation, self.partner, self.config,
            [{"product_name": "Lead Gen Widget", "quantity": 1}],
        )
        self.assertTrue(order)
        lead = self.engine._create_lead_for_quote(
            self.conversation, self.partner, self.config,
            {"quote_lines": [{"product_name": "Lead Gen Widget"}], "reply": "Sure!"},
        )
        self.assertTrue(lead)
        self.assertEqual(self.conversation.lead_ids, lead)
        self.assertIn("Lead Gen Widget", lead.name)

    def test_second_quote_in_same_conversation_does_not_duplicate_lead(self):
        first = self.engine._create_lead_for_quote(
            self.conversation, self.partner, self.config,
            {"quote_lines": [{"product_name": "Lead Gen Widget"}], "reply": "Sure!"},
        )
        self.assertTrue(first)
        second = self.engine._create_lead_for_quote(
            self.conversation, self.partner, self.config,
            {"quote_lines": [{"product_name": "Lead Gen Widget"}], "reply": "Sure again!"},
        )
        self.assertFalse(second)
        self.assertEqual(len(self.conversation.lead_ids), 1)

    def test_create_lead_defaults_name_when_llm_omits_it(self):
        # Regression: an empty/partial create_vals from the LLM must never hit the
        # DB NOT NULL constraint on crm.lead.name.
        record = self.engine._create_via_data_access(
            "create_lead", self.conversation, self.partner, self.config,
            {"reply": "We do carry that!"},
        )
        self.assertTrue(record)
        self.assertTrue(record.name)
