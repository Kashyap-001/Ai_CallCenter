# -*- coding: utf-8 -*-
from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestEscalationServerAction(TransactionCase):
    """8.5 Server actions on escalate — optional admin-configured ir.actions.server."""

    def setUp(self):
        super().setUp()
        self.model = self.env["ir.model"].sudo().search(
            [("model", "=", "ai.callcenter.conversation")], limit=1
        )

    def _make_action(self):
        return self.env["ir.actions.server"].sudo().create({
            "name": "Test escalation action",
            "model_id": self.model.id,
            "state": "code",
            "code": (
                "record.write({'internal_notes': "
                "(record.internal_notes or '') + 'server action ran\\n'})"
            ),
        })

    def _conversation(self):
        partner = self.env["res.partner"].create({"name": "Server Action Customer"})
        return self.env["ai.callcenter.conversation"].sudo().create({
            "partner_id": partner.id, "channel_type": "whatsapp",
        })

    def test_configured_action_runs_on_escalate(self):
        action = self._make_action()
        icp = self.env["ir.config_parameter"].sudo()
        icp.set_param("kashyap_ai_callcenter.escalation_server_action_id", str(action.id))
        self.addCleanup(icp.set_param, "kashyap_ai_callcenter.escalation_server_action_id", "")

        conversation = self._conversation()
        conversation.action_escalate()
        self.assertIn("server action ran", conversation.internal_notes or "")

    def test_no_action_configured_does_nothing(self):
        conversation = self._conversation()
        conversation.action_escalate()  # must not raise
        self.assertFalse(conversation.internal_notes)

    def test_action_does_not_rerun_on_repeat_escalate(self):
        action = self._make_action()
        icp = self.env["ir.config_parameter"].sudo()
        icp.set_param("kashyap_ai_callcenter.escalation_server_action_id", str(action.id))
        self.addCleanup(icp.set_param, "kashyap_ai_callcenter.escalation_server_action_id", "")

        conversation = self._conversation()
        conversation.action_escalate()
        conversation.action_escalate()
        self.assertEqual((conversation.internal_notes or "").count("server action ran"), 1)


@tagged("post_install", "-at_install")
class TestPartnerRateLimit(TransactionCase):
    """8.8 Rate limiting — per-partner flood protection."""

    def setUp(self):
        super().setUp()
        self.engine = self.env["ai.callcenter.engine"]
        self.partner = self.env["res.partner"].create({"name": "Rate Limit Customer"})

    def test_unlimited_by_default(self):
        config = {"rate_limit_per_minute": 0}
        for _ in range(10):
            self.assertFalse(self.engine._partner_rate_limited(self.partner, config))

    def test_exceeds_limit_after_threshold(self):
        config = {"rate_limit_per_minute": 3}
        self.assertFalse(self.engine._partner_rate_limited(self.partner, config))
        self.assertFalse(self.engine._partner_rate_limited(self.partner, config))
        self.assertFalse(self.engine._partner_rate_limited(self.partner, config))
        self.assertTrue(self.engine._partner_rate_limited(self.partner, config))

    def test_different_partners_have_independent_counters(self):
        other_partner = self.env["res.partner"].create({"name": "Other Rate Limit Customer"})
        config = {"rate_limit_per_minute": 1}
        self.assertFalse(self.engine._partner_rate_limited(self.partner, config))
        self.assertFalse(self.engine._partner_rate_limited(other_partner, config))

    def test_no_partner_never_rate_limited(self):
        config = {"rate_limit_per_minute": 1}
        empty_partner = self.env["res.partner"].browse()
        for _ in range(5):
            self.assertFalse(self.engine._partner_rate_limited(empty_partner, config))

    def test_process_incoming_message_dropped_when_rate_limited(self):
        from unittest.mock import patch

        icp = self.env["ir.config_parameter"].sudo()
        icp.set_param("kashyap_ai_callcenter.enabled", "True")
        icp.set_param("kashyap_ai_callcenter.instant_ack_enabled", "False")
        icp.set_param("kashyap_ai_callcenter.knowledge_enabled", "False")
        icp.set_param("kashyap_ai_callcenter.quick_answer_enabled", "False")
        icp.set_param("kashyap_ai_callcenter.whatsapp_enabled", "True")
        icp.set_param("kashyap_ai_callcenter.whatsapp_phone_number_id", "test-phone-id")
        icp.set_param("kashyap_ai_callcenter.whatsapp_access_token", "test-token")
        icp.set_param("kashyap_ai_callcenter.rate_limit_per_minute", "1")
        self.addCleanup(icp.set_param, "kashyap_ai_callcenter.enabled", "False")
        self.addCleanup(icp.set_param, "kashyap_ai_callcenter.rate_limit_per_minute", "0")

        partner = self.env["res.partner"].create({
            "name": "Flood Test Customer", "phone": "+14155550900",
        })
        engine = self.env["ai.callcenter.engine"].sudo()
        with patch.object(
            type(engine), "_call_llm",
            return_value=({"reply": "ok", "full_answer": "ok", "confidence": 0.9,
                           "action": "none", "intent": "general_question"}, None),
        ) as mock_call, patch.object(
            type(self.env["ai.callcenter.whatsapp.api"]), "_request", return_value={}
        ):
            engine.process_incoming_message(partner, False, "whatsapp", "message 1")
            self.assertEqual(mock_call.call_count, 1)
            engine.process_incoming_message(partner, False, "whatsapp", "message 2")
            self.assertEqual(mock_call.call_count, 1)


@tagged("post_install", "-at_install")
class TestScheduledFollowups(TransactionCase):
    """8.2 Scheduled follow-ups — extends the quote-reminder pattern to tickets/leads."""

    def _backdate_create_date(self, model, record_id, days):
        self.env.cr.execute(
            f"UPDATE {model} SET create_date = %s WHERE id = %s",
            (fields.Datetime.now() - timedelta(days=days), record_id),
        )

    def _conversation(self, channel_type="whatsapp"):
        partner = self.env["res.partner"].create({
            "name": "Followup Test Customer", "phone": "+14155551000",
        })
        return self.env["ai.callcenter.conversation"].sudo().create({
            "partner_id": partner.id, "channel_type": channel_type,
            # 2026-08-10 audit (H3): _send_followup_reminder now correctly checks the
            # 24h WhatsApp window - without a recent last_customer_message_at these
            # conversations looked stale/outside-window (needing a re-engagement
            # template, which most tests in this class don't configure). Real
            # stale-lead/ticket/quote conversations have SOME last_customer_message_at
            # from whenever the customer last spoke; only their record's create_date is
            # old, which is what these tests are actually about.
            "last_customer_message_at": fields.Datetime.now(),
        })

    def test_stale_ticket_gets_followup(self):
        conversation = self._conversation()
        stage = self.env["ai.callcenter.support.stage"].create({"name": "Open", "is_close": False})
        ticket = self.env["ai.callcenter.support.ticket"].sudo().create({
            "name": "Stale ticket", "stage_id": stage.id,
            "ai_generated": True, "ai_conversation_id": conversation.id,
        })
        self._backdate_create_date("ai_callcenter_support_ticket", ticket.id, 5)
        icp = self.env["ir.config_parameter"].sudo()
        icp.set_param("kashyap_ai_callcenter.whatsapp_phone_number_id", "test-phone-id")
        icp.set_param("kashyap_ai_callcenter.whatsapp_access_token", "test-token")
        with patch.object(
            type(self.env["ai.callcenter.whatsapp.api"]), "_request", return_value={}
        ):
            self.env["ai.callcenter.support.ticket"]._cron_ai_followup_stale_tickets()
        ticket.invalidate_recordset()
        self.assertTrue(ticket.ai_followup_sent)
        followup_msg = self.env["ai.callcenter.message"].search([
            ("conversation_id", "=", conversation.id), ("action_taken", "=", "followup_reminder"),
        ])
        self.assertTrue(followup_msg)

    def test_fresh_ticket_no_followup(self):
        conversation = self._conversation()
        stage = self.env["ai.callcenter.support.stage"].create({"name": "Open", "is_close": False})
        ticket = self.env["ai.callcenter.support.ticket"].sudo().create({
            "name": "Fresh ticket", "stage_id": stage.id,
            "ai_generated": True, "ai_conversation_id": conversation.id,
        })
        self.env["ai.callcenter.support.ticket"]._cron_ai_followup_stale_tickets()
        ticket.invalidate_recordset()
        self.assertFalse(ticket.ai_followup_sent)

    def test_manually_created_ticket_never_followed_up(self):
        stage = self.env["ai.callcenter.support.stage"].create({"name": "Open", "is_close": False})
        ticket = self.env["ai.callcenter.support.ticket"].sudo().create({
            "name": "Manual ticket", "stage_id": stage.id, "ai_generated": False,
        })
        self._backdate_create_date("ai_callcenter_support_ticket", ticket.id, 30)
        self.env["ai.callcenter.support.ticket"]._cron_ai_followup_stale_tickets()
        ticket.invalidate_recordset()
        self.assertFalse(ticket.ai_followup_sent)

    def test_stale_lead_gets_followup(self):
        conversation = self._conversation()
        lead = self.env["crm.lead"].sudo().create({
            "name": "Stale lead", "ai_generated": True, "ai_conversation_id": conversation.id,
        })
        self._backdate_create_date("crm_lead", lead.id, 5)
        icp = self.env["ir.config_parameter"].sudo()
        icp.set_param("kashyap_ai_callcenter.whatsapp_phone_number_id", "test-phone-id")
        icp.set_param("kashyap_ai_callcenter.whatsapp_access_token", "test-token")
        with patch.object(
            type(self.env["ai.callcenter.whatsapp.api"]), "_request", return_value={}
        ):
            self.env["crm.lead"]._cron_ai_followup_stale_leads()
        lead.invalidate_recordset()
        self.assertTrue(lead.ai_followup_sent)

    def test_stale_lead_in_a_different_company_not_followed_up(self):
        """Real bug, 2026-08-10 audit (M7, bounded part): this cron had no company_id
        filter at all - a single run would pick up and message every company's stale
        leads, not just the cron's own running company."""
        other_company = self.env["res.company"].sudo().create({"name": "Other AI CC Company"})
        conversation = self._conversation()
        lead = self.env["crm.lead"].sudo().create({
            "name": "Other-company lead", "ai_generated": True,
            "ai_conversation_id": conversation.id, "company_id": other_company.id,
        })
        self._backdate_create_date("crm_lead", lead.id, 5)
        self.env["crm.lead"]._cron_ai_followup_stale_leads()
        lead.invalidate_recordset()
        self.assertFalse(lead.ai_followup_sent)

    def test_won_lead_not_followed_up(self):
        conversation = self._conversation()
        won_stage = self.env["crm.stage"].search([("is_won", "=", True)], limit=1)
        if not won_stage:
            won_stage = self.env["crm.stage"].create({"name": "Won", "is_won": True})
        lead = self.env["crm.lead"].sudo().create({
            "name": "Won lead", "ai_generated": True, "ai_conversation_id": conversation.id,
            "stage_id": won_stage.id,
        })
        self._backdate_create_date("crm_lead", lead.id, 5)
        self.env["crm.lead"]._cron_ai_followup_stale_leads()
        lead.invalidate_recordset()
        self.assertFalse(lead.ai_followup_sent)

    def test_db_error_mid_batch_recovers_and_processes_remaining_leads(self):
        """Real bug, 2026-08-10: a DB-level error partway through one lead's follow-up
        used to leave the cursor's whole transaction aborted with no rollback, so every
        later record in the same batch silently failed too (and in production, where
        the per-record commit() actually runs, the entire cron job crashed)."""
        lead1 = self.env["crm.lead"].sudo().create({
            "name": "Lead one", "ai_generated": True, "ai_conversation_id": self._conversation().id,
        })
        lead2 = self.env["crm.lead"].sudo().create({
            "name": "Lead two", "ai_generated": True, "ai_conversation_id": self._conversation().id,
        })
        self._backdate_create_date("crm_lead", lead1.id, 5)
        self._backdate_create_date("crm_lead", lead2.id, 5)

        call_count = {"n": 0}

        def fake_send_followup_reminder(engine_self, conversation, reminder_text, action_taken="followup_reminder"):
            call_count["n"] += 1
            if call_count["n"] == 1:
                # Simulate the real failure shape: some real DB-level error happens
                # while handling this record, aborting the whole cursor's transaction.
                with self.assertRaises(Exception):
                    self.env.cr.execute("SELECT this_column_does_not_exist FROM crm_lead")
                raise Exception("simulated mid-batch DB failure")
            return True

        with patch.object(
            type(self.env["ai.callcenter.engine"]), "_send_followup_reminder", fake_send_followup_reminder
        ):
            self.env["crm.lead"]._cron_ai_followup_stale_leads()

        self.env.cr.flush()  # would raise InFailedSqlTransaction without the rollback fix
        lead1.invalidate_recordset()
        lead2.invalidate_recordset()
        self.assertEqual(sum([lead1.ai_followup_sent, lead2.ai_followup_sent]), 1)

    def test_stale_quote_gets_followup(self):
        """sale_order.py's cron had zero test coverage anywhere (2026-08-10 audit) -
        also now consolidated onto the shared _send_followup_reminder helper instead of
        duplicating its own livechat/whatsapp branching."""
        conversation = self._conversation()
        order = self.env["sale.order"].create({
            "partner_id": conversation.partner_id.id,
            "ai_generated": True, "ai_conversation_id": conversation.id, "state": "sent",
        })
        self._backdate_create_date("sale_order", order.id, 5)
        icp = self.env["ir.config_parameter"].sudo()
        icp.set_param("kashyap_ai_callcenter.whatsapp_phone_number_id", "test-phone-id")
        icp.set_param("kashyap_ai_callcenter.whatsapp_access_token", "test-token")
        with patch.object(
            type(self.env["ai.callcenter.whatsapp.api"]), "_request", return_value={}
        ):
            self.env["sale.order"]._kashyap_ai_followup_unconfirmed_quotes()
        order.invalidate_recordset()
        self.assertTrue(order.ai_followup_sent)
        followup_msg = self.env["ai.callcenter.message"].search([
            ("conversation_id", "=", conversation.id), ("action_taken", "=", "followup_reminder"),
        ])
        self.assertTrue(followup_msg)

    def test_fresh_quote_no_followup(self):
        conversation = self._conversation()
        order = self.env["sale.order"].create({
            "partner_id": conversation.partner_id.id,
            "ai_generated": True, "ai_conversation_id": conversation.id, "state": "sent",
        })
        self.env["sale.order"]._kashyap_ai_followup_unconfirmed_quotes()
        order.invalidate_recordset()
        self.assertFalse(order.ai_followup_sent)


@tagged("post_install", "-at_install")
class TestAbandonedChatRecovery(TransactionCase):
    """8.3 Abandoned chat recovery — one nudge if the AI replied and the customer vanished."""

    def _conversation_with_ai_reply(self, minutes_ago):
        partner = self.env["res.partner"].create({
            "name": "Abandoned Chat Customer", "phone": "+14155551100",
        })
        conversation = self.env["ai.callcenter.conversation"].sudo().create({
            "partner_id": partner.id, "channel_type": "whatsapp",
            "last_customer_message_at": fields.Datetime.now() - timedelta(minutes=minutes_ago),
        })
        self.env["ai.callcenter.message"].sudo().create({
            "conversation_id": conversation.id, "author_type": "customer", "body": "hello",
        })
        self.env["ai.callcenter.message"].sudo().create({
            "conversation_id": conversation.id, "author_type": "ai", "body": "how can I help?",
        })
        return conversation

    def setUp(self):
        super().setUp()
        icp = self.env["ir.config_parameter"].sudo()
        icp.set_param("kashyap_ai_callcenter.whatsapp_phone_number_id", "test-phone-id")
        icp.set_param("kashyap_ai_callcenter.whatsapp_access_token", "test-token")

    def test_abandoned_conversation_gets_recovery_message(self):
        conversation = self._conversation_with_ai_reply(minutes_ago=20)
        with patch.object(
            type(self.env["ai.callcenter.whatsapp.api"]), "_request", return_value={}
        ):
            self.env["ai.callcenter.conversation"]._cron_recover_abandoned_conversations()
        conversation.invalidate_recordset()
        self.assertTrue(conversation.abandonment_recovery_sent)

    def test_recent_conversation_not_recovered(self):
        conversation = self._conversation_with_ai_reply(minutes_ago=2)
        self.env["ai.callcenter.conversation"]._cron_recover_abandoned_conversations()
        conversation.invalidate_recordset()
        self.assertFalse(conversation.abandonment_recovery_sent)

    def test_conversation_awaiting_ai_not_customer_skipped(self):
        # Last message is from the customer (not the AI) - the AI hasn't even
        # replied yet, so this isn't an "abandoned after our reply" case.
        conversation = self._conversation_with_ai_reply(minutes_ago=20)
        self.env["ai.callcenter.message"].sudo().create({
            "conversation_id": conversation.id, "author_type": "customer", "body": "one more thing",
        })
        self.env["ai.callcenter.conversation"]._cron_recover_abandoned_conversations()
        conversation.invalidate_recordset()
        self.assertFalse(conversation.abandonment_recovery_sent)

    def test_escalated_conversation_not_recovered(self):
        conversation = self._conversation_with_ai_reply(minutes_ago=20)
        conversation.write({"state": "escalated"})
        self.env["ai.callcenter.conversation"]._cron_recover_abandoned_conversations()
        conversation.invalidate_recordset()
        self.assertFalse(conversation.abandonment_recovery_sent)


@tagged("post_install", "-at_install")
class TestAutomationRules(TransactionCase):
    """8.1 Automation rules — if intent=X and confidence>Y -> action Z."""

    def test_intent_only_rule_matches(self):
        Rule = self.env["ai.callcenter.automation.rule"].sudo()
        rule = Rule.create({"name": "Complaint rule", "intent_keys": "complaint", "action": "escalate"})
        self.assertTrue(rule._matches("complaint", 0.9))
        self.assertFalse(rule._matches("general_question", 0.9))

    def test_confidence_below_condition(self):
        Rule = self.env["ai.callcenter.automation.rule"].sudo()
        rule = Rule.create({
            "name": "Low confidence rule", "confidence_below": 0.5, "action": "escalate",
        })
        self.assertTrue(rule._matches("anything", 0.3))
        self.assertFalse(rule._matches("anything", 0.7))

    def test_confidence_above_condition(self):
        Rule = self.env["ai.callcenter.automation.rule"].sudo()
        rule = Rule.create({
            "name": "High confidence rule", "confidence_above": 0.9, "action": "escalate",
        })
        self.assertTrue(rule._matches("anything", 0.95))
        self.assertFalse(rule._matches("anything", 0.5))

    def test_combined_intent_and_confidence_conditions(self):
        Rule = self.env["ai.callcenter.automation.rule"].sudo()
        rule = Rule.create({
            "name": "Combined rule", "intent_keys": "billing_question",
            "confidence_below": 0.6, "action": "escalate",
        })
        self.assertTrue(rule._matches("billing_question", 0.4))
        self.assertFalse(rule._matches("billing_question", 0.8))
        self.assertFalse(rule._matches("other_intent", 0.4))

    def test_find_matching_rule_respects_sequence(self):
        Rule = self.env["ai.callcenter.automation.rule"].sudo()
        Rule.create({"name": "Second", "sequence": 20, "action": "escalate"})
        first = Rule.create({"name": "First", "sequence": 10, "action": "escalate"})
        result = Rule.find_matching_rule("anything", 0.9)
        self.assertEqual(result, first)

    def test_inactive_rule_never_matches(self):
        Rule = self.env["ai.callcenter.automation.rule"].sudo()
        Rule.create({"name": "Inactive rule", "active": False, "action": "escalate"})
        result = Rule.find_matching_rule("anything", 0.9)
        self.assertFalse(result)

    def test_process_incoming_message_escalates_via_matching_rule(self):
        icp = self.env["ir.config_parameter"].sudo()
        icp.set_param("kashyap_ai_callcenter.enabled", "True")
        icp.set_param("kashyap_ai_callcenter.instant_ack_enabled", "False")
        icp.set_param("kashyap_ai_callcenter.knowledge_enabled", "False")
        icp.set_param("kashyap_ai_callcenter.quick_answer_enabled", "False")
        icp.set_param("kashyap_ai_callcenter.confidence_threshold", "0")
        icp.set_param("kashyap_ai_callcenter.whatsapp_enabled", "True")
        icp.set_param("kashyap_ai_callcenter.whatsapp_phone_number_id", "test-phone-id")
        icp.set_param("kashyap_ai_callcenter.whatsapp_access_token", "test-token")
        self.addCleanup(icp.set_param, "kashyap_ai_callcenter.enabled", "False")

        self.env["ai.callcenter.automation.rule"].sudo().create({
            "name": "Escalate complaints", "intent_keys": "complaint", "action": "escalate",
        })
        partner = self.env["res.partner"].create({
            "name": "Rule Escalation Customer", "phone": "+14155551200",
        })
        engine = self.env["ai.callcenter.engine"].sudo()
        payload = {
            "reply": "I understand", "full_answer": "I understand", "confidence": 0.95,
            "action": "none", "intent": "complaint", "escalation_ready": True,
        }
        with patch.object(type(engine), "_call_llm", return_value=(payload, None)), \
                patch.object(type(self.env["ai.callcenter.whatsapp.api"]), "_request", return_value={}):
            engine.process_incoming_message(partner, False, "whatsapp", "this is unacceptable")
        conversation = self.env["ai.callcenter.conversation"].sudo().search(
            [("partner_id", "=", partner.id)], limit=1
        )
        self.assertEqual(conversation.state, "escalated")

    def test_server_action_rule_runs_without_escalating(self):
        model = self.env["ir.model"].sudo().search(
            [("model", "=", "ai.callcenter.conversation")], limit=1
        )
        server_action = self.env["ir.actions.server"].sudo().create({
            "name": "Tag VIP inquiry", "model_id": model.id, "state": "code",
            "code": "record.write({'internal_notes': 'vip inquiry flagged'})",
        })
        self.env["ai.callcenter.automation.rule"].sudo().create({
            "name": "VIP tagging", "intent_keys": "pricing_inquiry",
            "action": "server_action", "server_action_id": server_action.id,
        })
        partner = self.env["res.partner"].create({"name": "Server Rule Customer"})
        conversation = self.env["ai.callcenter.conversation"].sudo().create({
            "partner_id": partner.id, "channel_type": "livechat",
        })
        rule = self.env["ai.callcenter.automation.rule"].sudo().search(
            [("name", "=", "VIP tagging")]
        )
        rule._apply(conversation)
        self.assertEqual(conversation.internal_notes, "vip inquiry flagged")
        self.assertNotEqual(conversation.state, "escalated")

    def test_server_action_rule_runs_via_real_dispatch_path(self):
        """M13: the test above calls _apply() directly, which bypasses
        process_incoming_message's own if/elif dispatch entirely (self.action ==
        "escalate" vs everything else) - the exact shape of bug that let Phase 3.7's
        team-routing ship broken while its own test still passed. This one drives a
        server_action rule through the real dispatch to actually exercise that branch."""
        model = self.env["ir.model"].sudo().search(
            [("model", "=", "ai.callcenter.conversation")], limit=1
        )
        server_action = self.env["ir.actions.server"].sudo().create({
            "name": "Tag pricing inquiry", "model_id": model.id, "state": "code",
            "code": "record.write({'internal_notes': 'pricing inquiry flagged'})",
        })
        self.env["ai.callcenter.automation.rule"].sudo().create({
            "name": "Pricing tagging", "intent_keys": "pricing_inquiry",
            "action": "server_action", "server_action_id": server_action.id,
        })

        icp = self.env["ir.config_parameter"].sudo()
        icp.set_param("kashyap_ai_callcenter.enabled", "True")
        icp.set_param("kashyap_ai_callcenter.instant_ack_enabled", "False")
        icp.set_param("kashyap_ai_callcenter.knowledge_enabled", "False")
        icp.set_param("kashyap_ai_callcenter.quick_answer_enabled", "False")
        icp.set_param("kashyap_ai_callcenter.confidence_threshold", "0")
        icp.set_param("kashyap_ai_callcenter.whatsapp_enabled", "True")
        icp.set_param("kashyap_ai_callcenter.whatsapp_phone_number_id", "test-phone-id")
        icp.set_param("kashyap_ai_callcenter.whatsapp_access_token", "test-token")
        self.addCleanup(icp.set_param, "kashyap_ai_callcenter.enabled", "False")

        partner = self.env["res.partner"].create({
            "name": "Real Dispatch Pricing Customer", "phone": "+14155551300",
        })
        engine = self.env["ai.callcenter.engine"].sudo()
        payload = {
            "reply": "Let me check", "full_answer": "Let me check", "confidence": 0.9,
            "action": "none", "intent": "pricing_inquiry", "escalation_ready": True,
        }
        with patch.object(type(engine), "_call_llm", return_value=(payload, None)), \
                patch.object(type(self.env["ai.callcenter.whatsapp.api"]), "_request", return_value={}):
            engine.process_incoming_message(partner, False, "whatsapp", "how much does this cost?")

        conversation = self.env["ai.callcenter.conversation"].sudo().search(
            [("partner_id", "=", partner.id)], limit=1
        )
        self.assertEqual(conversation.internal_notes, "pricing inquiry flagged")
        self.assertNotEqual(conversation.state, "escalated")
