# -*- coding: utf-8 -*-
from datetime import timedelta

from odoo import fields
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestConfigurableTicketCategories(TransactionCase):
    """7.1 Ticket categories (configurable) — additive admin-managed category_id,
    the AI's own free-text category field is left untouched (ticket creation must
    never fail just because the AI's wording doesn't match a curated category)."""

    def test_category_id_independent_of_ai_text_category(self):
        billing = self.env["ai.callcenter.support.category"].create({"name": "Billing"})
        ticket = self.env["ai.callcenter.support.ticket"].sudo().create({
            "name": "Test ticket",
            "category": "billing issue from AI free text",
            "category_id": billing.id,
        })
        self.assertEqual(ticket.category_id, billing)
        self.assertEqual(ticket.category, "billing issue from AI free text")

    def test_ai_ticket_creation_unaffected_by_missing_category_id(self):
        # The AI never sets category_id - only category (free text). Ticket creation
        # via the generic data-access/action path must not require category_id.
        partner = self.env["res.partner"].create({"name": "AI Ticket Customer"})
        conversation = self.env["ai.callcenter.conversation"].sudo().create({
            "partner_id": partner.id, "channel_type": "livechat",
        })
        engine = self.env["ai.callcenter.engine"].sudo()
        ticket = engine._create_ticket(
            conversation, partner, {},
            {"ticket_category": "Some AI-generated category text", "ticket_priority": "1"},
        )
        self.assertTrue(ticket)
        self.assertFalse(ticket.category_id)
        self.assertEqual(ticket.category, "Some AI-generated category text")

    def test_duplicate_category_name_rejected(self):
        from odoo.tools import mute_logger

        Category = self.env["ai.callcenter.support.category"].sudo()
        Category.create({"name": "Technical"})
        with self.assertRaises(Exception), mute_logger("odoo.sql_db"):
            Category.create({"name": "Technical"})


@tagged("post_install", "-at_install")
class TestAutoCloseStaleTickets(TransactionCase):
    """7.4 Auto-close resolved tickets after N days of inactivity."""

    def setUp(self):
        super().setUp()
        self.team = self.env["ai.callcenter.support.team"].create({"name": "Auto-close Team"})
        self.stage_open = self.env["ai.callcenter.support.stage"].create({
            "name": "Open", "is_close": False, "team_id": self.team.id,
        })
        self.stage_closed = self.env["ai.callcenter.support.stage"].create({
            "name": "Closed", "is_close": True, "team_id": self.team.id,
        })
        icp = self.env["ir.config_parameter"].sudo()
        self.addCleanup(icp.set_param, "pways_ai_callcenter.ticket_auto_close_days", "0")

    def _backdate(self, ticket, days):
        self.env.cr.execute(
            "UPDATE ai_callcenter_support_ticket SET write_date = %s WHERE id = %s",
            (fields.Datetime.now() - timedelta(days=days), ticket.id),
        )

    def test_disabled_by_default(self):
        ticket = self.env["ai.callcenter.support.ticket"].sudo().create({
            "name": "Stale ticket", "team_id": self.team.id, "stage_id": self.stage_open.id,
        })
        self._backdate(ticket, 30)
        self.env["ai.callcenter.support.ticket"]._cron_auto_close_stale_tickets()
        ticket.invalidate_recordset()
        self.assertEqual(ticket.stage_id, self.stage_open)

    def test_stale_ticket_moved_to_closing_stage(self):
        self.env["ir.config_parameter"].sudo().set_param(
            "pways_ai_callcenter.ticket_auto_close_days", "7"
        )
        ticket = self.env["ai.callcenter.support.ticket"].sudo().create({
            "name": "Stale ticket", "team_id": self.team.id, "stage_id": self.stage_open.id,
        })
        self._backdate(ticket, 10)
        self.env["ai.callcenter.support.ticket"]._cron_auto_close_stale_tickets()
        ticket.invalidate_recordset()
        self.assertEqual(ticket.stage_id, self.stage_closed)

    def test_recent_ticket_not_closed(self):
        self.env["ir.config_parameter"].sudo().set_param(
            "pways_ai_callcenter.ticket_auto_close_days", "7"
        )
        ticket = self.env["ai.callcenter.support.ticket"].sudo().create({
            "name": "Fresh ticket", "team_id": self.team.id, "stage_id": self.stage_open.id,
        })
        self.env["ai.callcenter.support.ticket"]._cron_auto_close_stale_tickets()
        ticket.invalidate_recordset()
        self.assertEqual(ticket.stage_id, self.stage_open)

    def test_already_closed_ticket_untouched(self):
        self.env["ir.config_parameter"].sudo().set_param(
            "pways_ai_callcenter.ticket_auto_close_days", "7"
        )
        ticket = self.env["ai.callcenter.support.ticket"].sudo().create({
            "name": "Already closed", "team_id": self.team.id, "stage_id": self.stage_closed.id,
        })
        self._backdate(ticket, 30)
        self.env["ai.callcenter.support.ticket"]._cron_auto_close_stale_tickets()
        ticket.invalidate_recordset()
        self.assertEqual(ticket.stage_id, self.stage_closed)


@tagged("post_install", "-at_install")
class TestIntentCrmStageMapping(TransactionCase):
    """7.6 Opportunity stages from intent — reuses the Phase 3.7 team-routing pattern."""

    def test_matching_intent_routes_to_stage(self):
        Stage = self.env["crm.stage"]
        demo_stage = Stage.create({"name": "Demo Requested", "ai_cc_intent_keys": "demo_request, trial"})
        result = Stage.resolve_stage_for_intent("demo_request")
        self.assertEqual(result, demo_stage)

    def test_non_matching_intent_returns_empty(self):
        Stage = self.env["crm.stage"]
        Stage.create({"name": "Demo Requested", "ai_cc_intent_keys": "demo_request"})
        result = Stage.resolve_stage_for_intent("general_question")
        self.assertFalse(result)

    def test_no_intent_returns_empty(self):
        self.assertFalse(self.env["crm.stage"].resolve_stage_for_intent(None))

    def test_create_lead_action_routes_by_intent(self):
        Stage = self.env["crm.stage"]
        pricing_stage = Stage.create({"name": "Pricing Discussion", "ai_cc_intent_keys": "pricing_inquiry"})
        access = self.env["ai.callcenter.data.access"].sudo().search(
            [("create_action_key", "=", "create_lead")], limit=1
        )
        self.assertTrue(access)
        partner = self.env["res.partner"].create({"name": "Stage Routing Customer"})
        conversation = self.env["ai.callcenter.conversation"].sudo().create({
            "partner_id": partner.id, "channel_type": "livechat",
        })
        engine = self.env["ai.callcenter.engine"].sudo()
        lead = engine._create_via_data_access(
            "create_lead", conversation, partner, {},
            {"intent": "pricing_inquiry", "create_vals": {"name": "Interested in pricing"}},
        )
        self.assertEqual(lead.stage_id, pricing_stage)


@tagged("post_install", "-at_install")
class TestTicketLeadDefaultsSurviveNarrowWhitelist(TransactionCase):
    """Regression test, 2026-08-05 audit (H2): ticket/lead creation defaults
    (name/description/priority/category) must survive even if an admin edits
    create_field_names down to a narrow whitelist - they're server-computed fallbacks,
    not LLM-supplied data, and must not go through extra_vals's sibling create_vals
    whitelist. Before the fix these were applied via create_vals.setdefault(...), so a
    whitelist missing "name" would crash ticket/lead creation outright."""

    def _narrow_whitelist(self, action_key, fields_csv):
        access = self.env["ai.callcenter.data.access"].sudo().search(
            [("create_action_key", "=", action_key)], limit=1
        )
        self.assertTrue(access, f"no shipped data-access config for {action_key}")
        access.create_field_names = fields_csv
        return access

    def test_ticket_gets_engine_defaults_even_with_name_dropped_from_whitelist(self):
        self._narrow_whitelist("create_ticket", "description")
        partner = self.env["res.partner"].create({"name": "Narrow Whitelist Ticket Customer"})
        conversation = self.env["ai.callcenter.conversation"].sudo().create({
            "partner_id": partner.id, "channel_type": "livechat",
        })
        engine = self.env["ai.callcenter.engine"].sudo()
        ticket = engine._create_via_data_access(
            "create_ticket", conversation, partner, {},
            {"create_vals": {}, "ticket_category": "Billing", "ticket_priority": "2",
             "ticket_summary": "Customer billing question"},
        )
        self.assertTrue(ticket)
        self.assertEqual(ticket.name, "Billing")
        self.assertEqual(ticket.priority, "2")
        self.assertEqual(ticket.category, "Billing")

    def test_lead_gets_engine_defaults_even_with_name_dropped_from_whitelist(self):
        self._narrow_whitelist("create_lead", "description")
        partner = self.env["res.partner"].create({"name": "Narrow Whitelist Lead Customer"})
        conversation = self.env["ai.callcenter.conversation"].sudo().create({
            "partner_id": partner.id, "channel_type": "livechat",
        })
        engine = self.env["ai.callcenter.engine"].sudo()
        lead = engine._create_via_data_access(
            "create_lead", conversation, partner, {},
            {"create_vals": {}, "reply": "Interested in the enterprise plan"},
        )
        self.assertTrue(lead)
        self.assertEqual(lead.name, "Interested in the enterprise plan")

    def test_llm_supplied_whitelisted_name_still_wins_over_the_default(self):
        """Precedence unchanged by the fix: if the LLM supplies a whitelisted "name",
        it still wins over the engine's fallback default."""
        self._narrow_whitelist("create_ticket", "name,description")
        partner = self.env["res.partner"].create({"name": "LLM Name Wins Customer"})
        conversation = self.env["ai.callcenter.conversation"].sudo().create({
            "partner_id": partner.id, "channel_type": "livechat",
        })
        engine = self.env["ai.callcenter.engine"].sudo()
        ticket = engine._create_via_data_access(
            "create_ticket", conversation, partner, {},
            {"create_vals": {"name": "LLM-chosen ticket title"}, "ticket_category": "Billing"},
        )
        self.assertEqual(ticket.name, "LLM-chosen ticket title")


@tagged("post_install", "-at_install")
class TestPartner360View(TransactionCase):
    """7.10 Partner 360 view — smart button showing all AI conversations for the customer."""

    def test_conversation_count(self):
        partner = self.env["res.partner"].create({"name": "360 View Customer"})
        self.env["ai.callcenter.conversation"].sudo().create({
            "partner_id": partner.id, "channel_type": "livechat",
        })
        self.env["ai.callcenter.conversation"].sudo().create({
            "partner_id": partner.id, "channel_type": "whatsapp",
        })
        other_partner = self.env["res.partner"].create({"name": "Other Customer"})
        self.env["ai.callcenter.conversation"].sudo().create({
            "partner_id": other_partner.id, "channel_type": "livechat",
        })
        self.assertEqual(partner.ai_cc_conversation_count, 2)

    def test_zero_conversations(self):
        partner = self.env["res.partner"].create({"name": "No Conversations Customer"})
        self.assertEqual(partner.ai_cc_conversation_count, 0)

    def test_action_domain_scoped_to_partner(self):
        partner = self.env["res.partner"].create({"name": "Action Test Customer"})
        self.env["ai.callcenter.conversation"].sudo().create({
            "partner_id": partner.id, "channel_type": "livechat",
        })
        action = partner.action_view_ai_cc_conversations()
        self.assertEqual(action["domain"], [("partner_id", "=", partner.id)])
