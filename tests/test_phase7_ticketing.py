# -*- coding: utf-8 -*-
from datetime import timedelta
from unittest.mock import patch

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
        self.addCleanup(icp.set_param, "kashyap_ai_callcenter.ticket_auto_close_days", "0")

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
            "kashyap_ai_callcenter.ticket_auto_close_days", "7"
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
            "kashyap_ai_callcenter.ticket_auto_close_days", "7"
        )
        ticket = self.env["ai.callcenter.support.ticket"].sudo().create({
            "name": "Fresh ticket", "team_id": self.team.id, "stage_id": self.stage_open.id,
        })
        self.env["ai.callcenter.support.ticket"]._cron_auto_close_stale_tickets()
        ticket.invalidate_recordset()
        self.assertEqual(ticket.stage_id, self.stage_open)

    def test_already_closed_ticket_untouched(self):
        self.env["ir.config_parameter"].sudo().set_param(
            "kashyap_ai_callcenter.ticket_auto_close_days", "7"
        )
        ticket = self.env["ai.callcenter.support.ticket"].sudo().create({
            "name": "Already closed", "team_id": self.team.id, "stage_id": self.stage_closed.id,
        })
        self._backdate(ticket, 30)
        self.env["ai.callcenter.support.ticket"]._cron_auto_close_stale_tickets()
        ticket.invalidate_recordset()
        self.assertEqual(ticket.stage_id, self.stage_closed)

    def test_db_error_mid_batch_recovers_and_processes_remaining_tickets(self):
        """Real bug, 2026-08-10 audit (M6): this cron had none of the
        savepoint/per-record commit protection its 5 sibling crons already had - a
        DB-level error partway through one ticket's closure used to leave the whole
        transaction aborted, silently failing every later ticket in the same batch."""
        self.env["ir.config_parameter"].sudo().set_param(
            "kashyap_ai_callcenter.ticket_auto_close_days", "7"
        )
        ticket1 = self.env["ai.callcenter.support.ticket"].sudo().create({
            "name": "Ticket one", "team_id": self.team.id, "stage_id": self.stage_open.id,
        })
        ticket2 = self.env["ai.callcenter.support.ticket"].sudo().create({
            "name": "Ticket two", "team_id": self.team.id, "stage_id": self.stage_open.id,
        })
        self._backdate(ticket1, 10)
        self._backdate(ticket2, 10)

        StageModel = type(self.env["ai.callcenter.support.stage"])
        real_search = StageModel.search
        call_count = {"n": 0}

        def fake_search(model_self, *args, **kwargs):
            call_count["n"] += 1
            if call_count["n"] == 1:
                with self.assertRaises(Exception):
                    self.env.cr.execute(
                        "SELECT this_column_does_not_exist FROM ai_callcenter_support_ticket"
                    )
                raise Exception("simulated mid-batch DB failure")
            return real_search(model_self, *args, **kwargs)

        with patch.object(StageModel, "search", fake_search):
            self.env["ai.callcenter.support.ticket"]._cron_auto_close_stale_tickets()

        self.env.cr.flush()  # would raise InFailedSqlTransaction without the savepoint fix
        ticket1.invalidate_recordset()
        ticket2.invalidate_recordset()
        # _order (priority desc, create_date desc, id desc) means processing order
        # between the two isn't guaranteed - exactly one hits the injected failure and
        # stays open, the other gets closed normally, regardless of which is which.
        self.assertEqual(
            sum([ticket1.stage_id == self.stage_closed, ticket2.stage_id == self.stage_closed]), 1
        )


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
    """2026-08-05 audit (H2) + 2026-08-10 audit (M5, follow-up correction). H2: "name"
    must never crash ticket/lead creation even if an admin's create_field_names
    whitelist excludes it (required=True on both models) - it gets a genuinely
    server-only, non-LLM-authored fallback via extra_vals regardless of the whitelist.
    M5 corrected an over-broad version of the H2 fix: description/priority/category are
    AI-authored content, not server-computed defaults, and must actually be governed by
    the whitelist like any other LLM-influenced field - the original H2 fix routed all
    four through extra_vals, which bypasses create_field_names entirely and made the
    whitelist silently ineffective for priority/category/description specifically."""

    def _narrow_whitelist(self, action_key, fields_csv):
        access = self.env["ai.callcenter.data.access"].sudo().search(
            [("create_action_key", "=", action_key)], limit=1
        )
        self.assertTrue(access, f"no shipped data-access config for {action_key}")
        access.create_field_names = fields_csv
        return access

    def test_ticket_name_never_crashes_even_when_excluded_from_whitelist(self):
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
        # "name" is required=True and not in the whitelist - falls back to a
        # genuinely server-only default, never the LLM-derived "Billing" value.
        self.assertEqual(ticket.name, "Customer Query via AI Agent")
        self.assertIn("Customer billing question", str(ticket.description))

    def test_ticket_priority_and_category_are_blocked_by_a_narrow_whitelist(self):
        """Real bug, 2026-08-10 audit (M5): priority/category previously always won via
        extra_vals regardless of create_field_names - excluding them had no effect.
        Now correctly filtered like any other AI-authored field."""
        self._narrow_whitelist("create_ticket", "description")
        partner = self.env["res.partner"].create({"name": "Priority Whitelist Ticket Customer"})
        conversation = self.env["ai.callcenter.conversation"].sudo().create({
            "partner_id": partner.id, "channel_type": "livechat",
        })
        engine = self.env["ai.callcenter.engine"].sudo()
        ticket = engine._create_via_data_access(
            "create_ticket", conversation, partner, {},
            {"create_vals": {}, "ticket_category": "Billing", "ticket_priority": "2",
             "ticket_summary": "Customer billing question"},
        )
        # Neither in the whitelist - fall back to the model's own defaults, not the
        # LLM's values.
        self.assertEqual(ticket.priority, "1")
        self.assertFalse(ticket.category)

    def test_ticket_priority_and_category_apply_when_whitelisted(self):
        self._narrow_whitelist("create_ticket", "description,priority,category")
        partner = self.env["res.partner"].create({"name": "Full Whitelist Ticket Customer"})
        conversation = self.env["ai.callcenter.conversation"].sudo().create({
            "partner_id": partner.id, "channel_type": "livechat",
        })
        engine = self.env["ai.callcenter.engine"].sudo()
        ticket = engine._create_via_data_access(
            "create_ticket", conversation, partner, {},
            {"create_vals": {}, "ticket_category": "Billing", "ticket_priority": "2",
             "ticket_summary": "Customer billing question"},
        )
        self.assertEqual(ticket.priority, "2")
        self.assertEqual(ticket.category, "Billing")

    def test_lead_name_never_crashes_even_when_excluded_from_whitelist(self):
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
        # "name" is not in the whitelist - falls back to a genuinely server-only
        # default, never the LLM-derived "Interested in the enterprise plan" value.
        self.assertEqual(lead.name, "Sales interest via AI Agent")

    def test_engine_computed_name_wins_over_default_when_name_is_whitelisted(self):
        """When "name" IS whitelisted, the AI-authored value (routed through create_vals
        like any other LLM-influenced field) still applies, matching the intent that a
        whitelisted field really is under the AI's control."""
        self._narrow_whitelist("create_ticket", "name,description")
        partner = self.env["res.partner"].create({"name": "Name Whitelisted Ticket Customer"})
        conversation = self.env["ai.callcenter.conversation"].sudo().create({
            "partner_id": partner.id, "channel_type": "livechat",
        })
        engine = self.env["ai.callcenter.engine"].sudo()
        ticket = engine._create_via_data_access(
            "create_ticket", conversation, partner, {},
            {"create_vals": {}, "ticket_category": "Billing", "ticket_summary": "..."},
        )
        self.assertEqual(ticket.name, "Billing")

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
