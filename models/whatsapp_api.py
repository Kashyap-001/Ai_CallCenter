# -*- coding: utf-8 -*-
import json
import logging
import re
import urllib.error
import urllib.request

from odoo import _, api, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)


class AICallcenterWhatsappApi(models.AbstractModel):
    _name = "ai.callcenter.whatsapp.api"
    _description = "AI Call Center WhatsApp Cloud API Client"

    @api.model
    def _get_config(self):
        icp = self.env["ir.config_parameter"].sudo()
        return {
            "enabled": icp.get_param("kashyap_ai_callcenter.whatsapp_enabled", "False") == "True",
            "api_url": icp.get_param(
                "kashyap_ai_callcenter.whatsapp_api_url",
                "https://graph.facebook.com/v21.0",
            ),
            "phone_number_id": icp.get_param("kashyap_ai_callcenter.whatsapp_phone_number_id", ""),
            "access_token": icp.get_param("kashyap_ai_callcenter.whatsapp_access_token", ""),
            "verify_token": icp.get_param("kashyap_ai_callcenter.whatsapp_verify_token", ""),
        }

    @api.model
    def is_enabled(self):
        cfg = self._get_config()
        return cfg["enabled"] and cfg["phone_number_id"] and cfg["access_token"]

    @api.model
    def _api_phone(self, phone):
        if not phone:
            return False
        digits = re.sub(r"\D", "", str(phone))
        return digits or False

    @api.model
    def _messages_url(self):
        cfg = self._get_config()
        return f"{cfg['api_url'].rstrip('/')}/{cfg['phone_number_id']}/messages"

    @api.model
    def _request(self, payload):
        cfg = self._get_config()
        if not cfg["enabled"]:
            raise UserError(_("WhatsApp is disabled. Enable it in Settings > AI Call Center."))
        if not cfg["phone_number_id"] or not cfg["access_token"]:
            raise UserError(_("WhatsApp API credentials are not configured."))

        request = urllib.request.Request(
            self._messages_url(),
            data=json.dumps(payload).encode("utf-8"),
            method="POST",
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {cfg['access_token']}",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                raw = response.read().decode("utf-8", errors="replace")
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            _logger.warning("WhatsApp HTTP error %s: %s", exc.code, detail)
            raise UserError(_("WhatsApp API error (%(code)s): %(msg)s", code=exc.code, msg=detail)) from exc
        except urllib.error.URLError as exc:
            _logger.warning("WhatsApp connection error: %s", exc.reason)
            raise UserError(_("Could not reach WhatsApp API: %s", exc.reason)) from exc

    @api.model
    def send_message(self, phone, body):
        api_phone = self._api_phone(phone)
        if not api_phone:
            raise UserError(_("Invalid phone number."))
        if not body or not body.strip():
            raise UserError(_("WhatsApp message body is empty."))

        payload = {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": api_phone,
            "type": "text",
            "text": {"preview_url": False, "body": body.strip()},
        }
        return self._request(payload)

    @api.model
    def send_template(self, phone, template_name, body_text, language_code="en"):
        api_phone = self._api_phone(phone)
        if not api_phone:
            raise UserError(_("Invalid phone number."))
        if not template_name:
            raise UserError(_("WhatsApp template name is required."))

        payload = {
            "messaging_product": "whatsapp",
            "to": api_phone,
            "type": "template",
            "template": {
                "name": template_name,
                "language": {"code": language_code},
            },
        }
        if body_text:
            payload["template"]["components"] = [
                {
                    "type": "body",
                    "parameters": [{"type": "text", "text": body_text[:1024]}],
                }
            ]
        return self._request(payload)

    @api.model
    def get_partner_phone(self, partner):
        if not partner:
            return False
        return partner.phone

    @api.model
    def test_connection(self):
        cfg = self._get_config()
        if not cfg["phone_number_id"] or not cfg["access_token"]:
            raise UserError(_("Enter WhatsApp phone number ID and access token first."))
        url = f"{cfg['api_url'].rstrip('/')}/{cfg['phone_number_id']}?fields=display_phone_number,verified_name"
        request = urllib.request.Request(
            url,
            method="GET",
            headers={"Authorization": f"Bearer {cfg['access_token']}"},
        )
        try:
            with urllib.request.urlopen(request, timeout=15) as response:
                data = json.loads(response.read().decode("utf-8", errors="replace"))
                if data.get("error"):
                    raise UserError(data["error"].get("message", str(data["error"])))
                display = data.get("display_phone_number", "")
                name = data.get("verified_name", "")
                if display:
                    return _("Connection successful: %(name)s (%(phone)s).", name=name or _("WhatsApp"), phone=display)
                return _("Connection successful.")
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403):
                raise UserError(_("Authentication failed. Check your access token.")) from exc
            detail = exc.read().decode("utf-8", errors="replace")
            raise UserError(_("WhatsApp API returned HTTP %(code)s: %(msg)s", code=exc.code, msg=detail)) from exc
        except urllib.error.URLError as exc:
            raise UserError(_("Could not reach WhatsApp API: %s", exc.reason)) from exc

from odoo.addons.kashyap_ai_callcenter.models.log_utils import apply_method_logging

apply_method_logging(AICallcenterWhatsappApi)
