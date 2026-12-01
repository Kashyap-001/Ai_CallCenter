# -*- coding: utf-8 -*-
"""Regression test, 2026-08-05 audit (M1): a queue.create() failure inside
_kashyap_ai_maybe_reply used to be swallowed entirely by message_post()'s outer
log-only except - the customer's message was silently lost with no failure-log
entry and no visible signal. Now it's caught close to the source, logged, and the
customer gets the same "having trouble" handoff message used elsewhere."""
from unittest.mock import patch

from odoo import Command
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestQueueCreateFailure(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        icp = cls.env["ir.config_parameter"].sudo()
        icp.set_param("kashyap_ai_callcenter.enabled", "True")
        cls.operator_user = cls.env.ref("base.user_admin")
        cls.livechat_channel = cls.env["im_livechat.channel"].create({
            "name": "Queue Failure Test Channel",
            "user_ids": [(6, 0, [cls.operator_user.id])],
        })
        cls.bot_partner = cls.env["res.partner"].create({"name": "AI Bot Operator"})
        cls.customer = cls.env["res.partner"].create({"name": "Queue Failure Customer"})

    def _create_discuss_channel(self):
        return self.env["discuss.channel"].create({
            "name": "Queue failure session",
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

    def test_create_failure_is_logged_and_customer_gets_a_handoff_message(self):
        channel = self._create_discuss_channel()
        with patch.object(
            type(self.env["ai.callcenter.queue"]), "create",
            side_effect=Exception("simulated DB failure"),
        ):
            # Must not raise - message_post()'s own outer except would already catch
            # this, but the point is the failure is now handled close to the source.
            channel.message_post(
                body="Hello, are you there?", message_type="comment",
                author_id=self.customer.id,
            )

        failure = self.env["ai.callcenter.failure.log"].sudo().search([
            ("failure_type", "=", "queue_failure"),
            ("channel_id", "=", channel.id),
        ], limit=1)
        self.assertTrue(failure, "expected a failure-log entry instead of silent loss")
        self.assertIn("having trouble", failure.handoff_message)

        posted = self.env["mail.message"].search([
            ("model", "=", "discuss.channel"), ("res_id", "=", channel.id),
        ], order="id desc", limit=1)
        self.assertIn("having trouble", posted.body)

        # No queue job exists at all - the create() itself failed, confirming this
        # is genuinely the "lost before it was ever queued" scenario, not a normal
        # processing failure (which test_failure_handoff.py already covers).
        self.assertFalse(
            self.env["ai.callcenter.queue"].sudo().search([("channel_id", "=", channel.id)])
        )
