# -*- coding: utf-8 -*-
from datetime import timedelta

from odoo import fields
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestWhatsappTemplateLibrary(TransactionCase):
    """5.3 WhatsApp template library — replaces the single hardcoded field."""

    def test_only_one_reengagement_default_per_company(self):
        Template = self.env["ai.callcenter.whatsapp.template"].sudo()
        first = Template.create({
            "name": "A", "template_name": "tpl_a", "language_code": "en",
            "is_reengagement_default": True,
        })
        second = Template.create({
            "name": "B", "template_name": "tpl_b", "language_code": "en",
            "is_reengagement_default": True,
        })
        self.assertFalse(first.is_reengagement_default)
        self.assertTrue(second.is_reengagement_default)

    def test_get_reengagement_template_returns_default(self):
        Template = self.env["ai.callcenter.whatsapp.template"].sudo()
        Template.create({
            "name": "Not default", "template_name": "tpl_x", "language_code": "en",
        })
        default = Template.create({
            "name": "Default", "template_name": "tpl_y", "language_code": "es",
            "is_reengagement_default": True,
        })
        result = Template.get_reengagement_template()
        self.assertEqual(result, default)

    def test_get_reengagement_template_none_configured(self):
        Template = self.env["ai.callcenter.whatsapp.template"].sudo()
        self.assertFalse(Template.get_reengagement_template())

    def test_duplicate_name_language_rejected(self):
        from psycopg2.errors import UniqueViolation
        from odoo.tools import mute_logger

        Template = self.env["ai.callcenter.whatsapp.template"].sudo()
        Template.create({"name": "A", "template_name": "dup", "language_code": "en"})
        with self.assertRaises(Exception), mute_logger("odoo.sql_db"):
            Template.create({"name": "B", "template_name": "dup", "language_code": "en"})

    def test_migration_creates_template_from_legacy_field(self):
        icp = self.env["ir.config_parameter"].sudo()
        icp.set_param("kashyap_ai_callcenter.whatsapp_reengagement_template", "legacy_tpl")
        Template = self.env["ai.callcenter.whatsapp.template"].sudo()
        Template._migrate_legacy_reengagement_template()
        migrated = Template.search([("template_name", "=", "legacy_tpl")])
        self.assertTrue(migrated)
        self.assertTrue(migrated.is_reengagement_default)

    def test_migration_skips_when_templates_already_exist(self):
        Template = self.env["ai.callcenter.whatsapp.template"].sudo()
        Template.create({"name": "Existing", "template_name": "existing_tpl", "language_code": "en"})
        icp = self.env["ir.config_parameter"].sudo()
        icp.set_param("kashyap_ai_callcenter.whatsapp_reengagement_template", "legacy_tpl")
        Template._migrate_legacy_reengagement_template()
        self.assertFalse(Template.search([("template_name", "=", "legacy_tpl")]))


@tagged("post_install", "-at_install")
class TestWhatsappWindowDashboard(TransactionCase):
    """5.5 24h WhatsApp window dashboard — surfaces hours remaining."""

    def _conversation(self, channel_type, last_customer_message_at):
        partner = self.env["res.partner"].create({"name": "Window Test Customer"})
        return self.env["ai.callcenter.conversation"].sudo().create({
            "partner_id": partner.id,
            "channel_type": channel_type,
            "last_customer_message_at": last_customer_message_at,
        })

    def test_fresh_whatsapp_message_shows_close_to_24_hours(self):
        conversation = self._conversation("whatsapp", fields.Datetime.now())
        self.assertAlmostEqual(conversation.whatsapp_window_hours_left, 24.0, delta=0.1)

    def test_old_whatsapp_message_shows_reduced_hours(self):
        old_timestamp = fields.Datetime.now() - timedelta(hours=20)
        conversation = self._conversation("whatsapp", old_timestamp)
        self.assertAlmostEqual(conversation.whatsapp_window_hours_left, 4.0, delta=0.1)

    def test_expired_window_clamps_to_zero_not_negative(self):
        old_timestamp = fields.Datetime.now() - timedelta(hours=30)
        conversation = self._conversation("whatsapp", old_timestamp)
        self.assertEqual(conversation.whatsapp_window_hours_left, 0.0)

    def test_livechat_conversation_always_zero(self):
        conversation = self._conversation("livechat", fields.Datetime.now())
        self.assertEqual(conversation.whatsapp_window_hours_left, 0.0)

    def test_no_message_yet_zero(self):
        conversation = self._conversation("whatsapp", False)
        self.assertEqual(conversation.whatsapp_window_hours_left, 0.0)
