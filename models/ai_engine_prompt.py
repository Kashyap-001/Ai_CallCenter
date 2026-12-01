# -*- coding: utf-8 -*-
"""System prompt, knowledge snippets, and LLM context building."""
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

    def _has_relevant_knowledge(self, config, knowledge_snippet):
        if not config.get("knowledge_enabled"):
            return False
        return bool(knowledge_snippet and knowledge_snippet != "None")

    def _build_reply_limit_instruction(self, config):
        max_chars = self._get_reply_max_chars(config)
        return (
            f"REPLY CHARACTER LIMIT: {max_chars} characters maximum in the reply field. "
            "Answer the customer's question properly and completely within this limit — "
            "use the space you need; do not give vague or incomplete answers."
        )

    def _build_grounding_guard(self, config, knowledge_snippet):
        max_chars = self._get_reply_max_chars(config)
        lines = [
            self._build_reply_limit_instruction(config),
            "Answer ONLY from Odoo data below (business knowledge, knowledge excerpts, "
            "product catalog, customer Odoo data). Give a proper direct reply to the question.",
            f"One message, under {max_chars} characters, complete sentences, sweet polite tone.",
            "Give a DIRECT answer only — never options, menus, numbered lists, or 'choose/select' phrasing.",
            "Process: read Odoo data → write full_answer → write reply as a proper direct answer within the limit.",
        ]
        if not self._has_relevant_knowledge(config, knowledge_snippet):
            lines.append(
                "No knowledge document excerpt matched this question. Still answer properly from "
                "business knowledge, product catalog, or customer data when those sections contain the answer."
            )
        return "\n".join(lines)

    def _build_history(self, conversation, limit=12):
        messages = conversation.message_ids[-limit:]
        history = []
        for m in messages:
            role = "assistant" if m.author_type in ("ai", "human_agent") else "user"
            history.append({"role": role, "content": m.body or ""})
        return history

    def _build_catalog_snippet(self, body_text, limit=15):
        Product = self.env["product.product"].sudo()
        tokens = self.env["ai.callcenter.knowledge.chunk"]._tokenize_query(body_text)
        products = Product.browse()
        if tokens:
            # Match SKU/barcode as well as name — a customer typing an exact code (e.g.
            # "do you have WIDGET-42 in stock") shouldn't fall through to the generic
            # keyword search just because the code isn't a real English word.
            match_fields = ["name", "default_code", "barcode"]
            field_terms = [
                (field, "ilike", token) for token in tokens for field in match_fields
            ]
            domain = [("sale_ok", "=", True)] + ["|"] * (len(field_terms) - 1) + field_terms
            products = Product.search(domain, limit=limit)
        if not products:
            products = Product.search([("sale_ok", "=", True)], limit=limit)
        has_stock_field = "qty_available" in Product._fields
        lines = []
        for p in products:
            line = f"- {p.name} | price: {p.list_price} {p.currency_id.name} | ref: {p.default_code or ''}"
            if has_stock_field:
                line += f" | in stock: {p.qty_available:g}"
            lines.append(line)
        return "\n".join(lines)

    def _generate_handoff_summary(self, conversation, config):
        """3.11 Conversation summary for agents. Reuses the existing structured-JSON LLM
        call (no new provider-dispatch code) by asking for the summary in the same
        full_answer/reply fields the engine already knows how to parse."""
        if not config.get("handoff_summary_enabled"):
            return ""
        history = self._build_history(conversation)
        if not history:
            return ""
        # Real bug, 2026-08-10 audit (M4): keyword/frustration-keyword escalation calls
        # action_escalate() (which triggers this) before the main pipeline's own daily
        # budget check is ever reached - this call was the one path that could still
        # spend LLM calls uncounted against the org-wide daily cap. _partner_rate_limited
        # is already enforced earlier in the pipeline, but different partners each
        # hitting an escalation keyword once could still bypass the daily total.
        if self._daily_budget_exceeded(config):
            return ""
        summary_prompt = (
            "A support conversation is being handed off to a human agent. Summarize it in "
            "2-3 short sentences: what the customer wants, and anything already tried or "
            "found. Put the summary in \"full_answer\" and \"reply\". Set \"action\" to "
            "\"none\" and \"intent\" to \"summary\"."
        )
        ai_data, _error = self._call_llm(config, summary_prompt, history)
        if not ai_data:
            return ""
        return (ai_data.get("full_answer") or ai_data.get("reply") or "").strip()

    def _build_open_tickets_snippet(self, partner):
        if not partner:
            return "None"
        Ticket = self.env["ai.callcenter.support.ticket"].sudo()
        tickets = Ticket.search(
            [("partner_id", "=", partner.id), ("stage_id.is_close", "=", False)], limit=5
        )
        if not tickets:
            return "None"
        return "\n".join(f"- #{t.id} [{t.priority}] {t.name}" for t in tickets)

    def _build_customer_data_snippet(self, partner, body, config):
        """Load customer-related Odoo records from configurable model access rules."""
        if not config.get("data_access_enabled", True):
            return "OPEN SUPPORT TICKETS FOR THIS CUSTOMER:\n" + self._build_open_tickets_snippet(partner)
        snippet = (
            self.env["ai.callcenter.data.access"]
            .sudo()
            .build_all_snippets(partner, body_text=body, company_id=self.env.company.id)
        )
        return "CUSTOMER ODOO DATA (configured models):\n" + (snippet or "None")

    def _build_response_schema_instructions(self, config):
        """Base JSON schema plus dynamic create actions from AI Data Access config."""
        instructions = RESPONSE_SCHEMA_INSTRUCTIONS
        # Real bug, 2026-08-05 audit (M3): the base schema always advertised
        # create_quote/create_ticket as valid actions regardless of the admin's
        # auto_create_quote/auto_create_ticket settings. With either disabled, the LLM
        # could still choose that action - nothing in the dispatch chain handles it,
        # action_taken silently stayed "none", and nothing was logged. An explicit
        # override note (not editing the static schema text, which is used everywhere
        # and easy to get subtly wrong) is the same technique already proven for this
        # project's other prompt-following fixes.
        disabled_notes = []
        if not config.get("auto_create_quote", True):
            disabled_notes.append(
                '- "create_quote" is DISABLED right now - never set action to '
                '"create_quote". If the customer wants a quote, use "escalate" instead.'
            )
        if not config.get("auto_create_ticket", True):
            disabled_notes.append(
                '- "create_ticket" is DISABLED right now - never set action to '
                '"create_ticket". If the customer needs a support ticket, use '
                '"escalate" instead.'
            )
        if disabled_notes:
            instructions = instructions + "\n" + "\n".join(disabled_notes)
        if not config.get("data_access_enabled", True):
            return instructions
        create_configs = (
            self.env["ai.callcenter.data.access"]
            .sudo()
            .get_active_configs(company_id=self.env.company.id, access_mode="read_create")
        )
        if not create_configs:
            return instructions
        action_keys = sorted({c.create_action_key for c in create_configs if c.create_action_key})
        legacy = ["none", "create_quote", "create_ticket", "escalate"]
        all_actions = legacy + [k for k in action_keys if k not in legacy]
        actions_text = ", ".join(all_actions)
        create_lines = [
            "",
            "CONFIGURED CREATE ACTIONS:",
            f'- Set "action" to one of: {actions_text}.',
            '- For configured create actions, include "create_vals": {"field": "value"} '
            "with fields allowed on that model.",
        ]
        for access in create_configs:
            fields_list = access.create_field_names or ""
            create_lines.append(
                f'- action "{access.create_action_key}" → create {access.model_id.name} '
                f"(fields: {fields_list or 'see create config'}). "
                f"{access.prompt_description or ''}".strip()
            )
        return instructions + "\n".join(create_lines)

    def _create_via_data_access(self, action_key, conversation, partner, config, ai_data):
        """Create a record using AI Data Access configuration."""
        access = (
            self.env["ai.callcenter.data.access"]
            .sudo()
            .find_create_config(action_key, company_id=self.env.company.id)
        )
        if not access:
            return None

        create_vals = dict(ai_data.get("create_vals") or {})

        # AI-authored content (ticket/lead name/description/priority/category) belongs
        # in create_vals - the same LLM-influenced path the LLM's own top-level
        # create_vals object uses - so an admin's create_field_names whitelist actually
        # governs whether the AI can set these fields. Real bug, 2026-08-10 audit (M5):
        # these used to be sourced directly from ai_data straight into extra_vals, which
        # bypasses create_field_names entirely - excluding "priority"/"category" from
        # the whitelist had no effect, the LLM still fully controlled them regardless.
        # Only "name" (required=True on both crm.lead and ai.callcenter.support.ticket,
        # would crash create() if unset) keeps a genuinely server-only, non-LLM-authored
        # fallback via extra_vals - the original 2026-08-05 H2 concern, now met without
        # also making the whitelist toothless for the other fields.
        extra_vals = {}
        if action_key == "create_ticket":
            create_vals.setdefault(
                "name", ai_data.get("ticket_category") or "Customer Query via AI Agent"
            )
            create_vals.setdefault(
                "description", ai_data.get("ticket_summary") or ai_data.get("reply") or ""
            )
            priority = str(ai_data.get("ticket_priority") or "1")
            if priority in ("0", "1", "2", "3"):
                create_vals.setdefault("priority", priority)
            create_vals.setdefault("category", ai_data.get("ticket_category") or "")
            extra_vals["name"] = "Customer Query via AI Agent"
        elif action_key == "create_lead":
            create_vals.setdefault(
                "name", (ai_data.get("reply") or "Sales interest via AI Agent")[:100]
            )
            create_vals.setdefault(
                "description", ai_data.get("full_answer") or ai_data.get("reply") or ""
            )
            extra_vals["name"] = "Sales interest via AI Agent"

        if access.model_name == "ai.callcenter.support.ticket":
            team = self.env["ai.callcenter.support.team"].sudo().resolve_team_for_intent(
                ai_data.get("intent"),
                company_id=self.env.company.id,
                fallback_team_id=config.get("support_team_id"),
            )
            if team:
                extra_vals["team_id"] = team.id
        elif access.model_name == "crm.lead":
            stage = self.env["crm.stage"].sudo().resolve_stage_for_intent(ai_data.get("intent"))
            if stage:
                extra_vals["stage_id"] = stage.id

        return access.execute_create(partner, conversation, create_vals, extra_vals=extra_vals)

    def _create_lead_for_quote(self, conversation, partner, config, ai_data):
        """Also log a CRM lead when the AI drafts a quote, so quotes show up in the
        sales pipeline too, not just as standalone sale.order records. One lead per
        conversation - skip if this conversation already has one."""
        if not config.get("data_access_enabled") or conversation.lead_ids:
            return None
        product_names = ", ".join(
            (line.get("product_name") or "").strip()
            for line in (ai_data.get("quote_lines") or [])
            if (line.get("product_name") or "").strip()
        )
        lead_data = {
            "create_vals": {
                "name": f"Quote interest: {product_names}" if product_names else "Sales interest via AI Agent",
                "description": ai_data.get("full_answer") or ai_data.get("reply") or "",
            }
        }
        return self._create_via_data_access("create_lead", conversation, partner, config, lead_data)

    def _rerank_chunks_with_llm(self, chunks, query, config, limit):
        """LLM-as-judge reranking: ask the already-configured chat LLM to pick the most
        relevant sections from the keyword-matched shortlist. No separate embeddings key —
        reuses the existing chat provider. Falls back to the keyword order on any failure."""
        if len(chunks) <= limit:
            return chunks
        candidates_text = "\n".join(
            f"{i}. {chunk.name}: {(chunk.content or chunk.question_text or '')[:200]}"
            for i, chunk in enumerate(chunks)
        )
        judge_prompt = (
            "You are ranking knowledge-base sections by relevance to a customer question. "
            "Reply with ONLY JSON, no other text.\n\n"
            f"Customer question: {query}\n\nCandidate sections:\n{candidates_text}\n\n"
            f'JSON format: {{"relevant_ids": [up to {limit} candidate numbers above, most relevant first]}}'
        )
        # Real production incident, 2026-08-03: this optional reranking call shared the
        # main reply call's full retry budget, and the two stacking together could exceed
        # Odoo's own cron job time limit (120s) - the whole worker got force-killed
        # mid-transaction. This call already falls back to the keyword order on any
        # failure below, so it should fail fast rather than retry hard like the main call.
        result, error = self._call_llm(
            config, judge_prompt, [{"role": "user", "content": query}], deadline_seconds=15
        )
        if error or not result or not isinstance(result.get("relevant_ids"), list):
            return chunks[:limit]
        ranked_ids = []
        for raw_idx in result["relevant_ids"][:limit]:
            try:
                ranked_ids.append(chunks[int(raw_idx)].id)
            except (ValueError, IndexError, TypeError):
                continue
        if not ranked_ids:
            return chunks[:limit]
        return self.env["ai.callcenter.knowledge.chunk"].browse(ranked_ids)

    def _build_knowledge_snippet(self, body_text, config):
        if not config.get("knowledge_enabled"):
            return "None (knowledge base disabled in Settings)."
        limit = max(1, min(int(config.get("knowledge_chunk_limit") or 8), 20))
        rerank_enabled = config.get("knowledge_llm_rerank_enabled")
        fetch_limit = limit * 3 if rerank_enabled else limit
        team_id = int(config["support_team_id"]) if config.get("support_team_id") else None
        chunks = (
            self.env["ai.callcenter.knowledge.chunk"]
            .sudo()
            .search_relevant(
                body_text, limit=fetch_limit, company_id=self.env.company.id, team_id=team_id
            )
        )
        if not chunks:
            return "None"
        if rerank_enabled:
            chunks = self._rerank_chunks_with_llm(chunks, body_text, config, limit)
        else:
            chunks = chunks[:limit]
        parts = []
        for chunk in chunks:
            if chunk.chunk_type == "qa" and chunk.document_id.content_type == "mcq":
                answer = chunk.resolve_answer_text()
                question = (chunk.question_text or "").strip()
                parts.append(
                    f"### {chunk.name}\nQuestion: {question}\nAnswer: {answer}"
                )
            elif chunk.chunk_type == "qa":
                parts.append(
                    f"### {chunk.name}\nQuestion: {chunk.question_text}\n"
                    f"Answer: {chunk.answer_text or chunk.content}"
                )
            else:
                parts.append(f"### {chunk.name}\n{chunk.content}")
        return "\n\n".join(parts)

    def _build_system_prompt(self, config, body, partner, channel_type=None):
        persona_key = {"livechat": "livechat_persona", "whatsapp": "whatsapp_persona"}.get(channel_type)
        persona = config.get(persona_key) if persona_key else None
        # Computed once and reused below - previously built twice (once just to check
        # "did anything match", once for the real prompt content), doubling the
        # LLM-as-judge rerank cost per message when that feature is enabled.
        knowledge_snippet = self._build_knowledge_snippet(body or "", config)
        return "\n\n".join(
            [
                config["system_prompt"] or "",
                persona or "",
                self._build_language_instruction(config),
                self._build_grounding_guard(config, knowledge_snippet),
                self._build_response_schema_instructions(config),
                "PRODUCT CATALOG USAGE: Use catalog data only to answer the specific product or price "
                "the customer asked about. Do NOT list multiple products as options.",
                "KNOWLEDGE DOCUMENT EXCERPTS (search results for this question):\n"
                + knowledge_snippet,
                "PRODUCT CATALOG SNIPPET:\n" + self._build_catalog_snippet(body or ""),
                self._build_customer_data_snippet(partner, body or "", config),
            ]
        )

apply_method_logging(AICallcenterEngine)
