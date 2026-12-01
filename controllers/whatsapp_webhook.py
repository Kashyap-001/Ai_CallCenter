# -*- coding: utf-8 -*-
import hashlib
import hmac
import json
import logging

from psycopg2.errors import IntegrityError

from odoo import http
from odoo.addons.kashyap_ai_callcenter.models.log_utils import log_controller_method
from odoo.http import request

_logger = logging.getLogger(__name__)


class AICallcenterWhatsappWebhook(http.Controller):

    @http.route(
        "/kashyap/ai_callcenter/whatsapp/webhook",
        type="http",
        auth="public",
        csrf=False,
        methods=["GET", "POST"],
    )
    @log_controller_method
    def whatsapp_webhook(self, **kwargs):
        if request.httprequest.method == "GET":
            return self._verify_webhook(kwargs)

        if not self._verify_signature(request.httprequest.data, request.httprequest.headers):
            _logger.warning("AI Call Center: WhatsApp webhook signature verification failed")
            return request.make_response("Invalid signature", status=403)

        try:
            payload = json.loads(request.httprequest.data.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            _logger.warning("AI Call Center: invalid WhatsApp webhook payload")
            return request.make_response("Invalid payload", status=400)

        self._process_webhook_payload(payload)
        return request.make_response("OK", status=200)

    @log_controller_method
    def _verify_signature(self, raw_body, headers):
        """Verify Meta's X-Hub-Signature-256 header (HMAC-SHA256 over the raw body,
        keyed by the app secret). Skips verification when no app secret is configured,
        to stay backward compatible with installs that predate this check."""
        icp = request.env["ir.config_parameter"].sudo()
        app_secret = (icp.get_param("kashyap_ai_callcenter.whatsapp_app_secret") or "").strip()
        if not app_secret:
            return True
        signature = headers.get("X-Hub-Signature-256", "")
        if not signature.startswith("sha256="):
            return False
        expected = hmac.new(app_secret.encode(), raw_body, hashlib.sha256).hexdigest()
        return hmac.compare_digest(signature[len("sha256="):], expected)

    @log_controller_method
    def _verify_webhook(self, params):
        mode = params.get("hub.mode")
        token = params.get("hub.verify_token")
        challenge = params.get("hub.challenge", "")
        cfg = request.env["ai.callcenter.whatsapp.api"].sudo()._get_config()
        # L4 fix, 2026-08-05 audit: hmac.compare_digest instead of == - closes a timing-
        # attack surface on the one-time setup handshake token (low practical risk given
        # it's a one-time value, but the fix is free).
        if mode == "subscribe" and token and hmac.compare_digest(
            token, cfg.get("verify_token") or ""
        ):
            return request.make_response(challenge, status=200)
        return request.make_response("Forbidden", status=403)

    @log_controller_method
    def _ai_whatsapp_enabled(self):
        icp = request.env["ir.config_parameter"].sudo()
        enabled = icp.get_param("kashyap_ai_callcenter.enabled", "False") in ("True", "1")
        whatsapp_enabled = icp.get_param("kashyap_ai_callcenter.whatsapp_enabled", "False") in ("True", "1")
        return enabled and whatsapp_enabled

    @log_controller_method
    def _process_webhook_payload(self, payload):
        if not self._ai_whatsapp_enabled():
            # Mirrors the Live Chat path (_kashyap_ai_should_handle_livechat), which already
            # checks this before enqueueing — avoids creating partners/queue jobs for a
            # feature that's currently switched off.
            return
        for entry in payload.get("entry", []):
            for change in entry.get("changes", []):
                value = change.get("value", {})
                for message in value.get("messages", []):
                    try:
                        self._process_one_message(message, value)
                    except Exception:
                        # L2 fix, 2026-08-05 audit: this loop used to have no try/except -
                        # one bad message (unexpected shape, a downstream ORM error, etc.)
                        # raised uncaught, aborting the rest of this webhook call's batch
                        # with an HTTP 500 and relying entirely on Meta's external retry to
                        # recover the OTHER messages in the same payload too, not just the
                        # one that failed.
                        _logger.exception(
                            "AI Call Center: failed to process one WhatsApp message in "
                            "this webhook batch, continuing with the rest"
                        )

    def _process_one_message(self, message, value):
        if message.get("type") != "text":
            # L1 fix, 2026-08-05 audit: previously silently continue'd with zero log - a
            # customer sending a photo/voice note/location got no response and nothing
            # recorded that it happened at all. A customer-facing "we only support text
            # right now" auto-reply was considered and deliberately left out of scope here
            # (a product decision, not a cleanup fix) - this just makes the drop visible.
            _logger.info(
                "AI Call Center: ignoring non-text WhatsApp message (type=%s) from %s",
                message.get("type"), message.get("from"),
            )
            return
        body = (message.get("text") or {}).get("body", "").strip()
        if not body:
            return
        wamid = message.get("id")
        if wamid and request.env["ai.callcenter.queue"].sudo().search_count(
            [("whatsapp_message_id", "=", wamid)]
        ):
            # Meta retries webhook delivery on timeout/non-200 - already queued.
            return
        phone = message.get("from")
        partner = self._find_or_create_partner(phone, value)
        self._enqueue_message(partner, body, wamid=wamid)

    @log_controller_method
    def _find_or_create_partner(self, phone, value):
        Partner = request.env["res.partner"].sudo()
        if not phone:
            return Partner.browse()

        contacts = value.get("contacts") or []
        contact_name = contacts[0].get("profile", {}).get("name") if contacts else None
        api = request.env["ai.callcenter.whatsapp.api"].sudo()
        normalized = api._api_phone(phone)
        # ilike is just an index-friendly prefilter (substring match) — a digit-substring
        # collision (e.g. missing country code) must never resolve to the wrong customer,
        # so require an exact match on the same normalized digits before accepting it.
        candidates = Partner.search([("phone", "ilike", normalized)]) if normalized else Partner.browse()
        partner = candidates.filtered(lambda p: api._api_phone(p.phone) == normalized)[:1]
        if partner:
            return partner

        vals = {"name": contact_name or phone, "phone": f"+{normalized}" if normalized else phone}
        return Partner.create(vals)

    @log_controller_method
    def _enqueue_message(self, partner, body, wamid=None):
        try:
            # M2 fix: the search_count pre-check above is just a fast path — a real
            # DB-level UNIQUE constraint on whatsapp_message_id (ai_queue.py) is what
            # actually closes the race between two concurrent webhook deliveries for the
            # same wamid. A savepoint keeps a constraint violation here from poisoning
            # the rest of this request's transaction (other messages in the same batch).
            with request.env.cr.savepoint():
                request.env["ai.callcenter.queue"].sudo().create(
                    {
                        "partner_id": partner.id if partner else False,
                        "channel_type": "whatsapp",
                        "body": body,
                        "whatsapp_message_id": wamid or False,
                        "company_id": request.env.company.id,
                    }
                )
        except IntegrityError:
            _logger.info(
                "AI Call Center: WhatsApp message %s already queued (race with a "
                "concurrent webhook delivery) - skipping duplicate", wamid,
            )
            return
        cron = request.env.ref("kashyap_ai_callcenter.ir_cron_ai_process_queue", raise_if_not_found=False)
        if cron:
            cron.sudo()._trigger()
