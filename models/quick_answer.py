# -*- coding: utf-8 -*-
import logging
import re
import signal

from odoo import api, fields, models

from odoo.addons.kashyap_ai_callcenter.models.log_utils import apply_method_logging

_logger = logging.getLogger(__name__)


class _RegexTimeout(Exception):
    pass


def _regex_search_with_timeout(pattern, text, timeout_seconds=1):
    # ponytail: signal.alarm only works in the main thread of a Unix process — fine for
    # Odoo's default prefork worker model (one main thread per worker), not portable to
    # Windows or a gevent/threaded deployment. Upgrade to a proper subprocess/regex-engine
    # timeout if this module ever runs under one of those.
    def _handler(signum, frame):
        raise _RegexTimeout()

    try:
        previous = signal.signal(signal.SIGALRM, _handler)
    except (ValueError, AttributeError):
        # Not the main thread, or no SIGALRM on this platform — skip the timeout guard
        # rather than crash; a pathological regex just runs unbounded in that case.
        return re.search(pattern, text, re.IGNORECASE)
    signal.alarm(timeout_seconds)
    try:
        return re.search(pattern, text, re.IGNORECASE)
    except _RegexTimeout:
        _logger.warning(
            "AI Call Center: quick-answer regex trigger timed out (>%ss) against a customer "
            "message — treating as no-match. Pattern: %r", timeout_seconds, pattern,
        )
        return None
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)


class AICallcenterQuickAnswer(models.Model):
    _name = "ai.callcenter.quick.answer"
    _description = "AI Call Center Quick Answer"
    _order = "sequence, id"

    name = fields.Char(
        required=True,
        help="Internal label, e.g. Opening hours or Menu option 1.",
    )
    sequence = fields.Integer(
        default=10,
        help="Lower numbers are checked first.",
    )
    active = fields.Boolean(default=True)
    trigger_type = fields.Selection(
        [
            ("exact", "Exact match"),
            ("contains", "Contains keyword"),
            ("starts_with", "Starts with"),
            ("regex", "Regular expression"),
            ("menu_option", "Menu option (1, 2, 3…)"),
        ],
        default="contains",
        required=True,
    )
    trigger_value = fields.Char(
        required=True, translate=True,
        help="Keyword, phrase, regex, or menu key (e.g. 1) to match against the customer message. "
             "Translatable — provide a per-language version so the same answer matches in each "
             "company language (uses the customer's resolved language at match time).",
    )
    reply = fields.Html(
        required=True, sanitize=True, translate=True,
        help="Predefined reply sent instantly to the customer (no LLM call). "
             "Rich text and links are supported for authoring — the customer always "
             "receives the plain-text equivalent (same composition pipeline as AI replies). "
             "Translatable per language.",
    )
    category_id = fields.Many2one(
        "ai.callcenter.quick.answer.category", string="Category",
        help="Group FAQs for admin organization (e.g. Hours, Shipping, Pricing, Returns).",
    )
    channel_scope = fields.Selection(
        [
            ("all", "All channels"),
            ("livechat", "Live Chat only"),
            ("whatsapp", "WhatsApp only"),
        ],
        default="all",
        required=True,
    )
    skip_llm = fields.Boolean(
        string="Skip AI / LLM",
        default=True,
        help="When matched, send this reply only and do not call the LLM.",
    )
    company_id = fields.Many2one(
        "res.company", default=lambda self: self.env.company,
    )
    canned_response_id = fields.Many2one(
        "mail.canned.response", string="Source Canned Response", readonly=True, copy=False,
        help="Set when this quick answer was imported from a Discuss canned response — "
             "re-running the sync updates this record instead of duplicating it.",
    )

    @api.model
    def action_sync_canned_responses(self):
        """4.9 Canned response sync — bridge Odoo's native Discuss canned responses
        (mail.canned.response) into quick answers, so agents' existing shortcuts become
        usable by the AI without re-entry. Idempotent: re-running updates already-imported
        records instead of duplicating them."""
        canned_responses = self.env["mail.canned.response"].search([])
        existing = self.search([("canned_response_id", "in", canned_responses.ids)])
        existing_by_source = {qa.canned_response_id.id: qa for qa in existing}
        created = 0
        updated = 0
        for canned in canned_responses:
            vals = {
                "name": f"Canned: {canned.source}",
                "trigger_type": "exact",
                "trigger_value": canned.source,
                "reply": canned.substitution,
                "canned_response_id": canned.id,
            }
            match = existing_by_source.get(canned.id)
            if match:
                match.write(vals)
                updated += 1
            else:
                self.create(vals)
                created += 1
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": "Canned Responses Synced",
                "message": f"{created} created, {updated} updated from Discuss canned responses.",
                "type": "success",
                "sticky": False,
            },
        }

    def _normalize_message(self, message):
        return re.sub(r"\s+", " ", (message or "").strip().lower())

    def _matches(self, message):
        self.ensure_one()
        if not self.trigger_value:
            return False
        msg = self._normalize_message(message)
        trigger = self.trigger_value.strip()
        trigger_lower = trigger.lower()

        if self.trigger_type == "exact":
            return msg == trigger_lower
        if self.trigger_type == "menu_option":
            return msg == trigger_lower or msg.startswith(f"{trigger_lower} ")
        if self.trigger_type == "starts_with":
            return msg.startswith(trigger_lower)
        if self.trigger_type == "contains":
            pattern = r"\b" + re.escape(trigger_lower) + r"\b"
            return bool(re.search(pattern, msg))
        if self.trigger_type == "regex":
            try:
                return bool(_regex_search_with_timeout(trigger, message or ""))
            except re.error:
                return False
        return False

    @api.model
    def get_suggested_replies(self, channel_type, company_id=None, limit=3, exclude_id=None):
        """Top active quick answers to show as clickable chips after a reply."""
        domain = [("active", "=", True)]
        if company_id:
            domain.append(("company_id", "in", [company_id, False]))
        answers = [
            a for a in self.search(domain, order="sequence asc, id asc")
            if a.channel_scope in ("all", channel_type) and a.id != exclude_id
        ][:limit]
        # "value" (trigger_value) is what actually gets posted when clicked, so the chip
        # reliably re-triggers this same answer - "label" (name) is just the friendly
        # button text, which may not itself be a string _matches() would recognize.
        return [{"id": a.id, "label": a.name, "value": a.trigger_value or a.name} for a in answers]

    @api.model
    def match_message(self, message, channel_type, company_id=None):
        """Return the best active quick answer matching the customer message.

        Checked in sequence order — an admin's explicit sequence always wins across
        tiers. But when multiple answers share the SAME sequence and all match the
        message, the more specific one (longer trigger_value) wins rather than
        whichever happened to be created first — otherwise a broad "contains: return"
        FAQ created before a more specific "starts_with: return my order for a refund"
        one would always shadow it.
        """
        if not message or not message.strip():
            return self.browse()

        icp = self.env["ir.config_parameter"].sudo()
        if icp.get_param("kashyap_ai_callcenter.quick_answer_enabled", "True") not in ("True", "1"):
            return self.browse()

        domain = [("active", "=", True)]
        if company_id:
            domain.append(("company_id", "in", [company_id, False]))

        candidates = [
            a for a in self.search(domain, order="sequence asc, id asc")
            if a.channel_scope in ("all", channel_type)
        ]

        current_sequence = None
        tier_matches = []
        for answer in candidates:
            if tier_matches and answer.sequence != current_sequence:
                return max(tier_matches, key=lambda a: len(a.trigger_value or ""))
            current_sequence = answer.sequence
            if answer._matches(message):
                tier_matches.append(answer)
        if tier_matches:
            return max(tier_matches, key=lambda a: len(a.trigger_value or ""))
        return self.browse()


apply_method_logging(AICallcenterQuickAnswer)
