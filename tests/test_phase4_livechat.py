# -*- coding: utf-8 -*-
from datetime import timedelta
from unittest.mock import patch

from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestPartnerLanguage(TransactionCase):
    """4.8 Language detection — respects the customer's own res.partner.lang when known."""

    def test_partner_lang_overrides_company_default(self):
        self.env["res.lang"].sudo().search([("code", "=", "fr_FR")]).write({"active": True})
        partner = self.env["res.partner"].create({"name": "French Customer", "lang": "fr_FR"})
        engine = self.env["ai.callcenter.engine"]
        lang_code, _lang_name = engine._resolve_company_language(partner=partner)
        self.assertEqual(lang_code, "fr_FR")

    def test_no_partner_falls_back_to_company_default(self):
        engine = self.env["ai.callcenter.engine"]
        lang_code, _lang_name = engine._resolve_company_language()
        self.assertTrue(lang_code)


@tagged("post_install", "-at_install")
class TestPerChannelAiEnable(TransactionCase):
    """4.1 Per Live Chat channel config — AI can be disabled for a specific widget."""

    def setUp(self):
        super().setUp()
        icp = self.env["ir.config_parameter"].sudo()
        icp.set_param("kashyap_ai_callcenter.enabled", "True")
        icp.set_param("kashyap_ai_callcenter.livechat_mode", "ai_only")
        self.addCleanup(icp.set_param, "kashyap_ai_callcenter.enabled", "False")
        self.livechat_channel = self.env["im_livechat.channel"].create({"name": "Test Widget"})
        self.operator = self.env["res.partner"].create({"name": "Operator"})

    def _channel(self):
        return self.env["discuss.channel"].sudo().create({
            "name": "Session",
            "channel_type": "livechat",
            "livechat_operator_id": self.operator.id,
            "livechat_channel_id": self.livechat_channel.id,
        })

    def test_ai_enabled_by_default(self):
        channel = self._channel()
        self.assertTrue(channel._kashyap_ai_should_handle_livechat())

    def test_ai_disabled_per_widget(self):
        self.livechat_channel.ai_cc_enabled = False
        channel = self._channel()
        self.assertFalse(channel._kashyap_ai_should_handle_livechat())


@tagged("post_install", "-at_install")
class TestBusinessHoursAiDisabled(TransactionCase):
    """4.2 — AI can be fully disabled outside business hours (not just a notice)."""

    def setUp(self):
        super().setUp()
        icp = self.env["ir.config_parameter"].sudo()
        icp.set_param("kashyap_ai_callcenter.enabled", "True")
        icp.set_param("kashyap_ai_callcenter.instant_ack_enabled", "False")
        icp.set_param("kashyap_ai_callcenter.knowledge_enabled", "False")
        icp.set_param("kashyap_ai_callcenter.quick_answer_enabled", "False")
        icp.set_param("kashyap_ai_callcenter.whatsapp_enabled", "True")
        icp.set_param("kashyap_ai_callcenter.whatsapp_phone_number_id", "test-phone-id")
        icp.set_param("kashyap_ai_callcenter.whatsapp_access_token", "test-token")
        self.addCleanup(icp.set_param, "kashyap_ai_callcenter.enabled", "False")
        self.addCleanup(icp.set_param, "kashyap_ai_callcenter.business_hours_ai_disabled", "False")
        # Empty attendance_ids = always "outside hours" (deterministic, no time mocking needed).
        self.closed_calendar = self.env["resource.calendar"].create({
            "name": "Always Closed", "attendance_ids": [(5, 0, 0)],
        })
        icp.set_param("kashyap_ai_callcenter.business_calendar_id", str(self.closed_calendar.id))
        self.partner = self.env["res.partner"].create({
            "name": "Off Hours Customer", "phone": "+14155550800",
        })
        self.engine = self.env["ai.callcenter.engine"].sudo()

    def _process(self, body):
        with patch.object(
            type(self.engine), "_call_llm", return_value=(None, None)
        ) as mock_call, patch.object(
            type(self.env["ai.callcenter.whatsapp.api"]), "_request", return_value={}
        ):
            self.engine.process_incoming_message(self.partner, False, "whatsapp", body)
            return mock_call

    def test_llm_skipped_when_disabled_outside_hours(self):
        self.env["ir.config_parameter"].sudo().set_param(
            "kashyap_ai_callcenter.business_hours_ai_disabled", "True"
        )
        mock_call = self._process("hello")
        mock_call.assert_not_called()
        failure = self.env["ai.callcenter.failure.log"].sudo().search(
            [("failure_type", "=", "outside_business_hours")], limit=1
        )
        self.assertTrue(failure)

    def test_llm_still_called_when_toggle_off(self):
        mock_call = self._process("hello")
        mock_call.assert_called_once()


@tagged("post_install", "-at_install")
class TestChatRatingCsat(TransactionCase):
    """4.6 Chat rating follow-up — bridges Odoo's native rating.rating to the conversation."""

    def test_rating_on_linked_channel_logs_csat(self):
        partner = self.env["res.partner"].create({"name": "Rating Test Customer"})
        operator = self.env["res.partner"].create({"name": "Rating Test Operator"})
        channel = self.env["discuss.channel"].sudo().create({
            "name": "Rating session", "channel_type": "livechat",
            "livechat_operator_id": operator.id,
        })
        conversation = self.env["ai.callcenter.conversation"].sudo().create({
            "partner_id": partner.id, "channel_id": channel.id, "channel_type": "livechat",
        })
        channel_model = self.env["ir.model"].sudo().search([("model", "=", "discuss.channel")], limit=1)
        self.env["rating.rating"].sudo().create({
            "res_model_id": channel_model.id, "res_id": channel.id, "rating": 5,
        })
        self.assertEqual(conversation.csat_rating, 5)

    def test_rating_on_unrelated_model_ignored(self):
        partner = self.env["res.partner"].create({"name": "Unrelated"})
        partner_model = self.env["ir.model"].sudo().search([("model", "=", "res.partner")], limit=1)
        # Should not raise, no ai.callcenter.conversation exists for this res_id/model.
        self.env["rating.rating"].sudo().create({
            "res_model_id": partner_model.id, "res_id": partner.id, "rating": 3,
        })


@tagged("post_install", "-at_install")
class TestCannedResponseSync(TransactionCase):
    """4.9 Canned response sync — bridges mail.canned.response into quick answers."""

    def test_sync_creates_quick_answer(self):
        canned = self.env["mail.canned.response"].sudo().create({
            "source": "opening_hours", "substitution": "We're open 9am-5pm Mon-Fri.",
        })
        self.env["ai.callcenter.quick.answer"].action_sync_canned_responses()
        quick_answer = self.env["ai.callcenter.quick.answer"].search(
            [("canned_response_id", "=", canned.id)]
        )
        self.assertTrue(quick_answer)
        self.assertEqual(quick_answer.trigger_value, "opening_hours")
        self.assertIn("9am-5pm", quick_answer.reply)

    def test_sync_is_idempotent(self):
        canned = self.env["mail.canned.response"].sudo().create({
            "source": "refund_policy", "substitution": "Refunds within 30 days.",
        })
        self.env["ai.callcenter.quick.answer"].action_sync_canned_responses()
        canned.substitution = "Refunds within 14 days."
        self.env["ai.callcenter.quick.answer"].action_sync_canned_responses()
        quick_answers = self.env["ai.callcenter.quick.answer"].search(
            [("canned_response_id", "=", canned.id)]
        )
        self.assertEqual(len(quick_answers), 1)
        self.assertIn("14 days", quick_answers.reply)
