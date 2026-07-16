# -*- coding: utf-8 -*-
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestMenuSecurity(TransactionCase):
    """Real bug found live: functional menus (Conversations, Message Queue, AI
    Quotations, AI Tickets, Test Wizard) had zero group restriction - visible to
    every internal user regardless of AI Call Center group membership."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.plain_user = cls.env["res.users"].create({
            "name": "Plain Employee", "login": "plain_employee_menu_test",
            "groups_id": [(6, 0, [cls.env.ref("base.group_user").id])],
        })

    def _visible_menu_names(self, user):
        Menu = self.env["ir.ui.menu"].with_user(user)
        root = self.env.ref("pways_ai_callcenter.menu_ai_callcenter_root")
        menus = Menu.search([("id", "child_of", root.id)])
        return set(menus.mapped("name"))

    def test_plain_internal_user_sees_no_ai_callcenter_menus(self):
        names = self._visible_menu_names(self.plain_user)
        self.assertEqual(names, set())

    def test_ai_callcenter_user_sees_functional_but_not_config_or_test_wizard(self):
        self.plain_user.groups_id = [
            (4, self.env.ref("pways_ai_callcenter.group_ai_callcenter_user").id)
        ]
        names = self._visible_menu_names(self.plain_user)
        self.assertIn("AI Call Center", names)
        self.assertIn("Conversations", names)
        self.assertIn("Message Queue", names)
        self.assertIn("AI Quotations", names)
        self.assertIn("AI Tickets", names)
        self.assertIn("Support Tickets", names)
        self.assertNotIn("Test the AI Agent", names, "manager-only, costs real LLM API calls")
        self.assertNotIn("Configuration", names)
        self.assertNotIn("Failure Logs", names)

    def test_ai_callcenter_manager_sees_everything(self):
        self.plain_user.groups_id = [
            (4, self.env.ref("pways_ai_callcenter.group_ai_callcenter_manager").id)
        ]
        names = self._visible_menu_names(self.plain_user)
        self.assertIn("Test the AI Agent", names)
        self.assertIn("Configuration", names)
        self.assertIn("Failure Logs", names)
