# -*- coding: utf-8 -*-
"""Customer reply formatting and direct-answer enforcement."""
import re

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import config as odoo_config
from odoo.tools import html2plaintext

from odoo.addons.kashyap_ai_callcenter.models.engine_constants import (
    DEFAULT_REPLY_MAX_CHARS,
    RESPONSE_SCHEMA_INSTRUCTIONS,
)
from odoo.addons.kashyap_ai_callcenter.models.log_utils import apply_method_logging


class AICallcenterEngine(models.AbstractModel):
    _inherit = "ai.callcenter.engine"

    def _get_or_create_conversation(self, partner, channel, channel_type):
        Conv = self.env["ai.callcenter.conversation"]
        domain = [("state", "!=", "resolved")]
        if channel:
            domain.append(("channel_id", "=", channel.id))
        else:
            domain.append(("partner_id", "=", partner.id if partner else False))
            domain.append(("channel_type", "=", channel_type))
        conv = Conv.search(domain, limit=1)
        if not conv:
            conv = Conv.create(
                {
                    "partner_id": partner.id if partner else False,
                    "channel_id": channel.id if channel else False,
                    "channel_type": channel_type,
                }
            )
        return conv

    def _get_reply_max_chars(self, config):
        return max(80, min(int(config.get("reply_max_chars") or DEFAULT_REPLY_MAX_CHARS), 1000))

    def _ensure_sentence_ending(self, text):
        text = (text or "").strip()
        if not text:
            return text
        if text[-1] in ".!?":
            return text
        return text.rstrip(",;:") + "."

    def _shorten_reply(self, text, max_chars=None):
        """Fit text within limit using only complete sentences (never cut mid-thought)."""
        text = re.sub(r"\s+", " ", (text or "").strip())
        if not text:
            return text
        limit = max_chars or DEFAULT_REPLY_MAX_CHARS
        if len(text) <= limit:
            return self._ensure_sentence_ending(text)

        sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", text) if s.strip()]
        result = ""
        for sentence in sentences:
            sentence = self._ensure_sentence_ending(sentence)
            candidate = f"{result} {sentence}".strip() if result else sentence
            if len(candidate) <= limit:
                result = candidate
            else:
                break

        if result:
            return result

        if sentences:
            first = self._ensure_sentence_ending(sentences[0])
            if len(first) <= limit:
                return first
            trimmed = first[:limit].rsplit(" ", 1)[0].rstrip(",;:")
            if len(trimmed) >= 15:
                return self._ensure_sentence_ending(trimmed)

        trimmed = text[:limit].rsplit(" ", 1)[0].rstrip(",;:")
        return self._ensure_sentence_ending(trimmed) if trimmed else self._ensure_sentence_ending(text[:limit])

    def _is_option_sentence(self, sentence):
        lower = (sentence or "").lower().strip()
        if not lower:
            return True
        option_markers = (
            "you can choose",
            "you could choose",
            "please choose",
            "please select",
            "select an option",
            "choose an option",
            "here are your options",
            "here are some options",
            "following options",
            "you selected option",
            "option 1",
            "option 2",
            "option 3",
            "would you like",
            "which would you prefer",
            "which option",
            "tell me what you would like",
            "pick one of",
            "any of the following",
        )
        if any(marker in lower for marker in option_markers):
            return True
        if re.match(r"^\d+\s*[\).:\-]", lower):
            return True
        return False

    def _enforce_direct_answer(self, text, config):
        """Strip menu/option phrasing and keep one direct factual reply."""
        text = self._format_chat_reply(text, config)
        if not text:
            return text
        sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", text) if s.strip()]
        direct = [s for s in sentences if not self._is_option_sentence(s)]
        if direct:
            merged = " ".join(self._ensure_sentence_ending(s) for s in direct[:2])
            return self._shorten_reply(merged, max_chars=self._get_reply_max_chars(config))
        return self._shorten_reply(sentences[0], max_chars=self._get_reply_max_chars(config))

    def _format_chat_reply(self, text, config):
        """One short chat bubble: no paragraphs, lists, or HTML — capped by Settings."""
        raw = text or ""
        if "<" in raw:
            raw = html2plaintext(raw)
        raw = re.sub(r"^\s*[-*•]\s+", "", raw, flags=re.MULTILINE)
        raw = re.sub(r"^\s*\d+\.\s+", "", raw, flags=re.MULTILINE)
        raw = re.sub(r"\n+", " ", raw)
        raw = re.sub(r"\s+", " ", raw).strip()
        return self._shorten_reply(raw, max_chars=self._get_reply_max_chars(config))

    def _tokenize_question(self, question):
        return (
            self.env["ai.callcenter.knowledge.chunk"]
            .sudo()
            ._tokenize_query(question or "")
        )

    def _answer_within_limit(self, full_text, question, config):
        """Build a proper direct answer from source text, capped at the configured limit."""
        full_text = re.sub(r"\s+", " ", html2plaintext(full_text or "")).strip()
        if not full_text:
            return ""
        max_chars = self._get_reply_max_chars(config)
        if len(full_text) <= max_chars:
            return self._enforce_direct_answer(self._ensure_sentence_ending(full_text), config)

        question_tokens = self._tokenize_question(question)
        sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", full_text) if s.strip()]
        parts = []
        for sentence in sentences:
            lower = sentence.lower()
            relevant = (
                not question_tokens
                or any(token in lower for token in question_tokens)
                or not parts
            )
            if not relevant:
                continue
            sentence = self._ensure_sentence_ending(sentence)
            candidate = f"{' '.join(parts)} {sentence}".strip()
            if len(candidate) <= max_chars:
                parts.append(sentence)
            elif not parts:
                return self._shorten_reply(sentence, max_chars)
            else:
                break

        if parts:
            return self._enforce_direct_answer(" ".join(parts), config)

        def score_sentence(sentence):
            lower = sentence.lower()
            return sum(3 for token in question_tokens if token in lower)

        if sentences:
            best = max(sentences, key=score_sentence)
            return self._enforce_direct_answer(self._shorten_reply(best, max_chars), config)
        return self._enforce_direct_answer(self._shorten_reply(full_text, max_chars), config)

    def _compose_customer_reply(self, full_answer, short_reply, question, config):
        """Customer sees a proper direct answer within the configured character limit."""
        full_answer = re.sub(r"\s+", " ", html2plaintext(full_answer or "")).strip()
        short_reply = re.sub(r"\s+", " ", html2plaintext(short_reply or "")).strip()
        if short_reply:
            formatted = self._enforce_direct_answer(short_reply, config)
            if formatted:
                return formatted
        if full_answer:
            return self._answer_within_limit(full_answer, question, config)
        return self._get_no_data_fallback(config)

apply_method_logging(AICallcenterEngine)
