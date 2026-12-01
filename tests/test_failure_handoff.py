# -*- coding: utf-8 -*-
"""_fail_queue_job_with_handoff's own except-block is a defensive fallback - it must
never itself crash, or a queue job is left permanently stuck in "processing" with the
customer getting no reply at all. Regression coverage for a real bug: this except-block
called _logger.exception(...) with _logger never imported in the module, so any failure
inside the primary handoff path raised NameError instead of degrading gracefully."""
from unittest.mock import patch

from odoo import Command
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestFailureHandoff(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        icp = cls.env["ir.config_parameter"].sudo()
        icp.set_param("kashyap_ai_callcenter.enabled", "True")
        cls.operator_user = cls.env.ref("base.user_admin")
        cls.livechat_channel = cls.env["im_livechat.channel"].create({
            "name": "Failure Handoff Test Channel",
            "user_ids": [(6, 0, [cls.operator_user.id])],
        })
        cls.bot_partner = cls.env["res.partner"].create({"name": "AI Bot Operator"})
        cls.customer = cls.env["res.partner"].create({"name": "Failure Handoff Customer"})
        cls.engine = cls.env["ai.callcenter.engine"].sudo()

    def _create_discuss_channel(self):
        return self.env["discuss.channel"].create({
            "name": "Failure handoff session",
            "channel_type": "livechat",
            "livechat_channel_id": self.livechat_channel.id,
            "livechat_operator_id": self.bot_partner.id,
            "ai_cc_active": True,
            "channel_member_ids": [
                Command.create({
                    "partner_id": self.bot_partner.id,
                    "livechat_member_type": "bot",
                }),
                Command.create({"partner_id": self.customer.id}),
            ],
        })

    def _create_job(self, channel):
        return self.env["ai.callcenter.queue"].create({
            "partner_id": self.customer.id,
            "channel_id": channel.id,
            "channel_type": "livechat",
            "body": "Hello, I need help",
        })

    def test_inner_failure_does_not_raise_and_still_posts_fallback(self):
        """The real regression test: force _handle_processing_failure to blow up and
        confirm the except-block degrades gracefully instead of raising NameError."""
        channel = self._create_discuss_channel()
        job = self._create_job(channel)
        with patch.object(
            type(self.engine), "_handle_processing_failure",
            side_effect=RuntimeError("boom"),
        ):
            # Must not raise - this is exactly what NameError('_logger') broke before.
            result = self.engine._fail_queue_job_with_handoff(job, "original error")

        self.assertEqual(result, False)
        conversation = self.env["ai.callcenter.conversation"].search(
            [("partner_id", "=", self.customer.id)], limit=1
        )
        self.assertEqual(conversation.state, "escalated")
        self.assertFalse(channel.ai_cc_active)
        fallback_msg = self.env["mail.message"].search([
            ("model", "=", "discuss.channel"),
            ("res_id", "=", channel.id),
        ], order="id desc", limit=1)
        self.assertIn("having trouble", fallback_msg.body)

    def test_normal_path_still_works(self):
        """Sanity check the non-failure path is unaffected by the logging fix."""
        channel = self._create_discuss_channel()
        job = self._create_job(channel)
        result = self.engine._fail_queue_job_with_handoff(job, "queue error")
        self.assertTrue(result)
        conversation = self.env["ai.callcenter.conversation"].search(
            [("partner_id", "=", self.customer.id)], limit=1
        )
        self.assertEqual(conversation.state, "escalated")

    def test_inner_failure_on_whatsapp_still_sends_fallback_and_escalates(self):
        """Real bug, 2026-08-10 audit (M2): this except-block's fallback only ever
        checked job.channel_id (always falsy for WhatsApp, which has no discuss.channel)
        - a WhatsApp customer hitting this same inner failure got no fallback message
        and the conversation was never marked escalated, unlike the livechat case above."""
        icp = self.env["ir.config_parameter"].sudo()
        icp.set_param("kashyap_ai_callcenter.whatsapp_phone_number_id", "test-phone-id")
        icp.set_param("kashyap_ai_callcenter.whatsapp_access_token", "test-token")
        wa_customer = self.env["res.partner"].create({
            "name": "WA Failure Handoff Customer", "phone": "+14155550600",
        })
        job = self.env["ai.callcenter.queue"].create({
            "partner_id": wa_customer.id, "channel_type": "whatsapp", "body": "help",
        })
        with patch.object(
            type(self.engine), "_handle_processing_failure",
            side_effect=RuntimeError("boom"),
        ), patch.object(
            type(self.env["ai.callcenter.whatsapp.api"]), "_request", return_value={},
        ) as mock_request:
            result = self.engine._fail_queue_job_with_handoff(job, "original error")

        self.assertEqual(result, False)
        mock_request.assert_called_once()
        conversation = self.env["ai.callcenter.conversation"].search(
            [("partner_id", "=", wa_customer.id)], limit=1
        )
        self.assertEqual(conversation.state, "escalated")
