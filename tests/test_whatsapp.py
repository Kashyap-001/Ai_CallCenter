# -*- coding: utf-8 -*-
import hashlib
import hmac
import json
from unittest.mock import patch

from odoo import fields
from odoo.tests import HttpCase, TransactionCase, tagged


def _text_message_payload(phone, body, contact_name=None, wamid=None):
    message = {"type": "text", "from": phone, "text": {"body": body}}
    if wamid:
        message["id"] = wamid
    entry = {
        "changes": [{
            "value": {
                "messages": [message],
                "contacts": [{"profile": {"name": contact_name}}] if contact_name else [],
            }
        }]
    }
    return {"entry": [entry]}


@tagged("post_install", "-at_install")
class TestWhatsappWebhook(HttpCase):
    """Covers the public /pways/ai_callcenter/whatsapp/webhook route end to end."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        icp = cls.env["ir.config_parameter"].sudo()
        icp.set_param("pways_ai_callcenter.whatsapp_verify_token", "secret-verify-token")
        # Explicit, not ambient - this is a shared dev DB, don't rely on whatever these
        # happen to be set to from real testing elsewhere in the same DB.
        icp.set_param("pways_ai_callcenter.enabled", "True")
        icp.set_param("pways_ai_callcenter.whatsapp_enabled", "True")

    def _webhook_url(self):
        return "/pways/ai_callcenter/whatsapp/webhook"

    def test_verify_webhook_returns_challenge_when_token_matches(self):
        response = self.url_open(
            self._webhook_url()
            + "?hub.mode=subscribe&hub.verify_token=secret-verify-token&hub.challenge=12345"
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.text, "12345")

    def test_verify_webhook_rejects_wrong_token(self):
        response = self.url_open(
            self._webhook_url()
            + "?hub.mode=subscribe&hub.verify_token=wrong-token&hub.challenge=12345"
        )
        self.assertEqual(response.status_code, 403)

    def test_inbound_text_creates_partner_and_queue_job(self):
        payload = _text_message_payload("14155550100", "Hello, need help", contact_name="Jane Doe")
        response = self.url_open(
            self._webhook_url(),
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(response.status_code, 200)

        partner = self.env["res.partner"].sudo().search([("phone", "ilike", "14155550100")], limit=1)
        self.assertTrue(partner, "Webhook should create a partner from the WhatsApp phone number")
        self.assertEqual(partner.name, "Jane Doe")

        job = self.env["ai.callcenter.queue"].sudo().search([
            ("channel_type", "=", "whatsapp"),
            ("partner_id", "=", partner.id),
        ], limit=1)
        self.assertTrue(job, "Webhook should enqueue a job for the inbound message")
        self.assertEqual(job.body, "Hello, need help")

    def test_inbound_text_reuses_existing_partner_by_phone(self):
        existing = self.env["res.partner"].sudo().create({
            "name": "Existing Customer",
            "phone": "+14155550200",
        })
        payload = _text_message_payload("14155550200", "Second message")
        self.url_open(
            self._webhook_url(),
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )

        matches = self.env["res.partner"].sudo().search([("phone", "ilike", "14155550200")])
        self.assertEqual(len(matches), 1, "Should not create a duplicate partner for a known phone number")
        job = self.env["ai.callcenter.queue"].sudo().search([
            ("channel_type", "=", "whatsapp"),
            ("partner_id", "=", existing.id),
        ], limit=1)
        self.assertTrue(job)

    def test_non_text_message_is_ignored(self):
        before = self.env["ai.callcenter.queue"].sudo().search_count([("channel_type", "=", "whatsapp")])
        payload = {
            "entry": [{
                "changes": [{
                    "value": {
                        "messages": [{"type": "image", "from": "14155550300"}],
                    }
                }]
            }]
        }
        response = self.url_open(
            self._webhook_url(),
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(response.status_code, 200)
        after = self.env["ai.callcenter.queue"].sudo().search_count([("channel_type", "=", "whatsapp")])
        self.assertEqual(before, after, "Non-text messages should not enqueue a job")

    def test_invalid_json_payload_returns_400(self):
        response = self.url_open(
            self._webhook_url(),
            data=b"not json",
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(response.status_code, 400)

    def test_duplicate_wamid_is_not_enqueued_twice(self):
        payload = _text_message_payload("14155550500", "Retry me", wamid="wamid-123")
        body = json.dumps(payload).encode("utf-8")
        for _ in range(2):
            response = self.url_open(
                self._webhook_url(), data=body, headers={"Content-Type": "application/json"},
            )
            self.assertEqual(response.status_code, 200)
        count = self.env["ai.callcenter.queue"].sudo().search_count([
            ("whatsapp_message_id", "=", "wamid-123"),
        ])
        self.assertEqual(count, 1, "Meta's webhook retry must not create a second queue job")

    def test_signature_verification_rejects_bad_signature_when_secret_configured(self):
        icp = self.env["ir.config_parameter"].sudo()
        icp.set_param("pways_ai_callcenter.whatsapp_app_secret", "test-app-secret")
        self.addCleanup(icp.set_param, "pways_ai_callcenter.whatsapp_app_secret", "")
        payload = _text_message_payload("14155550600", "Should be rejected")
        response = self.url_open(
            self._webhook_url(),
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "X-Hub-Signature-256": "sha256=wrongsignature",
            },
        )
        self.assertEqual(response.status_code, 403)
        job = self.env["ai.callcenter.queue"].sudo().search([
            ("channel_type", "=", "whatsapp"), ("body", "=", "Should be rejected"),
        ], limit=1)
        self.assertFalse(job, "message must not be processed when the signature is invalid")

    def test_no_queue_job_when_ai_disabled(self):
        icp = self.env["ir.config_parameter"].sudo()
        icp.set_param("pways_ai_callcenter.enabled", "False")
        self.addCleanup(icp.set_param, "pways_ai_callcenter.enabled", "True")
        payload = _text_message_payload("14155550800", "Should not be queued - AI off")
        response = self.url_open(
            self._webhook_url(),
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(response.status_code, 200, "webhook must still 200 - just skip enqueueing")
        job = self.env["ai.callcenter.queue"].sudo().search([
            ("channel_type", "=", "whatsapp"), ("body", "=", "Should not be queued - AI off"),
        ], limit=1)
        self.assertFalse(job)

    def test_no_queue_job_when_whatsapp_channel_disabled(self):
        icp = self.env["ir.config_parameter"].sudo()
        icp.set_param("pways_ai_callcenter.whatsapp_enabled", "False")
        self.addCleanup(icp.set_param, "pways_ai_callcenter.whatsapp_enabled", "True")
        payload = _text_message_payload("14155550900", "Should not be queued - WA off")
        response = self.url_open(
            self._webhook_url(),
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(response.status_code, 200)
        job = self.env["ai.callcenter.queue"].sudo().search([
            ("channel_type", "=", "whatsapp"), ("body", "=", "Should not be queued - WA off"),
        ], limit=1)
        self.assertFalse(job)

    def test_signature_verification_accepts_correct_signature(self):
        icp = self.env["ir.config_parameter"].sudo()
        icp.set_param("pways_ai_callcenter.whatsapp_app_secret", "test-app-secret")
        self.addCleanup(icp.set_param, "pways_ai_callcenter.whatsapp_app_secret", "")
        payload = _text_message_payload("14155550700", "Should be accepted")
        body = json.dumps(payload).encode("utf-8")
        signature = "sha256=" + hmac.new(b"test-app-secret", body, hashlib.sha256).hexdigest()
        response = self.url_open(
            self._webhook_url(),
            data=body,
            headers={"Content-Type": "application/json", "X-Hub-Signature-256": signature},
        )
        self.assertEqual(response.status_code, 200)
        job = self.env["ai.callcenter.queue"].sudo().search([
            ("channel_type", "=", "whatsapp"), ("body", "=", "Should be accepted"),
        ], limit=1)
        self.assertTrue(job)


@tagged("post_install", "-at_install")
class TestWhatsappDelivery(TransactionCase):
    """Covers the 24h free-form window branching in _deliver_whatsapp_reply."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        icp = cls.env["ir.config_parameter"].sudo()
        icp.set_param("pways_ai_callcenter.whatsapp_enabled", "True")
        icp.set_param("pways_ai_callcenter.whatsapp_phone_number_id", "test-phone-id")
        icp.set_param("pways_ai_callcenter.whatsapp_access_token", "test-token")
        cls.partner = cls.env["res.partner"].create({"name": "WA Customer", "phone": "+14155550400"})
        cls.engine = cls.env["ai.callcenter.engine"]

    def _conversation(self, last_customer_message_at):
        return self.env["ai.callcenter.conversation"].sudo().create({
            "partner_id": self.partner.id,
            "channel_type": "whatsapp",
            "last_customer_message_at": last_customer_message_at,
        })

    def test_inside_window_sends_free_form_message(self):
        conversation = self._conversation(fields.Datetime.now())
        config = self.engine._get_config()
        with patch.object(
            type(self.env["ai.callcenter.whatsapp.api"]), "_request", return_value={}
        ) as mock_request:
            self.engine._deliver_whatsapp_reply(conversation, self.partner, "Hi there", config)
        mock_request.assert_called_once()
        payload = mock_request.call_args[0][0]
        self.assertEqual(payload["type"], "text")

    def test_outside_window_with_template_sends_template(self):
        self.env["ai.callcenter.whatsapp.template"].sudo().create({
            "name": "Test Re-engagement",
            "template_name": "reengage_customer",
            "language_code": "en",
            "is_reengagement_default": True,
        })
        old_timestamp = fields.Datetime.subtract(fields.Datetime.now(), hours=25)
        conversation = self._conversation(old_timestamp)
        config = self.engine._get_config()
        with patch.object(
            type(self.env["ai.callcenter.whatsapp.api"]), "_request", return_value={}
        ) as mock_request:
            self.engine._deliver_whatsapp_reply(conversation, self.partner, "Following up", config)
        mock_request.assert_called_once()
        payload = mock_request.call_args[0][0]
        self.assertEqual(payload["type"], "template")
        self.assertEqual(payload["template"]["name"], "reengage_customer")

    def test_outside_window_without_template_escalates_and_does_not_call_api(self):
        icp = self.env["ir.config_parameter"].sudo()
        icp.set_param("pways_ai_callcenter.whatsapp_reengagement_template", "")
        old_timestamp = fields.Datetime.subtract(fields.Datetime.now(), hours=25)
        conversation = self._conversation(old_timestamp)
        config = self.engine._get_config()
        with patch.object(
            type(self.env["ai.callcenter.whatsapp.api"]), "_request", return_value={}
        ) as mock_request:
            self.engine._deliver_whatsapp_reply(conversation, self.partner, "Following up", config)
        mock_request.assert_not_called()
        self.assertEqual(conversation.state, "escalated")
        escalation_msg = self.env["ai.callcenter.message"].search([
            ("conversation_id", "=", conversation.id),
            ("action_taken", "=", "escalate_no_template"),
        ], limit=1)
        self.assertTrue(escalation_msg)
