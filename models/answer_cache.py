# -*- coding: utf-8 -*-
"""Cache of generic (non-customer-specific) AI replies, keyed by normalized question
text, so a repeated FAQ-style question skips the LLM entirely. Only populated for
intent="general_question" + action="none" replies — never for anything that might
carry customer-specific data (order status, tickets, complaints), to avoid ever
serving one customer's personal data back to a different customer."""
import hashlib
import re

from odoo import api, fields, models


class AICallcenterAnswerCache(models.Model):
    _name = "ai.callcenter.answer.cache"
    _description = "AI Call Center Cached Answer"
    _order = "create_date desc"

    question_hash = fields.Char(required=True, index=True)
    question_text = fields.Char(help="Kept for admin visibility only — not used for lookup.")
    channel_type = fields.Selection(
        [("livechat", "Live Chat"), ("whatsapp", "WhatsApp"), ("other", "Other")],
        default="other",
    )
    lang = fields.Char(
        help="Language the reply was generated in (the customer's resolved language) — "
             "a cached reply is only ever reused for the same language, never served "
             "across languages.",
    )
    company_id = fields.Many2one("res.company", default=lambda self: self.env.company)
    reply = fields.Text(required=True)

    @api.model
    def _hash_question(self, question):
        normalized = re.sub(r"\s+", " ", (question or "").strip().lower())
        return hashlib.sha256(normalized.encode()).hexdigest()

    @api.model
    def lookup(self, question, channel_type, ttl_hours, company_id=None, lang=None):
        if not question or not question.strip() or not ttl_hours:
            return False
        domain = [
            ("question_hash", "=", self._hash_question(question)),
            ("channel_type", "=", channel_type),
            ("lang", "=", lang or False),
            ("create_date", ">=", fields.Datetime.subtract(fields.Datetime.now(), hours=ttl_hours)),
        ]
        if company_id:
            domain.append(("company_id", "in", [company_id, False]))
        entry = self.search(domain, limit=1, order="create_date desc")
        return entry.reply if entry else False

    @api.model
    def store(self, question, channel_type, reply, company_id=None, lang=None):
        if not question or not question.strip() or not reply:
            return self.browse()
        question_hash = self._hash_question(question)
        domain = [
            ("question_hash", "=", question_hash),
            ("channel_type", "=", channel_type),
            ("lang", "=", lang or False),
        ]
        if company_id:
            domain.append(("company_id", "=", company_id))
        existing = self.search(domain, limit=1)
        if existing:
            existing.write({"reply": reply, "question_text": question[:200]})
            return existing
        return self.create({
            "question_hash": question_hash,
            "question_text": question[:200],
            "channel_type": channel_type,
            "lang": lang or False,
            "company_id": company_id,
            "reply": reply,
        })
