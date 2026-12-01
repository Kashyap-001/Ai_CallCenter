# -*- coding: utf-8 -*-
import hashlib
import hmac
import json
import logging

import requests

from odoo import fields, models

_logger = logging.getLogger(__name__)

# ponytail: fire() is called synchronously from interactive UI buttons (Escalate, Mark
# Resolved, ticket-create) - lower timeout halves the worst-case UI-blocking window per
# configured webhook. A fully decoupled/async webhook queue would be the "proper" fix,
# but is over-engineering for a best-effort, admin-only-facing notification feature.
TIMEOUT = 5


class AICallcenterWebhook(models.Model):
    _name = "ai.callcenter.webhook"
    _description = "AI Call Center Outbound Webhook"
    _order = "sequence, id"

    name = fields.Char(required=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    url = fields.Char(required=True, help="External URL this webhook POSTs JSON events to.")
    secret = fields.Char(
        help="Optional. When set, each request includes an X-Kashyap-Signature header "
             "(HMAC-SHA256 of the raw JSON body) so the receiver can verify authenticity."
    )
    on_escalate = fields.Boolean(string="Conversation Escalated", default=True)
    on_resolve = fields.Boolean(string="Conversation Resolved")
    on_ticket_created = fields.Boolean(string="Ticket Created")
    on_lead_created = fields.Boolean(string="Lead Created")
    company_id = fields.Many2one(
        "res.company", default=lambda self: self.env.company,
    )

    def _event_field(self, event_key):
        return {
            "escalate": "on_escalate",
            "resolve": "on_resolve",
            "ticket_created": "on_ticket_created",
            "lead_created": "on_lead_created",
        }.get(event_key)

    def fire(self, event_key, payload, company_id=None):
        """8.4 — best-effort outbound POST, never lets a webhook failure break the
        caller's own flow (escalating/resolving/creating a record must always succeed
        regardless of whether an external endpoint is down). No retry queue by design -
        this is a narrow, fire-and-forget notification, not a delivery guarantee."""
        field_name = self._event_field(event_key)
        if not field_name:
            return
        domain = [(field_name, "=", True)]
        if company_id:
            domain.append(("company_id", "in", [company_id, False]))
        webhooks = self.sudo().search(domain)
        if not webhooks:
            return
        body = json.dumps({"event": event_key, **payload}, default=str).encode("utf-8")
        for webhook in webhooks:
            headers = {"Content-Type": "application/json"}
            if webhook.secret:
                signature = hmac.new(
                    webhook.secret.encode("utf-8"), body, hashlib.sha256
                ).hexdigest()
                headers["X-Kashyap-Signature"] = signature
            try:
                requests.post(webhook.url, data=body, headers=headers, timeout=TIMEOUT)
            except Exception:
                _logger.warning(
                    "AI Call Center: webhook '%s' delivery failed for event '%s'",
                    webhook.name, event_key, exc_info=True,
                )
