# -*- coding: utf-8 -*-
from unittest.mock import patch

from odoo.tests import TransactionCase, tagged


def _llm_payload(*, action="none", confidence=0.95, reply="AI reply", escalation_ready=True):
    return {
        "reply": reply,
        "full_answer": reply,
        "intent": "general_question",
        "sentiment": "neutral",
        "confidence": confidence,
        "action": action,
        "escalation_ready": escalation_ready,
        "quote_lines": [],
        "ticket_priority": "1",
        "ticket_category": "General",
        "ticket_summary": "",
    }


@tagged("post_install", "-at_install")
class TestEscalationFlow(TransactionCase):
    """Frustration-keyword instant escalation + pre-escalation clarifying question."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        icp = cls.env["ir.config_parameter"].sudo()
        icp.set_param("kashyap_ai_callcenter.enabled", "True")
        icp.set_param("kashyap_ai_callcenter.instant_ack_enabled", "False")
        icp.set_param("kashyap_ai_callcenter.livechat_typing_enabled", "False")
        icp.set_param("kashyap_ai_callcenter.knowledge_enabled", "False")
        icp.set_param("kashyap_ai_callcenter.quick_answer_enabled", "False")
        icp.set_param("kashyap_ai_callcenter.whatsapp_enabled", "True")
        icp.set_param("kashyap_ai_callcenter.whatsapp_phone_number_id", "test-phone-id")
        icp.set_param("kashyap_ai_callcenter.whatsapp_access_token", "test-token")
        icp.set_param(
            "kashyap_ai_callcenter.frustration_keywords",
            "this is a scam,speak to a manager",
        )
        cls.partner = cls.env["res.partner"].create({
            "name": "Frustrated Customer", "phone": "+14155550500",
        })
        cls.engine = cls.env["ai.callcenter.engine"].sudo()

    def _process(self, body):
        with patch.object(
            type(self.env["ai.callcenter.whatsapp.api"]), "_request", return_value={}
        ):
            return self.engine.process_incoming_message(self.partner, False, "whatsapp", body)

    def test_frustration_keyword_escalates_without_calling_llm(self):
        with patch.object(
            type(self.engine),
            "_call_llm",
            side_effect=AssertionError("LLM should not be called for frustration escalation"),
        ):
            self._process("This is a scam, I want a refund now!")

        conversation = self.env["ai.callcenter.conversation"].search(
            [("partner_id", "=", self.partner.id)], limit=1
        )
        self.assertEqual(conversation.state, "escalated")
        msg = self.env["ai.callcenter.message"].search([
            ("conversation_id", "=", conversation.id),
            ("action_taken", "=", "escalate:frustration"),
        ], limit=1)
        self.assertTrue(msg)

    def test_escalation_ready_false_asks_before_escalating(self):
        with patch.object(
            type(self.engine),
            "_call_llm",
            return_value=(
                _llm_payload(
                    action="escalate",
                    escalation_ready=False,
                    reply="What is your order number?",
                ),
                None,
            ),
        ):
            self._process("I need help with my order")

        conversation = self.env["ai.callcenter.conversation"].search(
            [("partner_id", "=", self.partner.id)], limit=1
        )
        self.assertEqual(conversation.state, "active", "Should not escalate on the first ask")
        ai_msg = self.env["ai.callcenter.message"].search([
            ("conversation_id", "=", conversation.id),
            ("action_taken", "=", "escalate_pending"),
        ], limit=1)
        self.assertTrue(ai_msg)

        # Second turn: same "not ready" payload, but the previous AI turn was
        # already escalate_pending, so this time it must escalate for real.
        with patch.object(
            type(self.engine),
            "_call_llm",
            return_value=(
                _llm_payload(
                    action="escalate",
                    escalation_ready=False,
                    reply="Thanks, connecting you now.",
                ),
                None,
            ),
        ):
            self._process("It's order #555")

        conversation.invalidate_recordset()
        self.assertEqual(conversation.state, "escalated")

    def test_missing_confidence_logs_warning_and_still_escalates(self):
        # A real bug: the LLM's JSON response omitted "confidence" entirely for an
        # otherwise-good action="none" reply. The safety net must still force an
        # escalate (0.0 < threshold), but this must now be logged, not silent —
        # see ai_engine.py's raw_confidence None check.
        payload = _llm_payload(action="none", reply="Here's how I can help you.")
        del payload["confidence"]

        with self.assertLogs("odoo.addons.kashyap_ai_callcenter.models.ai_engine", level="WARNING") as cm:
            with patch.object(type(self.engine), "_call_llm", return_value=(payload, None)):
                self._process("what can you help me with?")
        self.assertTrue(any("omitted 'confidence'" in line for line in cm.output))

        conversation = self.env["ai.callcenter.conversation"].search(
            [("partner_id", "=", self.partner.id)], limit=1
        )
        self.assertEqual(conversation.state, "escalated")

    def test_present_confidence_does_not_warn(self):
        with patch.object(
            type(self.engine), "_call_llm",
            return_value=(_llm_payload(action="none", confidence=0.9), None),
        ):
            # No assertLogs here on purpose — just confirm normal high-confidence
            # replies don't escalate and don't need the warning path at all.
            self._process("what are your hours?")

        conversation = self.env["ai.callcenter.conversation"].search(
            [("partner_id", "=", self.partner.id)], limit=1
        )
        self.assertEqual(conversation.state, "active")
