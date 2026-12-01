# -*- coding: utf-8 -*-
"""Regression test, 2026-08-05 audit (H3): ai.callcenter.llm.provider.api_key and
ai.callcenter.webhook.secret are plaintext Char fields. Before this fix,
group_ai_callcenter_user (the regular, non-manager role) had perm_read=1 on both
models - any user with basic "view conversations" access could read() the real LLM
API key or webhook HMAC secret directly via RPC, bypassing the manager-gated menus
entirely. Now read access is manager + System Administrator only."""
from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestCredentialReadAccess(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.plain_ai_user = cls.env["res.users"].create({
            "name": "Plain AI Call Center User", "login": "plain_ai_cc_credential_test",
            "group_ids": [(6, 0, [cls.env.ref("kashyap_ai_callcenter.group_ai_callcenter_user").id])],
        })
        cls.manager_user = cls.env["res.users"].create({
            "name": "AI Call Center Manager", "login": "manager_ai_cc_credential_test",
            "group_ids": [(6, 0, [cls.env.ref("kashyap_ai_callcenter.group_ai_callcenter_manager").id])],
        })
        cls.provider = cls.env["ai.callcenter.llm.provider"].sudo().create({
            "name": "Credential Test Provider", "provider": "openai", "api_key": "sk-secret-value",
        })
        cls.webhook = cls.env["ai.callcenter.webhook"].sudo().create({
            "name": "Credential Test Webhook", "url": "https://example.com/hook",
            "secret": "webhook-secret-value",
        })

    def test_plain_user_cannot_read_llm_provider_api_key(self):
        with self.assertRaises(AccessError):
            self.env["ai.callcenter.llm.provider"].with_user(self.plain_ai_user).browse(
                self.provider.id
            ).read(["api_key"])

    def test_plain_user_cannot_read_webhook_secret(self):
        with self.assertRaises(AccessError):
            self.env["ai.callcenter.webhook"].with_user(self.plain_ai_user).browse(
                self.webhook.id
            ).read(["secret"])

    def test_manager_can_still_read_both(self):
        provider = self.env["ai.callcenter.llm.provider"].with_user(self.manager_user).browse(
            self.provider.id
        )
        self.assertEqual(provider.api_key, "sk-secret-value")
        webhook = self.env["ai.callcenter.webhook"].with_user(self.manager_user).browse(
            self.webhook.id
        )
        self.assertEqual(webhook.secret, "webhook-secret-value")
