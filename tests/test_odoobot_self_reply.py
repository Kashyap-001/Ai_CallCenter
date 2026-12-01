# -*- coding: utf-8 -*-
from odoo import Command
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestOdooBotSelfReply(TransactionCase):
    """Real bug found live 2026-08-06: a customer got 2 AI replies for 1 message in
    the demo recording. Root cause: OdooBot's res.users record (id 1, __system__) is
    permanently active=False, so plain `partner.user_ids` (which respects Odoo's
    default active_test) came back empty for OdooBot even though it IS an internal
    user - defeating every `.user_ids`-based "skip internal/bot authors" guard in
    discuss_channel.py. The abandonment-recovery cron posts its re-engagement nudge
    via a bare `channel_id.message_post(...)` with no explicit author_id, which
    defaults to the cron's own env.user - OdooBot during cron execution. That message
    was then misidentified as real customer input, enqueued, and the AI replied to
    its own message."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        icp = cls.env["ir.config_parameter"].sudo()
        icp.set_param("kashyap_ai_callcenter.enabled", "True")

        cls.operator_user = cls.env.ref("base.user_admin")
        cls.livechat_channel = cls.env["im_livechat.channel"].create({
            "name": "AI Test Live Chat",
            "user_ids": [(6, 0, [cls.operator_user.id])],
        })
        cls.bot_partner = cls.env["res.partner"].create({"name": "AI Bot Operator"})
        cls.customer = cls.env["res.partner"].create({"name": "Test Visitor"})
        cls.channel = cls.env["discuss.channel"].create({
            "name": "Visitor session",
            "channel_type": "livechat",
            "livechat_channel_id": cls.livechat_channel.id,
            "livechat_operator_id": cls.bot_partner.id,
            "ai_cc_active": True,
            "channel_member_ids": [
                Command.create({
                    "partner_id": cls.bot_partner.id,
                    "livechat_member_type": "bot",
                }),
                Command.create({
                    "partner_id": cls.customer.id,
                    "livechat_member_type": "visitor",
                }),
            ],
        })

    def test_odoobot_message_is_not_enqueued_as_customer_input(self):
        """The exact real-world trigger: a re-engagement nudge posted with no
        explicit author_id (defaults to OdooBot) must never be treated as a genuine
        customer message."""
        Queue = self.env["ai.callcenter.queue"].sudo()
        before = Queue.search_count([("channel_id", "=", self.channel.id)])

        self.channel.sudo().message_post(
            body="Are you still there? Let me know if you need anything else!",
            message_type="comment",
            subtype_xmlid="mail.mt_comment",
        )

        after = Queue.search_count([("channel_id", "=", self.channel.id)])
        self.assertEqual(before, after, "OdooBot's own message must not be enqueued as customer input")

    def test_partner_is_internal_ignores_inactive_users(self):
        """Direct unit check of the new helper against the real OdooBot partner."""
        odoobot = self.env.ref("base.partner_root")
        self.assertFalse(odoobot.user_ids, "sanity check: OdooBot's linked user is inactive")
        self.assertTrue(self.channel._kashyap_ai_partner_is_internal(odoobot))

    def test_real_customer_partner_still_resolves_correctly(self):
        """The fix must not break normal customer message handling."""
        self.assertFalse(self.channel._kashyap_ai_partner_is_internal(self.customer))

    def test_guest_email_matching_an_internal_partner_does_not_get_linked(self):
        """LOW finding, 2026-08-10 audit: a livechat guest supplying an email that
        happens to match an existing INTERNAL partner's address (e.g. a customer who
        knows a staff member's email) used to get that internal partner linked as the
        conversation's customer instead of a fresh guest partner being created."""
        internal_partner = self.env.ref("base.user_admin").partner_id
        internal_partner.email = "staff@example.com"
        guest = self.env["mail.guest"].sudo().create({
            "name": "Curious Visitor", "email": "staff@example.com",
        })
        message = self.env["mail.message"].sudo().create({
            "model": "discuss.channel", "res_id": self.channel.id,
            "message_type": "comment", "body": "hi", "author_guest_id": guest.id,
        })
        resolved = self.channel._kashyap_ai_resolve_customer_partner(message)
        self.assertNotEqual(resolved, internal_partner)
        self.assertEqual(resolved.name, "Curious Visitor")
