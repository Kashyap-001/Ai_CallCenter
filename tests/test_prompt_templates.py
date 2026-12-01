# -*- coding: utf-8 -*-
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestPromptTemplates(TransactionCase):
    """In-app system prompt template picker (2.8)."""

    def test_apply_retail_template_overwrites_prompt(self):
        settings = self.env["res.config.settings"].create({
            "ai_cc_prompt_template_choice": "retail",
            "ai_cc_system_prompt": "old custom prompt",
        })
        settings.action_apply_prompt_template()
        self.assertIn("retail customer service", settings.ai_cc_system_prompt)

    def test_apply_support_template_overwrites_prompt(self):
        settings = self.env["res.config.settings"].create({
            "ai_cc_prompt_template_choice": "support",
        })
        settings.action_apply_prompt_template()
        self.assertIn("technical support", settings.ai_cc_system_prompt.lower())

    def test_apply_generic_template_matches_default(self):
        from odoo.addons.kashyap_ai_callcenter.models.res_config_settings import (
            DEFAULT_SYSTEM_PROMPT,
        )
        settings = self.env["res.config.settings"].create({
            "ai_cc_prompt_template_choice": "generic",
        })
        settings.action_apply_prompt_template()
        self.assertEqual(settings.ai_cc_system_prompt, DEFAULT_SYSTEM_PROMPT)
