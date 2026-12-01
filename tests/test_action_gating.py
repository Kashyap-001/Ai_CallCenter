# -*- coding: utf-8 -*-
"""Regression test, 2026-08-05 audit (M3): the base system prompt unconditionally
advertised create_quote/create_ticket as valid actions to the LLM regardless of the
auto_create_quote/auto_create_ticket Settings toggles. When disabled, the LLM could
still choose that action - nothing in the dispatch chain handled it, action_taken
silently stayed "none", and nothing was logged."""
import logging
from unittest.mock import patch

from odoo.tests import TransactionCase, tagged


def _llm_payload(*, action="none", reply="AI reply", confidence=0.95):
    return {
        "reply": reply,
        "full_answer": reply,
        "intent": "general_question",
        "sentiment": "neutral",
        "confidence": confidence,
        "action": action,
        "quote_lines": [],
        "ticket_priority": "1",
        "ticket_category": "General",
        "ticket_summary": "",
    }


@tagged("post_install", "-at_install")
class TestActionGatingPromptText(TransactionCase):

    def test_disabled_quote_action_is_called_out_in_the_prompt(self):
        engine = self.env["ai.callcenter.engine"].sudo()
        config = {"auto_create_quote": False, "auto_create_ticket": True, "data_access_enabled": False}
        instructions = engine._build_response_schema_instructions(config)
        self.assertIn('never set action to "create_quote"', instructions)
        self.assertNotIn('never set action to "create_ticket"', instructions)

    def test_disabled_ticket_action_is_called_out_in_the_prompt(self):
        engine = self.env["ai.callcenter.engine"].sudo()
        config = {"auto_create_quote": True, "auto_create_ticket": False, "data_access_enabled": False}
        instructions = engine._build_response_schema_instructions(config)
        self.assertIn('never set action to "create_ticket"', instructions)
        self.assertNotIn('never set action to "create_quote"', instructions)

    def test_both_enabled_adds_no_override_notes(self):
        engine = self.env["ai.callcenter.engine"].sudo()
        config = {"auto_create_quote": True, "auto_create_ticket": True, "data_access_enabled": False}
        instructions = engine._build_response_schema_instructions(config)
        self.assertNotIn("DISABLED right now", instructions)


@tagged("post_install", "-at_install")
class TestActionGatingDispatch(TransactionCase):
    """Defense-in-depth: even with the prompt fix above, a free/lightweight model can
    still ignore instructions - confirm the dispatch chain degrades safely (no crash,
    no quote/ticket created, a warning logged) instead of silently doing nothing."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        icp = cls.env["ir.config_parameter"].sudo()
        icp.set_param("kashyap_ai_callcenter.enabled", "True")
        icp.set_param("kashyap_ai_callcenter.instant_ack_enabled", "False")
        icp.set_param("kashyap_ai_callcenter.knowledge_enabled", "False")
        icp.set_param("kashyap_ai_callcenter.quick_answer_enabled", "False")
        icp.set_param("kashyap_ai_callcenter.auto_create_quote", "False")
        icp.set_param("kashyap_ai_callcenter.auto_create_ticket", "False")
        cls.partner = cls.env["res.partner"].create({"name": "Action Gating Customer"})
        cls.engine = cls.env["ai.callcenter.engine"].sudo()

    def _process(self, action):
        with patch.object(
            type(self.engine), "_call_llm", return_value=(_llm_payload(action=action), None)
        ), patch.object(
            type(self.env["ai.callcenter.whatsapp.api"]), "_request", return_value={}
        ):
            return self.engine.process_incoming_message(self.partner, False, "whatsapp", "hi")

    def test_disabled_create_quote_is_ignored_not_crashed(self):
        # Direct patch on the module logger rather than assertLogs - simpler, and
        # sidesteps an unrelated RecursionError observed deep in Odoo's ORM domain
        # optimizer (orm/domains.py) when assertLogs wrapped this particular call
        # chain in this environment. Not worth chasing further given a standard,
        # already-proven-simpler technique avoids it entirely.
        with patch("odoo.addons.kashyap_ai_callcenter.models.ai_engine._logger") as mock_logger:
            self._process("create_quote")
        self.assertTrue(mock_logger.warning.called)
        # args = (template, action, conversation.id, action.replace("create_", "")) -
        # the %s placeholders aren't substituted until logging actually renders them,
        # so check the raw positional args, not a literal substring of the template.
        self.assertEqual(mock_logger.warning.call_args.args[1], "create_quote")
        self.assertEqual(mock_logger.warning.call_args.args[3], "quote")
        self.assertFalse(self.env["sale.order"].search([("partner_id", "=", self.partner.id)]))

    def test_disabled_create_ticket_is_ignored_not_crashed(self):
        with patch("odoo.addons.kashyap_ai_callcenter.models.ai_engine._logger") as mock_logger:
            self._process("create_ticket")
        self.assertTrue(mock_logger.warning.called)
        self.assertEqual(mock_logger.warning.call_args.args[1], "create_ticket")
        self.assertEqual(mock_logger.warning.call_args.args[3], "ticket")
        self.assertFalse(
            self.env["ai.callcenter.support.ticket"].search([("partner_id", "=", self.partner.id)])
        )
