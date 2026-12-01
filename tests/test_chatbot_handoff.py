# -*- coding: utf-8 -*-
from unittest.mock import patch

from odoo import Command
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestChatbotHandoff(TransactionCase):
    """The forward_ai chatbot step (clicking 'Ask our AI assistant') must degrade
    gracefully on failure instead of leaving the customer stuck with a raw error."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.bot_partner = cls.env["res.partner"].create({"name": "AI Bot"})
        cls.customer = cls.env["res.partner"].create({"name": "Visitor"})
        cls.livechat_channel = cls.env["im_livechat.channel"].create({
            "name": "Handoff Test Chat",
            "user_ids": [(6, 0, [cls.env.ref("base.user_admin").id])],
        })
        cls.script = cls.env["chatbot.script"].create({"title": "Test Script"})
        cls.step = cls.env["chatbot.script.step"].create({
            "chatbot_script_id": cls.script.id,
            "message": "I'm your AI assistant.",
            "step_type": "forward_ai",
            "sequence": 1,
        })

    def _create_channel(self):
        return self.env["discuss.channel"].create({
            "name": "Handoff session",
            "channel_type": "livechat",
            "livechat_channel_id": self.livechat_channel.id,
            "livechat_operator_id": self.bot_partner.id,
            "channel_member_ids": [
                Command.create({
                    "partner_id": self.bot_partner.id,
                    "livechat_member_type": "bot",
                }),
                Command.create({
                    "partner_id": self.customer.id,
                    "livechat_member_type": "visitor",
                }),
            ],
        })

    def test_handoff_success_activates_ai_mode(self):
        channel = self._create_channel()
        channel._kashyap_forward_ai_assistant(self.step)
        self.assertTrue(channel.ai_cc_active)
        self.assertFalse(channel.chatbot_current_step_id)

    def test_handoff_failure_logs_and_degrades_gracefully(self):
        channel = self._create_channel()
        with patch.object(
            type(channel), "_chatbot_post_message",
            side_effect=RuntimeError("boom"),
        ):
            # Must not raise - this is the real bug: an unhandled exception here used to
            # surface as a bare JSON-RPC error with nothing logged.
            channel._kashyap_forward_ai_assistant(self.step)

        failure = self.env["ai.callcenter.failure.log"].search([
            ("channel_id", "=", channel.id),
        ], limit=1)
        self.assertTrue(failure, "failure must be logged, not silently swallowed")
        self.assertIn("boom", failure.error_message)
        # ai_cc_active must NOT be left true after a failed handoff.
        self.assertFalse(channel.ai_cc_active)
