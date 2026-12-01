# -*- coding: utf-8 -*-
"""Live Chat typing, message delivery, and WhatsApp outbound for the AI engine."""
import logging
import re
import time

from odoo import _, api, fields, models
from odoo.tools import config as odoo_config

from odoo.addons.kashyap_ai_callcenter.models.log_utils import apply_method_logging

_logger = logging.getLogger(__name__)


class AICallcenterEngine(models.AbstractModel):
    _inherit = "ai.callcenter.engine"

    _REFERENCE_ONLY_PATTERN = re.compile(
        r"^\s*(?:order|ticket|invoice|inv|so|ref|reference)?\s*#?\s*([A-Za-z]{0,4}\d{3,})\s*$",
        re.IGNORECASE,
    )

    # Real bug, 2026-08-10 live behavioral check: "What's the status of my last order?"
    # (a real customer, a real confirmed order) matched a topically-plausible but
    # fundamentally unhelpful knowledge chunk verbatim - its wording described the
    # AI's OWN lookup capability ("which the AI can already look up directly") rather
    # than being real customer-facing content, because a knowledge-direct answer never
    # reaches the LLM or the already partner-scoped data-access lookup that could
    # actually answer with the customer's real data. This isn't a scoring bug like the
    # two fixed earlier today (the keyword match here is topically correct) - it's a
    # routing gap: a personal/possessive "my order/ticket/..." phrasing should never be
    # answered from a generic knowledge snippet, since even a perfectly-matched chunk
    # can only ever describe a general POLICY, never the customer's own specific data.
    _PERSONAL_DATA_PATTERN = re.compile(
        r"\bmy\s+(?:last\s+|latest\s+|recent\s+)?(?:order|ticket|invoice|account|delivery|"
        r"shipment|subscription|profile)s?\b",
        re.IGNORECASE,
    )

    def _handle_direct_lookup(
        self, conversation, partner, channel, channel_type, body, config, typing_already_visible=False
    ):
        """Hard, no-LLM bypass for the narrow case of a customer replying with just a
        reference number (e.g. "12345", "order SO042", "#98765") — nothing else in the
        message. Deliberately narrow: real questions ("what's the status of order 12345
        please?") are NOT matched here and still go through the LLM as usual, which is
        both simpler to answer well and gives the model a chance to use the fuller
        customer-data snippet/tool-calling already available to it.
        """
        if not config.get("data_access_enabled", True) or not partner:
            return False
        match = self._REFERENCE_ONLY_PATTERN.match(body or "")
        if not match:
            return False
        reference = match.group(1)

        Access = self.env["ai.callcenter.data.access"].sudo()
        for access in Access.get_active_configs(company_id=self.env.company.id):
            snippet = access.build_snippet(partner, body_text=reference)
            lines = [l for l in (snippet or "").splitlines() if l.strip()]
            if len(lines) == 2 and lines[1].strip() != "None" and reference.lower() in snippet.lower():
                reply = self._format_chat_reply(f"Here's what I found:\n{lines[1]}", config)
                self._log_ai_message(conversation, reply, action_taken=f"direct_lookup:{access.id}")
                self._deliver_reply(
                    conversation, partner, channel, channel_type, reply, config,
                    typing_already_visible=typing_already_visible,
                )
                return reply
        return False

    def _handle_answer_cache(
        self, conversation, partner, channel, channel_type, body, config, typing_already_visible=False
    ):
        """Reply from a cached generic answer without calling the LLM, when enabled."""
        if not config.get("answer_cache_enabled"):
            return False
        cached_reply = (
            self.env["ai.callcenter.answer.cache"]
            .sudo()
            .lookup(
                body, channel_type, config.get("answer_cache_ttl_hours"),
                company_id=self.env.company.id,
                lang=config.get("company_lang_code"),
            )
        )
        if not cached_reply:
            return False

        self._log_ai_message(
            conversation, cached_reply, action_taken="answer_cache",
        )
        self._deliver_reply(
            conversation, partner, channel, channel_type, cached_reply, config,
            typing_already_visible=typing_already_visible,
        )
        return cached_reply

    def _handle_quick_answer(
        self, conversation, partner, channel, channel_type, body, config, typing_already_visible=False
    ):
        if not config.get("quick_answer_enabled", True):
            return False
        lang = config.get("company_lang_code") or "en_US"
        quick = (
            self.env["ai.callcenter.quick.answer"]
            .sudo()
            .with_context(lang=lang)
            .match_message(body, channel_type, company_id=self.env.company.id)
        )
        if not quick:
            return False

        full_reply = (quick.reply or "").strip()
        reply = self._compose_customer_reply(full_reply, full_reply, body, config)
        self._log_ai_message(
            conversation,
            reply,
            action_taken=f"quick_answer:{quick.id}",
            full_body=full_reply if full_reply != reply else None,
        )
        self._deliver_reply(
            conversation,
            partner,
            channel,
            channel_type,
            reply,
            config,
            typing_already_visible=typing_already_visible,
        )
        return reply

    def _handle_knowledge_option_answer(
        self, conversation, partner, channel, channel_type, body, config, typing_already_visible=False
    ):
        """Reply from a knowledge Options menu when customer picks a number or label."""
        if not config.get("knowledge_enabled") or not config.get("knowledge_direct_enabled", True):
            return False

        team_id = int(config["support_team_id"]) if config.get("support_team_id") else None
        option_chunk = (
            self.env["ai.callcenter.knowledge.chunk"]
            .sudo()
            .find_option_match(body, company_id=self.env.company.id, team_id=team_id)
        )
        if not option_chunk:
            return False

        full_answer = (option_chunk.content or "").strip()
        reply = self._format_chat_reply(full_answer, config)
        if not reply:
            return False

        self._log_ai_message(
            conversation,
            reply,
            action_taken=f"knowledge_option:{option_chunk.id}",
            confidence=1.0,
            full_body=full_answer,
        )
        self._deliver_reply(
            conversation,
            partner,
            channel,
            channel_type,
            reply,
            config,
            typing_already_visible=typing_already_visible,
        )
        return reply

    def _handle_knowledge_direct_answer(
        self, conversation, partner, channel, channel_type, body, config, typing_already_visible=False
    ):
        """Reply from uploaded knowledge without calling the LLM when match is strong enough."""
        if not config.get("knowledge_enabled") or not config.get("knowledge_direct_enabled", True):
            return False
        if (
            partner
            and config.get("data_access_enabled", True)
            and self._PERSONAL_DATA_PATTERN.search(body or "")
        ):
            # Defer to the LLM (which has the customer's own partner-scoped
            # data-access snippet already in its context) instead of a generic
            # knowledge chunk - only when there's actually a real partner and a
            # real data-access path that could answer better; otherwise the
            # knowledge answer is still the best available response.
            return False

        chunk_model = self.env["ai.callcenter.knowledge.chunk"].sudo()
        company_id = self.env.company.id
        team_id = int(config["support_team_id"]) if config.get("support_team_id") else None
        min_score = max(1, int(config.get("knowledge_direct_min_score") or 3))

        chunk = chunk_model.find_qa_match(
            body, company_id=company_id, min_score=min_score, team_id=team_id,
            conversation=conversation,
        )
        if not chunk and chunk_model._looks_like_customer_question(body):
            # Real regression, 2026-08-10 audit (M1): an earlier per-team-scoping
            # refactor silently swapped this call's originally-hardcoded, more lenient
            # min_score=3 for the same min_score variable as the first call above -
            # making the two calls deterministically identical and turning this
            # "relax the threshold for clearly question-shaped input" fallback into
            # dead code. Restored as a genuinely relaxed threshold, distinct from the
            # admin-configured min_score.
            chunk = chunk_model.find_qa_match(
                body, company_id=company_id, min_score=min(min_score, 3), team_id=team_id,
                conversation=conversation,
            )
        if not chunk:
            chunk, score = chunk_model.find_best_match(
                body,
                company_id=company_id,
                min_score=min_score,
                team_id=team_id,
            )
        if not chunk:
            return False

        if chunk.chunk_type == "qa":
            full_answer = chunk.resolve_answer_text().strip()
        else:
            full_answer = (chunk.content or "").strip()
        if chunk.chunk_type == "qa":
            reply = self._format_chat_reply(full_answer, config)
        else:
            reply = self._compose_customer_reply(full_answer, "", body, config)
        if not reply:
            return False

        self._log_ai_message(
            conversation,
            reply,
            action_taken=f"knowledge_direct:{chunk.id}",
            confidence=1.0,
            full_body=full_answer,
        )
        self._deliver_reply(
            conversation,
            partner,
            channel,
            channel_type,
            reply,
            config,
            typing_already_visible=typing_already_visible,
        )
        return reply

apply_method_logging(AICallcenterEngine)
