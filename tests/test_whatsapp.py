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
    """Covers the public /kashyap/ai_callcenter/whatsapp/webhook route end to end."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        icp = cls.env["ir.config_parameter"].sudo()
        icp.set_param("kashyap_ai_callcenter.whatsapp_verify_token", "secret-verify-token")
        # Explicit, not ambient - this is a shared dev DB, don't rely on whatever these
        # happen to be set to from real testing elsewhere in the same DB.
        icp.set_param("kashyap_ai_callcenter.enabled", "True")
        icp.set_param("kashyap_ai_callcenter.whatsapp_enabled", "True")

    def _webhook_url(self):
        return "/kashyap/ai_callcenter/whatsapp/webhook"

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
        # L1 fix, 2026-08-05 audit: previously silently continue'd with zero log - now
        # logged for visibility. Mocking the logger directly rather than assertLogs -
        # HttpCase dispatches url_open()'s request through a real HTTP round-trip, and
        # assertLogs did not reliably capture records from that path in this environment
        # (same class of surprise already hit once tonight with a different test).
        with patch(
            "odoo.addons.kashyap_ai_callcenter.controllers.whatsapp_webhook._logger"
        ) as mock_logger:
            response = self.url_open(
                self._webhook_url(),
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
            )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(mock_logger.info.called)
        self.assertIn("ignoring non-text", mock_logger.info.call_args.args[0])
        after = self.env["ai.callcenter.queue"].sudo().search_count([("channel_type", "=", "whatsapp")])
        self.assertEqual(before, after, "Non-text messages should not enqueue a job")

    def test_one_bad_message_does_not_abort_the_rest_of_the_batch(self):
        """Regression test, 2026-08-05 audit (L2): the per-message loop had no
        try/except - one message raising mid-processing used to abort the rest of that
        webhook call's batch entirely. Forces a real exception on the first of two
        messages (via a mock, since the real parsing code is already defensive enough
        that no naturally-malformed payload raises) and confirms the second, unrelated
        message still gets enqueued."""
        from odoo.addons.kashyap_ai_callcenter.controllers.whatsapp_webhook import (
            AICallcenterWhatsappWebhook,
        )
        before = self.env["ai.callcenter.queue"].sudo().search_count([("channel_type", "=", "whatsapp")])
        payload = {
            "entry": [{
                "changes": [{
                    "value": {
                        "messages": [
                            {"type": "text", "text": {"body": "First"}, "from": "14155550302"},
                            {"type": "text", "text": {"body": "Second"}, "from": "14155550303"},
                        ],
                    }
                }]
            }]
        }
        real_find_or_create = AICallcenterWhatsappWebhook._find_or_create_partner

        def _raise_once_then_real(self, phone, value):
            if phone == "14155550302":
                raise RuntimeError("simulated failure on the first message")
            return real_find_or_create(self, phone, value)

        with patch.object(
            AICallcenterWhatsappWebhook, "_find_or_create_partner", _raise_once_then_real,
        ):
            response = self.url_open(
                self._webhook_url(),
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
            )
        self.assertEqual(response.status_code, 200)
        after = self.env["ai.callcenter.queue"].sudo().search_count([("channel_type", "=", "whatsapp")])
        self.assertEqual(after, before + 1, "the second message must still be enqueued")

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
        icp.set_param("kashyap_ai_callcenter.whatsapp_app_secret", "test-app-secret")
        self.addCleanup(icp.set_param, "kashyap_ai_callcenter.whatsapp_app_secret", "")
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
        icp.set_param("kashyap_ai_callcenter.enabled", "False")
        self.addCleanup(icp.set_param, "kashyap_ai_callcenter.enabled", "True")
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
        icp.set_param("kashyap_ai_callcenter.whatsapp_enabled", "False")
        self.addCleanup(icp.set_param, "kashyap_ai_callcenter.whatsapp_enabled", "True")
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
        icp.set_param("kashyap_ai_callcenter.whatsapp_app_secret", "test-app-secret")
        self.addCleanup(icp.set_param, "kashyap_ai_callcenter.whatsapp_app_secret", "")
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
        icp.set_param("kashyap_ai_callcenter.whatsapp_enabled", "True")
        icp.set_param("kashyap_ai_callcenter.whatsapp_phone_number_id", "test-phone-id")
        icp.set_param("kashyap_ai_callcenter.whatsapp_access_token", "test-token")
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
        icp.set_param("kashyap_ai_callcenter.whatsapp_reengagement_template", "")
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


@tagged("post_install", "-at_install")
class TestFollowupReminderWhatsappWindow(TransactionCase):
    """Real bug, 2026-08-10 audit (H3): every proactive follow-up cron (stale leads/
    tickets/quotes, abandonment recovery) called _deliver_whatsapp_message directly with
    no 24h-window check - a reminder sent 3+ days after order/ticket creation is always
    outside the window, so Meta's API rejects it and the failure silently turns into an
    unconditional force-escalate with zero message reaching the customer, while the
    caller still reported success. _send_followup_reminder now branches on the window
    the same way _deliver_whatsapp_reply already did, and correctly returns False on a
    real delivery failure instead of always True."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        icp = cls.env["ir.config_parameter"].sudo()
        icp.set_param("kashyap_ai_callcenter.whatsapp_enabled", "True")
        icp.set_param("kashyap_ai_callcenter.whatsapp_phone_number_id", "test-phone-id")
        icp.set_param("kashyap_ai_callcenter.whatsapp_access_token", "test-token")
        cls.partner = cls.env["res.partner"].create({"name": "Followup WA Customer", "phone": "+14155550500"})
        cls.engine = cls.env["ai.callcenter.engine"]

    def _conversation(self, last_customer_message_at):
        return self.env["ai.callcenter.conversation"].sudo().create({
            "partner_id": self.partner.id,
            "channel_type": "whatsapp",
            "last_customer_message_at": last_customer_message_at,
        })

    def test_inside_window_sends_free_form_reminder(self):
        conversation = self._conversation(fields.Datetime.now())
        with patch.object(
            type(self.env["ai.callcenter.whatsapp.api"]), "_request", return_value={}
        ) as mock_request:
            result = self.engine._send_followup_reminder(conversation, "Following up on your order")
        self.assertTrue(result)
        mock_request.assert_called_once()
        self.assertEqual(mock_request.call_args[0][0]["type"], "text")

    def test_outside_window_uses_reengagement_template_not_a_raw_send(self):
        self.env["ai.callcenter.whatsapp.template"].sudo().create({
            "name": "Test Re-engagement", "template_name": "reengage_customer",
            "language_code": "en", "is_reengagement_default": True,
        })
        old_timestamp = fields.Datetime.subtract(fields.Datetime.now(), days=3)
        conversation = self._conversation(old_timestamp)
        with patch.object(
            type(self.env["ai.callcenter.whatsapp.api"]), "_request", return_value={}
        ) as mock_request:
            result = self.engine._send_followup_reminder(conversation, "Following up on your order")
        self.assertTrue(result)
        mock_request.assert_called_once()
        self.assertEqual(mock_request.call_args[0][0]["type"], "template")

    def test_outside_window_without_template_does_not_falsely_report_success(self):
        icp = self.env["ir.config_parameter"].sudo()
        icp.set_param("kashyap_ai_callcenter.whatsapp_reengagement_template", "")
        old_timestamp = fields.Datetime.subtract(fields.Datetime.now(), days=3)
        conversation = self._conversation(old_timestamp)
        with patch.object(
            type(self.env["ai.callcenter.whatsapp.api"]), "_request", return_value={}
        ) as mock_request:
            result = self.engine._send_followup_reminder(conversation, "Following up on your order")
        # Real bug: this used to return True unconditionally even when delivery failed
        # and the conversation got force-escalated with no message ever sent.
        self.assertFalse(result)
        mock_request.assert_not_called()
        self.assertEqual(conversation.state, "escalated")
        no_followup_message = self.env["ai.callcenter.message"].search([
            ("conversation_id", "=", conversation.id), ("action_taken", "=", "followup_reminder"),
        ])
        self.assertFalse(no_followup_message)


@tagged("post_install", "-at_install")
class TestWhatsappWamidUniqueConstraint(TransactionCase):
    """Regression test, 2026-08-05 audit (M2): the webhook's dedup check
    (search_count then create) was check-then-create, not atomic - two concurrent
    webhook deliveries for the same wamid could both pass the check before either
    finished creating its job. This tests the actual defense: a real DB-level
    UNIQUE constraint on whatsapp_message_id, which closes the race regardless of
    timing (the controller's search_count is just a fast path on top of this)."""

    def test_duplicate_wamid_raises_at_the_database_level(self):
        Queue = self.env["ai.callcenter.queue"].sudo()
        Queue.create({"channel_type": "whatsapp", "body": "first", "whatsapp_message_id": "wamid-race-1"})
        from psycopg2.errors import UniqueViolation
        with self.assertRaises(UniqueViolation), self.env.cr.savepoint():
            Queue.create({"channel_type": "whatsapp", "body": "second", "whatsapp_message_id": "wamid-race-1"})
        # Confirm the first job is untouched and there's still exactly one.
        self.assertEqual(
            Queue.search_count([("whatsapp_message_id", "=", "wamid-race-1")]), 1
        )

    def test_blank_wamid_never_collides_livechat_jobs_unaffected(self):
        """Postgres UNIQUE allows multiple NULLs - livechat-originated jobs (which never
        set whatsapp_message_id) must never be blocked by this constraint."""
        Queue = self.env["ai.callcenter.queue"].sudo()
        Queue.create({"channel_type": "livechat", "body": "first"})
        Queue.create({"channel_type": "livechat", "body": "second"})  # must not raise
        self.assertEqual(
            Queue.search_count([("channel_type", "=", "livechat"), ("body", "in", ["first", "second"])]), 2
        )


@tagged("post_install", "-at_install")
class TestWhatsappEscalationNoPhoneDoesNotRecurse(TransactionCase):
    """Real bug found live 2026-08-05 (while debugging an unrelated test): escalating
    a WhatsApp conversation whose partner has no phone number recursed infinitely.
    action_escalate()'s WhatsApp branch calls _deliver_whatsapp_message() to notify
    the customer; on failure (no phone, or a send error) that method used to call
    conversation.action_escalate() again - before the caller's own
    rec.write({"state": "escalated"}) ever ran, so the state != "escalated" guard at
    the top of action_escalate() never broke the loop. Crashed with RecursionError
    for any WhatsApp conversation escalating with a phone-less partner."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.partner_no_phone = cls.env["res.partner"].create({"name": "No Phone WA Customer"})
        cls.engine = cls.env["ai.callcenter.engine"].sudo()

    def _conversation(self):
        return self.env["ai.callcenter.conversation"].sudo().create({
            "partner_id": self.partner_no_phone.id,
            "channel_type": "whatsapp",
            "last_customer_message_at": fields.Datetime.now(),
        })

    def test_escalating_a_phoneless_whatsapp_partner_does_not_recurse(self):
        conversation = self._conversation()
        # Must not raise RecursionError - this is the actual regression being guarded.
        conversation.action_escalate()
        self.assertEqual(conversation.state, "escalated")

    def test_send_failure_during_escalation_also_does_not_recurse(self):
        """Same reentrancy risk on the other failure path inside
        _deliver_whatsapp_message - a phone exists but the send itself raises."""
        partner = self.env["res.partner"].create({
            "name": "Send Failure WA Customer", "phone": "+14155550999",
        })
        conversation = self.env["ai.callcenter.conversation"].sudo().create({
            "partner_id": partner.id, "channel_type": "whatsapp",
            "last_customer_message_at": fields.Datetime.now(),
        })
        with patch.object(
            type(self.env["ai.callcenter.whatsapp.api"]), "_request",
            side_effect=Exception("simulated send failure"),
        ):
            conversation.action_escalate()
        self.assertEqual(conversation.state, "escalated")
