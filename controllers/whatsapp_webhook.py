# -*- coding: utf-8 -*-
import json
import logging

from odoo import http
from odoo.addons.pways_ai_callcenter.models.log_utils import log_controller_method
from odoo.http import request

_logger = logging.getLogger(__name__)


class AICallcenterWhatsappWebhook(http.Controller):

    @http.route(
        "/pways/ai_callcenter/whatsapp/webhook",
        type="http",
        auth="public",
        csrf=False,
        methods=["GET", "POST"],
    )
    @log_controller_method
    def whatsapp_webhook(self, **kwargs):
        if request.httprequest.method == "GET":
            return self._verify_webhook(kwargs)

        try:
            payload = json.loads(request.httprequest.data.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            _logger.warning("AI Call Center: invalid WhatsApp webhook payload")
            return request.make_response("Invalid payload", status=400)

        self._process_webhook_payload(payload)
        return request.make_response("OK", status=200)

    @log_controller_method
    def _verify_webhook(self, params):
        mode = params.get("hub.mode")
        token = params.get("hub.verify_token")
        challenge = params.get("hub.challenge", "")
        cfg = request.env["ai.callcenter.whatsapp.api"].sudo()._get_config()
        if mode == "subscribe" and token and token == cfg.get("verify_token"):
            return request.make_response(challenge, status=200)
        return request.make_response("Forbidden", status=403)

    @log_controller_method
    def _process_webhook_payload(self, payload):
        for entry in payload.get("entry", []):
            for change in entry.get("changes", []):
                value = change.get("value", {})
                for message in value.get("messages", []):
                    if message.get("type") != "text":
                        continue
                    body = (message.get("text") or {}).get("body", "").strip()
                    if not body:
                        continue
                    phone = message.get("from")
                    partner = self._find_or_create_partner(phone, value)
                    self._enqueue_message(partner, body)

    @log_controller_method
    def _find_or_create_partner(self, phone, value):
        Partner = request.env["res.partner"].sudo()
        if not phone:
            return Partner.browse()

        contacts = value.get("contacts") or []
        contact_name = contacts[0].get("profile", {}).get("name") if contacts else None
        api = request.env["ai.callcenter.whatsapp.api"].sudo()
        normalized = api._api_phone(phone)
        domain = [("phone", "ilike", normalized)]
        partner = Partner.search(domain, limit=1)
        if partner:
            return partner

        vals = {"name": contact_name or phone, "phone": f"+{normalized}" if normalized else phone}
        return Partner.create(vals)

    @log_controller_method
    def _enqueue_message(self, partner, body):
        request.env["ai.callcenter.queue"].sudo().create(
            {
                "partner_id": partner.id if partner else False,
                "channel_type": "whatsapp",
                "body": body,
            }
        )
        cron = request.env.ref("pways_ai_callcenter.ir_cron_ai_process_queue", raise_if_not_found=False)
        if cron:
            cron.sudo()._trigger()
