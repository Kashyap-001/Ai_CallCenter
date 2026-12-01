# -*- coding: utf-8 -*-
from odoo import fields
from odoo.tests import TransactionCase, tagged
from unittest.mock import patch


def _llm_payload(*, action="none", confidence=0.95, reply="AI reply"):
    return {
        "reply": reply,
        "full_answer": reply,
        "intent": "general_question",
        "sentiment": "neutral",
        "confidence": confidence,
        "action": action,
        "escalation_ready": True,
        "quote_lines": [],
        "ticket_priority": "1",
        "ticket_category": "General",
        "ticket_summary": "",
    }


@tagged("post_install", "-at_install")
class TestChannelPersona(TransactionCase):
    """3.12 Custom AI persona per channel."""

    def setUp(self):
        super().setUp()
        icp = self.env["ir.config_parameter"].sudo()
        icp.set_param("kashyap_ai_callcenter.livechat_persona", "Be extra casual and use emoji.")
        icp.set_param("kashyap_ai_callcenter.whatsapp_persona", "Keep replies short, formal tone.")
        self.addCleanup(icp.set_param, "kashyap_ai_callcenter.livechat_persona", "")
        self.addCleanup(icp.set_param, "kashyap_ai_callcenter.whatsapp_persona", "")

    def test_livechat_persona_included_for_livechat_channel(self):
        engine = self.env["ai.callcenter.engine"]
        config = engine._get_config()
        prompt = engine._build_system_prompt(config, "hi", self.env["res.partner"], channel_type="livechat")
        self.assertIn("extra casual", prompt)
        self.assertNotIn("Keep replies short", prompt)

    def test_whatsapp_persona_included_for_whatsapp_channel(self):
        engine = self.env["ai.callcenter.engine"]
        config = engine._get_config()
        prompt = engine._build_system_prompt(config, "hi", self.env["res.partner"], channel_type="whatsapp")
        self.assertIn("Keep replies short", prompt)
        self.assertNotIn("extra casual", prompt)

    def test_no_channel_type_includes_neither_persona(self):
        engine = self.env["ai.callcenter.engine"]
        config = engine._get_config()
        prompt = engine._build_system_prompt(config, "hi", self.env["res.partner"])
        self.assertNotIn("extra casual", prompt)
        self.assertNotIn("Keep replies short", prompt)


@tagged("post_install", "-at_install")
class TestDailyBudget(TransactionCase):
    """3.9 Confidence + cost controls — daily LLM call budget cap."""

    def setUp(self):
        super().setUp()
        icp = self.env["ir.config_parameter"].sudo()
        self.today_key = f"kashyap_ai_callcenter.api_calls_{fields.Datetime.now().strftime('%Y%m%d')}"
        self.addCleanup(icp.set_param, self.today_key, "0")

    def test_unlimited_by_default(self):
        engine = self.env["ai.callcenter.engine"]
        config = {"daily_api_call_limit": 0}
        for _ in range(5):
            self.assertFalse(engine._daily_budget_exceeded(config))

    def test_exceeds_limit_after_threshold(self):
        engine = self.env["ai.callcenter.engine"]
        config = {"daily_api_call_limit": 2}
        self.assertFalse(engine._daily_budget_exceeded(config))
        self.assertFalse(engine._daily_budget_exceeded(config))
        self.assertTrue(engine._daily_budget_exceeded(config))

    def test_counter_persists_across_calls_same_day(self):
        engine = self.env["ai.callcenter.engine"]
        config = {"daily_api_call_limit": 1}
        engine._daily_budget_exceeded(config)
        self.assertTrue(engine._daily_budget_exceeded(config))

    def test_budget_exceeded_skips_llm_and_escalates(self):
        icp = self.env["ir.config_parameter"].sudo()
        icp.set_param("kashyap_ai_callcenter.enabled", "True")
        icp.set_param("kashyap_ai_callcenter.instant_ack_enabled", "False")
        icp.set_param("kashyap_ai_callcenter.knowledge_enabled", "False")
        icp.set_param("kashyap_ai_callcenter.quick_answer_enabled", "False")
        icp.set_param("kashyap_ai_callcenter.whatsapp_enabled", "True")
        icp.set_param("kashyap_ai_callcenter.whatsapp_phone_number_id", "test-phone-id")
        icp.set_param("kashyap_ai_callcenter.whatsapp_access_token", "test-token")
        icp.set_param("kashyap_ai_callcenter.daily_api_call_limit", "1")
        self.addCleanup(icp.set_param, "kashyap_ai_callcenter.enabled", "False")
        self.addCleanup(icp.set_param, "kashyap_ai_callcenter.daily_api_call_limit", "0")

        partner = self.env["res.partner"].create({
            "name": "Budget Test Customer", "phone": "+14155550600",
        })
        engine = self.env["ai.callcenter.engine"].sudo()
        with patch.object(
            type(engine), "_call_llm", return_value=(_llm_payload(), None)
        ) as mock_call, patch.object(
            type(self.env["ai.callcenter.whatsapp.api"]), "_request", return_value={}
        ):
            # First message stays within the limit of 1 -> LLM is still called.
            engine.process_incoming_message(partner, False, "whatsapp", "hello 1")
            self.assertEqual(mock_call.call_count, 1)
            # Second message pushes the counter past the limit -> LLM is skipped entirely.
            engine.process_incoming_message(partner, False, "whatsapp", "hello 2")
            self.assertEqual(mock_call.call_count, 1)

        failure = self.env["ai.callcenter.failure.log"].sudo().search(
            [("failure_type", "=", "budget_exceeded")], limit=1
        )
        self.assertTrue(failure)


@tagged("post_install", "-at_install")
class TestHandoffSummary(TransactionCase):
    """3.11 Conversation summary for agents."""

    def setUp(self):
        super().setUp()
        icp = self.env["ir.config_parameter"].sudo()
        icp.set_param("kashyap_ai_callcenter.handoff_summary_enabled", "True")
        self.addCleanup(icp.set_param, "kashyap_ai_callcenter.handoff_summary_enabled", "False")
        self.partner = self.env["res.partner"].create({"name": "Summary Test Customer"})
        self.conversation = self.env["ai.callcenter.conversation"].sudo().create({
            "partner_id": self.partner.id, "channel_type": "livechat",
        })
        self.env["ai.callcenter.message"].sudo().create({
            "conversation_id": self.conversation.id,
            "author_type": "customer",
            "body": "My order hasn't arrived and it's been two weeks.",
        })

    def test_escalate_generates_summary_when_enabled(self):
        engine = self.env["ai.callcenter.engine"]
        with patch.object(
            type(engine), "_call_llm",
            return_value=({"full_answer": "Customer's order is 2 weeks late.", "reply": "..."}, None),
        ):
            self.conversation.action_escalate()
        self.assertEqual(self.conversation.handoff_summary, "Customer's order is 2 weeks late.")

    def test_no_summary_when_disabled(self):
        self.env["ir.config_parameter"].sudo().set_param(
            "kashyap_ai_callcenter.handoff_summary_enabled", "False"
        )
        engine = self.env["ai.callcenter.engine"]
        with patch.object(type(engine), "_call_llm") as mock_call:
            self.conversation.action_escalate()
        mock_call.assert_not_called()
        self.assertFalse(self.conversation.handoff_summary)

    def test_summary_not_regenerated_once_set(self):
        self.conversation.handoff_summary = "Already summarized."
        engine = self.env["ai.callcenter.engine"]
        with patch.object(type(engine), "_call_llm") as mock_call:
            self.conversation.action_escalate()
        mock_call.assert_not_called()
        self.assertEqual(self.conversation.handoff_summary, "Already summarized.")

    def test_no_summary_call_when_daily_budget_already_exceeded(self):
        """Real bug, 2026-08-10 audit (M4): keyword/frustration-keyword escalation
        reaches action_escalate() (and this summary call) before the main pipeline's
        own daily budget check is ever reached - this was the one LLM call path that
        could spend uncounted against the org-wide daily cap."""
        engine = self.env["ai.callcenter.engine"]
        with patch.object(type(engine), "_daily_budget_exceeded", return_value=True), patch.object(
            type(engine), "_call_llm",
        ) as mock_call:
            self.conversation.action_escalate()
        mock_call.assert_not_called()
        self.assertFalse(self.conversation.handoff_summary)


@tagged("post_install", "-at_install")
class TestSustainedSentimentEscalation(TransactionCase):
    """3.8 Sustained sentiment escalation — N consecutive negative turns, not one message."""

    def setUp(self):
        super().setUp()
        icp = self.env["ir.config_parameter"].sudo()
        icp.set_param("kashyap_ai_callcenter.enabled", "True")
        icp.set_param("kashyap_ai_callcenter.instant_ack_enabled", "False")
        icp.set_param("kashyap_ai_callcenter.knowledge_enabled", "False")
        icp.set_param("kashyap_ai_callcenter.quick_answer_enabled", "False")
        icp.set_param("kashyap_ai_callcenter.confidence_threshold", "0")
        icp.set_param("kashyap_ai_callcenter.whatsapp_enabled", "True")
        icp.set_param("kashyap_ai_callcenter.whatsapp_phone_number_id", "test-phone-id")
        icp.set_param("kashyap_ai_callcenter.whatsapp_access_token", "test-token")
        icp.set_param("kashyap_ai_callcenter.sustained_negative_turns", "2")
        self.addCleanup(icp.set_param, "kashyap_ai_callcenter.enabled", "False")
        self.addCleanup(icp.set_param, "kashyap_ai_callcenter.sustained_negative_turns", "0")
        self.partner = self.env["res.partner"].create({
            "name": "Sentiment Test Customer", "phone": "+14155550700",
        })
        self.engine = self.env["ai.callcenter.engine"].sudo()

    def _process(self, body, sentiment):
        payload = _llm_payload(confidence=0.9)
        payload["sentiment"] = sentiment
        with patch.object(type(self.engine), "_call_llm", return_value=(payload, None)), \
                patch.object(type(self.env["ai.callcenter.whatsapp.api"]), "_request", return_value={}):
            return self.engine.process_incoming_message(self.partner, False, "whatsapp", body)

    def _conversation(self):
        return self.env["ai.callcenter.conversation"].sudo().search(
            [("partner_id", "=", self.partner.id)], limit=1
        )

    def test_two_consecutive_negative_turns_escalates(self):
        self._process("this is bad", "negative")
        conversation = self._conversation()
        self.assertEqual(conversation.state, "active")
        self._process("still bad", "negative")
        self.assertEqual(conversation.state, "escalated")

    def test_interrupted_streak_does_not_escalate(self):
        self._process("this is bad", "negative")
        self._process("ok fine", "positive")
        conversation = self._conversation()
        self._process("bad again", "negative")
        self.assertEqual(conversation.state, "active")

    def test_disabled_by_default_zero(self):
        self.env["ir.config_parameter"].sudo().set_param(
            "kashyap_ai_callcenter.sustained_negative_turns", "0"
        )
        self._process("this is bad", "negative")
        self._process("still bad", "negative")
        self._process("still bad again", "negative")
        conversation = self._conversation()
        self.assertEqual(conversation.state, "active")


@tagged("post_install", "-at_install")
class TestIntentRouting(TransactionCase):
    """3.7 Intent-based routing — teams opt in via intent_keys, else fall back to the
    single fixed default team (backward compatible)."""

    def setUp(self):
        super().setUp()
        self.billing_team = self.env["ai.callcenter.support.team"].create({
            "name": "Billing", "intent_keys": "billing_question, refund",
        })
        self.default_team = self.env["ai.callcenter.support.team"].create({"name": "General"})

    def test_matching_intent_routes_to_team(self):
        Team = self.env["ai.callcenter.support.team"]
        team = Team.resolve_team_for_intent(
            "billing_question", fallback_team_id=self.default_team.id
        )
        self.assertEqual(team, self.billing_team)

    def test_non_matching_intent_falls_back_to_default(self):
        Team = self.env["ai.callcenter.support.team"]
        team = Team.resolve_team_for_intent(
            "general_question", fallback_team_id=self.default_team.id
        )
        self.assertEqual(team, self.default_team)

    def test_no_intent_and_no_fallback_returns_empty(self):
        Team = self.env["ai.callcenter.support.team"]
        team = Team.resolve_team_for_intent(None)
        self.assertFalse(team)

    def test_create_ticket_action_routes_by_intent(self):
        partner = self.env["res.partner"].create({"name": "Routing Test Customer"})
        conversation = self.env["ai.callcenter.conversation"].sudo().create({
            "partner_id": partner.id, "channel_type": "livechat",
        })
        engine = self.env["ai.callcenter.engine"].sudo()
        config = {"support_team_id": str(self.default_team.id)}
        ai_data = {
            "intent": "refund", "ticket_priority": "1", "ticket_category": "Billing",
            "reply": "I'll create a ticket for that.",
        }
        ticket = engine._create_ticket(conversation, partner, config, ai_data)
        self.assertEqual(ticket.team_id, self.billing_team)


@tagged("post_install", "-at_install")
class TestBotPartnerIdentity(TransactionCase):
    """3.13 Dedicated bot partner identity — opt-in, backward compatible."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.operator = cls.env["res.partner"].create({"name": "Human Operator"})
        cls.bot_partner = cls.env["res.partner"].create({"name": "AI Agent"})
        cls.channel = cls.env["discuss.channel"].sudo().create({
            "name": "Bot identity test",
            "channel_type": "livechat",
            "livechat_operator_id": cls.operator.id,
        })

    def setUp(self):
        super().setUp()
        icp = self.env["ir.config_parameter"].sudo()
        self.addCleanup(icp.set_param, "kashyap_ai_callcenter.bot_partner_id", "")

    def test_falls_back_to_operator_when_unconfigured(self):
        self.assertEqual(self.channel._kashyap_ai_author_partner(), self.operator)

    def test_uses_configured_bot_partner_when_set(self):
        self.env["ir.config_parameter"].sudo().set_param(
            "kashyap_ai_callcenter.bot_partner_id", str(self.bot_partner.id)
        )
        self.assertEqual(self.channel._kashyap_ai_author_partner(), self.bot_partner)

    def test_configured_bot_partner_recognized_as_bot_author(self):
        self.env["ir.config_parameter"].sudo().set_param(
            "kashyap_ai_callcenter.bot_partner_id", str(self.bot_partner.id)
        )
        self.assertTrue(self.channel._kashyap_ai_is_bot_author(self.bot_partner))

    def test_operator_still_recognized_as_bot_author_when_unconfigured(self):
        self.assertTrue(self.channel._kashyap_ai_is_bot_author(self.operator))
