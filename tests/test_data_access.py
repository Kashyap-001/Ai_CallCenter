# -*- coding: utf-8 -*-
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestDataAccess(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.customer = cls.env["res.partner"].create({"name": "Data Access Customer"})
        cls.access_model = cls.env["ai.callcenter.data.access"].sudo()

    def test_sale_order_read_snippet_for_partner(self):
        if "sale.order" not in self.env:
            self.skipTest("sale module required")
        order = self.env["sale.order"].sudo().create({
            "partner_id": self.customer.id,
            "ai_generated": True,
        })
        access = self.access_model.search([
            ("model_name", "=", "sale.order"),
            ("access_mode", "=", "read"),
        ], limit=1)
        if not access:
            model = self.env["ir.model"].sudo().search([("model", "=", "sale.order")], limit=1)
            access = self.access_model.create({
                "name": "Test Sales Orders",
                "model_id": model.id,
                "access_mode": "read",
                "partner_field": "partner_id",
                "field_names": "name,state,amount_total",
            })
        snippet = access.build_snippet(self.customer, body_text=order.name)
        self.assertIn(order.name, snippet)

    def test_create_ticket_via_data_access(self):
        access = self.access_model.search([
            ("create_action_key", "=", "create_ticket"),
        ], limit=1)
        self.assertTrue(access)
        conversation = self.env["ai.callcenter.conversation"].sudo().create({
            "partner_id": self.customer.id,
            "channel_type": "livechat",
        })
        ticket = access.execute_create(
            self.customer,
            conversation,
            {"name": "Billing issue", "description": "Customer cannot pay invoice.", "priority": "2"},
        )
        self.assertTrue(ticket)
        self.assertEqual(ticket.partner_id, self.customer)

    def test_extra_vals_bypasses_create_field_names_whitelist(self):
        """Real bug found 2026-07-20: execute_create's llm_vals is filtered through
        create_field_names, silently dropping trusted server-computed values (e.g.
        intent-based team/stage routing) that were never meant to be LLM-writable."""
        access = self.access_model.search([
            ("create_action_key", "=", "create_ticket"),
        ], limit=1)
        team = self.env["ai.callcenter.support.team"].create({"name": "Extra Vals Test Team"})
        conversation = self.env["ai.callcenter.conversation"].sudo().create({
            "partner_id": self.customer.id, "channel_type": "livechat",
        })
        ticket = access.execute_create(
            self.customer, conversation,
            {"name": "Test", "description": "Test"},
            extra_vals={"team_id": team.id},
        )
        self.assertEqual(ticket.team_id, team)

    def test_llm_vals_still_filtered_when_extra_vals_present(self):
        """extra_vals must not accidentally widen what the LLM itself can set."""
        access = self.access_model.search([
            ("create_action_key", "=", "create_ticket"),
        ], limit=1)
        conversation = self.env["ai.callcenter.conversation"].sudo().create({
            "partner_id": self.customer.id, "channel_type": "livechat",
        })
        ticket = access.execute_create(
            self.customer, conversation,
            {"name": "Test", "ai_generated": False},  # ai_generated not in create_field_names
            extra_vals={},
        )
        self.assertTrue(ticket.ai_generated)  # create_defaults still wins, LLM couldn't override it
        self.assertTrue(ticket.ai_generated)

    def test_create_lead_via_data_access(self):
        access = self.access_model.search([
            ("create_action_key", "=", "create_lead"),
        ], limit=1)
        self.assertTrue(access)
        conversation = self.env["ai.callcenter.conversation"].sudo().create({
            "partner_id": self.customer.id,
            "channel_type": "livechat",
        })
        lead = access.execute_create(
            self.customer,
            conversation,
            {"name": "Interested in bulk pricing", "email_from": "customer@example.com"},
        )
        self.assertTrue(lead)
        self.assertEqual(lead.partner_id, self.customer)
        self.assertTrue(lead.ai_generated)
        self.assertEqual(lead.ai_conversation_id, conversation)

    def test_create_lead_action_advertised_in_system_prompt(self):
        engine = self.env["ai.callcenter.engine"]
        config = engine._get_config()
        prompt = engine._build_system_prompt(config, "hi", self.customer)
        self.assertIn("create_lead", prompt)

    def test_build_all_snippets_enabled(self):
        icp = self.env["ir.config_parameter"].sudo()
        icp.set_param("kashyap_ai_callcenter.data_access_enabled", "True")
        engine = self.env["ai.callcenter.engine"].sudo()
        config = engine._get_config()
        snippet = engine._build_customer_data_snippet(self.customer, "order status", config)
        self.assertIn("CUSTOMER ODOO DATA", snippet)

    def test_ensure_delivery_access_idempotent(self):
        if "stock.picking" not in self.env:
            self.skipTest("stock module required")
        self.access_model._ensure_delivery_access()
        self.assertEqual(self.access_model.search_count([("model_name", "=", "stock.picking")]), 1)
        self.access_model._ensure_delivery_access()
        self.assertEqual(self.access_model.search_count([("model_name", "=", "stock.picking")]), 1)

    def test_ensure_invoice_access_idempotent(self):
        if "account.move" not in self.env:
            self.skipTest("account module required")
        self.access_model._ensure_invoice_access()
        self.assertEqual(self.access_model.search_count([("model_name", "=", "account.move")]), 1)
        self.access_model._ensure_invoice_access()
        self.assertEqual(self.access_model.search_count([("model_name", "=", "account.move")]), 1)

    def test_build_snippet_falls_back_to_recent_records_on_no_token_match(self):
        if "account.move" not in self.env:
            self.skipTest("account module required")
        self.access_model._ensure_invoice_access()
        access = self.access_model.search([("model_name", "=", "account.move")], limit=1)
        invoice = self.env["account.move"].sudo().create({
            "move_type": "out_invoice",
            "partner_id": self.customer.id,
            "invoice_line_ids": [(0, 0, {"name": "Test line", "quantity": 1, "price_unit": 10.0})],
        })
        invoice.action_post()
        # A natural-language question never contains the literal invoice number, so the
        # token-match domain finds nothing — build_snippet must fall back to recent records
        # instead of silently reporting "None".
        snippet = access.build_snippet(self.customer, body_text="what's my invoice status")
        self.assertIn(invoice.name, snippet)

    def _enable_partner_notes_access_setting(self):
        # M1: this AI Data Access entry is opt-in (off by default) since Settings
        # 2026-07-22 - enable it explicitly for tests that exercise its own creation.
        icp = self.env["ir.config_parameter"].sudo()
        icp.set_param("kashyap_ai_callcenter.partner_notes_access_enabled", "True")
        self.addCleanup(icp.set_param, "kashyap_ai_callcenter.partner_notes_access_enabled", "False")

    def test_ensure_partner_notes_access_scopes_to_customer(self):
        self._enable_partner_notes_access_setting()
        self.access_model._ensure_partner_notes_access()
        access = self.access_model.search([("model_name", "=", "res.partner")], limit=1)
        self.assertTrue(access)
        self.customer.write({"comment": "VIP customer, handle with care."})
        snippet = access.build_snippet(self.customer, body_text="")
        self.assertIn("VIP customer", snippet)

    def test_ensure_partner_notes_access_stays_off_by_default(self):
        """M1: fresh installs must not expose customer notes to the AI unless the admin
        explicitly opts in via the new 'Expose Customer Notes & Tags to AI' setting.
        Isolated from this shared dev DB's own real config (created in an earlier
        session, not test data) - simulate a genuinely fresh install by removing it for
        the test's duration only."""
        # TransactionCase rolls back this whole test automatically - no manual restore
        # needed after unlink().
        self.access_model.with_context(active_test=False).search(
            [("model_name", "=", "res.partner")]
        ).unlink()

        icp = self.env["ir.config_parameter"].sudo()
        icp.set_param("kashyap_ai_callcenter.partner_notes_access_enabled", "False")
        self.access_model._ensure_partner_notes_access()
        access = self.access_model.with_context(active_test=False).search(
            [("model_name", "=", "res.partner")], limit=1
        )
        self.assertFalse(access)

    def test_settings_toggle_live_activates_and_deactivates_existing_config(self):
        """M1: an admin can turn the exposure on/off at any time via Settings, not just
        gate creation at first install - res_config_settings.py's set_values() flips the
        existing 'Customer Profile Notes' config's active field to match."""
        self._enable_partner_notes_access_setting()
        self.access_model._ensure_partner_notes_access()
        access = self.access_model.with_context(active_test=False).search(
            [("model_name", "=", "res.partner")], limit=1
        )
        self.assertTrue(access)
        self.assertTrue(access.active)

        settings = self.env["res.config.settings"].create({
            "ai_cc_partner_notes_access_enabled": False,
        })
        settings.execute()
        self.assertFalse(access.active)

        settings = self.env["res.config.settings"].create({
            "ai_cc_partner_notes_access_enabled": True,
        })
        settings.execute()
        self.assertTrue(access.active)

    def test_no_partner_never_leaks_unscoped_records(self):
        # Real bug found live: an anonymous Live Chat guest (no res.partner at all) asking
        # a general question triggered every partner-scoped data-access config with no
        # partner filter applied, and the "no token match -> fall back to recent records"
        # path then returned the N most recent records system-wide - other customers' data,
        # to a completely unauthenticated visitor.
        self._enable_partner_notes_access_setting()
        self.access_model._ensure_partner_notes_access()
        access = self.access_model.search([("model_name", "=", "res.partner")], limit=1)
        other_customer = self.env["res.partner"].create({
            "name": "Someone Else", "comment": "Confidential internal note about this customer.",
        })
        snippet = access.build_snippet(False, body_text="what can you tell me about my account")
        self.assertEqual(snippet, "")
        self.assertNotIn("Confidential", snippet)
        self.assertNotIn(other_customer.name, snippet)

    def test_no_partner_falls_back_to_empty_not_recent_records(self):
        if "account.move" not in self.env:
            self.skipTest("account module required")
        self.access_model._ensure_invoice_access()
        access = self.access_model.search([("model_name", "=", "account.move")], limit=1)
        invoice = self.env["account.move"].sudo().create({
            "move_type": "out_invoice",
            "partner_id": self.customer.id,
            "invoice_line_ids": [(0, 0, {"name": "Test line", "quantity": 1, "price_unit": 10.0})],
        })
        invoice.action_post()
        # Same natural-language phrasing as the token-match fallback test above, but with
        # no partner at all - must return nothing, not someone else's invoice.
        snippet = access.build_snippet(False, body_text="what's my invoice status")
        self.assertEqual(snippet, "")
        self.assertNotIn(invoice.name, snippet)

    def test_more_than_six_search_fields_does_not_crash(self):
        """Real crash bug, 2026-08-10 live behavioral check: _build_search_domain's "|"
        operator count was sized from the FULL search_message_fields list, but only the
        first 6 are ever actually appended as search terms - an admin configuring more
        than 6 fields (a realistic config, not a hypothetical) produced a malformed Odoo
        domain and crashed on any matching message."""
        if "sale.order" not in self.env:
            self.skipTest("sale module required")
        model = self.env["ir.model"].sudo().search([("model", "=", "sale.order")], limit=1)
        access = self.access_model.create({
            "name": "Many Fields Test",
            "model_id": model.id,
            "access_mode": "read",
            "partner_field": "partner_id",
            "field_names": "name,state",
            "search_message_fields": "name,state,client_order_ref,origin,note,create_date,write_date",
        })
        # Must not raise - this is exactly what the malformed domain broke before.
        snippet = access.build_snippet(self.customer, body_text="checking on my recent order")
        self.assertIsInstance(snippet, str)
