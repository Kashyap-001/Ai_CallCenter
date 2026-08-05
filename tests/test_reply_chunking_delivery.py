# -*- coding: utf-8 -*-
"""Regression test, 2026-08-05 audit (H4): _deliver_reply hardcoded
`chunks = [reply] if reply else []` - always a single chat bubble - even though the
"Send Long Replies in Parts" Settings toggle and a real, working _split_reply_chunks()
existed and were fully wired into the UI. Toggling the setting had zero effect. Now
_deliver_reply actually calls _split_reply_chunks() when reply_chunked is enabled."""
from odoo import Command
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestReplyChunkingDelivery(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.operator_user = cls.env.ref("base.user_admin")
        cls.livechat_channel = cls.env["im_livechat.channel"].create({
            "name": "Reply Chunking Test Channel",
            "user_ids": [(6, 0, [cls.operator_user.id])],
        })
        cls.bot_partner = cls.env["res.partner"].create({"name": "AI Bot Operator"})
        cls.customer = cls.env["res.partner"].create({"name": "Reply Chunking Customer"})
        cls.engine = cls.env["ai.callcenter.engine"].sudo()
        cls.conversation = cls.env["ai.callcenter.conversation"].sudo().create({
            "partner_id": cls.customer.id, "channel_type": "livechat",
        })
        # Long enough (>220 chars, multiple sentences) that _split_reply_chunks
        # produces more than one chunk via its sentence-bucketing path.
        cls.long_reply = (
            "Thanks for reaching out about your order. We currently offer standard "
            "shipping in three to five business days and express shipping in one to "
            "two business days for an extra fee. Returns are accepted within thirty "
            "days of delivery as long as the item is unused and in its original "
            "packaging. Let me know if you would like help starting a return."
        )

    def _create_discuss_channel(self):
        return self.env["discuss.channel"].create({
            "name": "Reply chunking session",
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

    def _posted_bodies(self, channel):
        messages = self.env["mail.message"].search([
            ("model", "=", "discuss.channel"), ("res_id", "=", channel.id),
        ], order="id asc")
        return [m.body for m in messages]

    def test_long_reply_splits_into_multiple_bubbles_when_enabled(self):
        channel = self._create_discuss_channel()
        config = {"reply_chunked": True, "reply_typewriter_enabled": False,
                   "livechat_typing_enabled": False, "quick_answer_enabled": False,
                   "reply_max_chars": 4000}
        self.engine._deliver_reply(
            self.conversation, self.customer, channel, "livechat", self.long_reply, config
        )
        bodies = self._posted_bodies(channel)
        self.assertGreater(len(bodies), 1)
        # No sentence content lost across the split (ignoring HTML paragraph wrapping).
        joined = " ".join(b.replace("<p>", "").replace("</p>", "").strip() for b in bodies)
        self.assertIn("standard shipping", joined)
        self.assertIn("thirty", joined)
        self.assertIn("starting a return", joined)

    def test_reply_stays_single_bubble_when_disabled(self):
        channel = self._create_discuss_channel()
        config = {"reply_chunked": False, "reply_typewriter_enabled": False,
                   "livechat_typing_enabled": False, "quick_answer_enabled": False,
                   "reply_max_chars": 4000}
        self.engine._deliver_reply(
            self.conversation, self.customer, channel, "livechat", self.long_reply, config
        )
        self.assertEqual(len(self._posted_bodies(channel)), 1)

    def test_short_reply_stays_single_bubble_even_when_enabled(self):
        channel = self._create_discuss_channel()
        config = {"reply_chunked": True, "reply_typewriter_enabled": False,
                   "livechat_typing_enabled": False, "quick_answer_enabled": False,
                   "reply_max_chars": 4000}
        self.engine._deliver_reply(
            self.conversation, self.customer, channel, "livechat", "Sure, happy to help!", config
        )
        self.assertEqual(len(self._posted_bodies(channel)), 1)
