# -*- coding: utf-8 -*-
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestLlmProvider(TransactionCase):

    def setUp(self):
        super().setUp()
        # Isolate from this shared dev DB's own real active provider (e.g. "Default
        # (migrated from Settings)") - otherwise creating a test provider with
        # is_active=True immediately violates the single-active-per-company constraint.
        # Writing False on everything can never itself violate that constraint.
        self.env["ai.callcenter.llm.provider"].sudo().search(
            [("company_id", "=", self.env.company.id)]
        ).write({"is_active": False})

    def test_activating_provider_b_deactivates_provider_a(self):
        Provider = self.env["ai.callcenter.llm.provider"].sudo()
        provider_a = Provider.create({
            "name": "Provider A", "provider": "anthropic", "api_key": "key-a", "is_active": True,
        })
        self.assertTrue(provider_a.is_active)

        provider_b = Provider.create({
            "name": "Provider B", "provider": "openai", "api_key": "key-b", "is_active": True,
        })
        provider_a.invalidate_recordset()
        self.assertFalse(provider_a.is_active)
        self.assertTrue(provider_b.is_active)

        icp = self.env["ir.config_parameter"].sudo()
        self.assertEqual(
            icp.get_param("kashyap_ai_callcenter.active_llm_provider_id"), str(provider_b.id)
        )

    def test_activating_via_action_set_active_deactivates_sibling(self):
        Provider = self.env["ai.callcenter.llm.provider"].sudo()
        provider_a = Provider.create({
            "name": "Provider A", "provider": "anthropic", "api_key": "key-a", "is_active": True,
        })
        provider_b = Provider.create({
            "name": "Provider B", "provider": "openai", "api_key": "key-b", "is_active": False,
        })
        provider_b.action_set_active()
        provider_a.invalidate_recordset()
        self.assertFalse(provider_a.is_active)
        self.assertTrue(provider_b.is_active)

    def test_get_active_provider_returns_the_active_one(self):
        Provider = self.env["ai.callcenter.llm.provider"].sudo()
        Provider.create({
            "name": "Provider A", "provider": "anthropic", "api_key": "key-a", "is_active": True,
        })
        provider_b = Provider.create({
            "name": "Provider B", "provider": "openai", "api_key": "key-b", "is_active": True,
        })
        active = Provider.get_active_provider(company_id=self.env.company.id)
        self.assertEqual(active, provider_b)

    def test_migrate_legacy_config_reads_old_keys(self):
        """The migration is a no-op once any provider record exists - isolate from this
        shared dev DB's own real providers for the duration of this test only
        (TransactionCase rolls back automatically, no manual restore needed)."""
        Provider = self.env["ai.callcenter.llm.provider"].sudo()
        Provider.with_context(active_test=False).search([]).unlink()

        icp = self.env["ir.config_parameter"].sudo()
        icp.set_param("kashyap_ai_callcenter.provider", "openai")
        icp.set_param("kashyap_ai_callcenter.api_key", "legacy-test-key")
        icp.set_param("kashyap_ai_callcenter.model", "gpt-4.1-legacy")
        icp.set_param("kashyap_ai_callcenter.api_endpoint", "https://legacy.example/v1")

        Provider._migrate_legacy_config()

        migrated = Provider.search([], limit=1)
        self.assertTrue(migrated)
        self.assertEqual(migrated.provider, "openai")
        self.assertEqual(migrated.api_key, "legacy-test-key")
        self.assertEqual(migrated.model, "gpt-4.1-legacy")
        self.assertEqual(migrated.api_endpoint, "https://legacy.example/v1")
        self.assertTrue(migrated.is_active)

    def test_migrate_legacy_config_is_noop_when_a_provider_already_exists(self):
        Provider = self.env["ai.callcenter.llm.provider"].sudo()
        Provider.create({"name": "Existing Provider", "provider": "anthropic", "is_active": True})
        count_before = Provider.search_count([])
        Provider._migrate_legacy_config()
        self.assertEqual(Provider.search_count([]), count_before)
