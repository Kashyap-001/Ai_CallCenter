# -*- coding: utf-8 -*-
from unittest.mock import patch

from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestOutboundWebhook(TransactionCase):
    """8.4 Webhook outbound — narrow scope: fixed event set, HMAC signature, no retry queue."""

    def test_fire_calls_requests_post_for_matching_event(self):
        self.env["ai.callcenter.webhook"].sudo().create({
            "name": "Test hook", "url": "https://example.com/hook", "on_escalate": True,
        })
        with patch("odoo.addons.kashyap_ai_callcenter.models.webhook.requests.post") as mock_post:
            self.env["ai.callcenter.webhook"].sudo().fire("escalate", {"conversation_id": 1})
        mock_post.assert_called_once()
        self.assertEqual(mock_post.call_args[0][0], "https://example.com/hook")

    def test_fire_skips_webhooks_not_subscribed_to_event(self):
        self.env["ai.callcenter.webhook"].sudo().create({
            "name": "Resolve only hook", "url": "https://example.com/hook",
            "on_escalate": False, "on_resolve": True,
        })
        with patch("odoo.addons.kashyap_ai_callcenter.models.webhook.requests.post") as mock_post:
            self.env["ai.callcenter.webhook"].sudo().fire("escalate", {"conversation_id": 1})
        mock_post.assert_not_called()

    def test_fire_includes_signature_header_when_secret_set(self):
        self.env["ai.callcenter.webhook"].sudo().create({
            "name": "Signed hook", "url": "https://example.com/hook",
            "on_escalate": True, "secret": "shh",
        })
        with patch("odoo.addons.kashyap_ai_callcenter.models.webhook.requests.post") as mock_post:
            self.env["ai.callcenter.webhook"].sudo().fire("escalate", {"conversation_id": 1})
        headers = mock_post.call_args.kwargs["headers"]
        self.assertIn("X-Kashyap-Signature", headers)

    def test_fire_omits_signature_header_without_secret(self):
        self.env["ai.callcenter.webhook"].sudo().create({
            "name": "Unsigned hook", "url": "https://example.com/hook", "on_escalate": True,
        })
        with patch("odoo.addons.kashyap_ai_callcenter.models.webhook.requests.post") as mock_post:
            self.env["ai.callcenter.webhook"].sudo().fire("escalate", {"conversation_id": 1})
        headers = mock_post.call_args.kwargs["headers"]
        self.assertNotIn("X-Kashyap-Signature", headers)

    def test_delivery_failure_does_not_raise(self):
        self.env["ai.callcenter.webhook"].sudo().create({
            "name": "Broken hook", "url": "https://example.com/hook", "on_escalate": True,
        })
        with patch(
            "odoo.addons.kashyap_ai_callcenter.models.webhook.requests.post",
            side_effect=Exception("connection refused"),
        ):
            self.env["ai.callcenter.webhook"].sudo().fire("escalate", {"conversation_id": 1})  # must not raise

    def test_escalate_triggers_webhook(self):
        self.env["ai.callcenter.webhook"].sudo().create({
            "name": "Escalate hook", "url": "https://example.com/hook", "on_escalate": True,
        })
        partner = self.env["res.partner"].create({"name": "Webhook Test Customer"})
        conversation = self.env["ai.callcenter.conversation"].sudo().create({
            "partner_id": partner.id, "channel_type": "whatsapp",
        })
        with patch("odoo.addons.kashyap_ai_callcenter.models.webhook.requests.post") as mock_post:
            conversation.action_escalate()
        mock_post.assert_called_once()

    def test_ticket_created_triggers_webhook_only_for_ai_generated(self):
        self.env["ai.callcenter.webhook"].sudo().create({
            "name": "Ticket hook", "url": "https://example.com/hook", "on_ticket_created": True,
        })
        stage = self.env["ai.callcenter.support.stage"].create({"name": "Open"})
        with patch("odoo.addons.kashyap_ai_callcenter.models.webhook.requests.post") as mock_post:
            self.env["ai.callcenter.support.ticket"].sudo().create({
                "name": "Manual ticket", "stage_id": stage.id, "ai_generated": False,
            })
            mock_post.assert_not_called()
            self.env["ai.callcenter.support.ticket"].sudo().create({
                "name": "AI ticket", "stage_id": stage.id, "ai_generated": True,
            })
            mock_post.assert_called_once()

    def test_lead_created_triggers_webhook_only_for_ai_generated(self):
        self.env["ai.callcenter.webhook"].sudo().create({
            "name": "Lead hook", "url": "https://example.com/hook", "on_lead_created": True,
        })
        with patch("odoo.addons.kashyap_ai_callcenter.models.webhook.requests.post") as mock_post:
            self.env["crm.lead"].sudo().create({"name": "Manual lead", "ai_generated": False})
            mock_post.assert_not_called()
            self.env["crm.lead"].sudo().create({"name": "AI lead", "ai_generated": True})
            mock_post.assert_called_once()
