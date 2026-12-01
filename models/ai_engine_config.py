# -*- coding: utf-8 -*-
"""Configuration and settings loading for the AI engine."""
from datetime import timedelta

import pytz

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

    def _get_llm_config(self, company_id=None):
        """Load LLM settings from the active provider record, with legacy fallback."""
        Provider = self.env["ai.callcenter.llm.provider"].sudo()
        provider = Provider.get_active_provider(company_id=company_id)
        if provider:
            return provider.to_engine_config()
        icp = self.env["ir.config_parameter"].sudo()
        return {
            "provider": icp.get_param("kashyap_ai_callcenter.provider", "anthropic"),
            "api_key": icp.get_param("kashyap_ai_callcenter.api_key", ""),
            "api_endpoint": icp.get_param("kashyap_ai_callcenter.api_endpoint", ""),
            "model": icp.get_param("kashyap_ai_callcenter.model", "claude-sonnet-4-5"),
            "azure_endpoint": icp.get_param("kashyap_ai_callcenter.azure_endpoint", ""),
            "azure_deployment": icp.get_param("kashyap_ai_callcenter.azure_deployment", ""),
            "azure_api_version": icp.get_param(
                "kashyap_ai_callcenter.azure_api_version", "2024-08-01-preview"
            ),
            "openrouter_site_url": icp.get_param("kashyap_ai_callcenter.openrouter_site_url", ""),
            "openrouter_app_name": icp.get_param(
                "kashyap_ai_callcenter.openrouter_app_name", "Kashyap AI Call Center"
            ),
            "llm_provider_id": False,
            "llm_provider_name": "",
        }

    def _get_business_calendar(self, icp):
        calendar_id = icp.get_param("kashyap_ai_callcenter.business_calendar_id")
        if not calendar_id:
            return self.env["resource.calendar"].browse()
        return self.env["resource.calendar"].sudo().browse(int(calendar_id)).exists()

    def _is_within_business_hours(self, calendar):
        """True when right now falls inside the given resource.calendar's working hours.
        No calendar configured = always "open" (the AI itself is always available; this
        check only gates the one-time offline notice about human agents)."""
        if not calendar:
            return True
        now_utc = pytz.UTC.localize(fields.Datetime.now())
        intervals = calendar._attendance_intervals_batch(
            now_utc - timedelta(minutes=1), now_utc + timedelta(minutes=1)
        )[False]
        return any(start <= now_utc <= stop for start, stop, _dummy in intervals)

    def _maybe_send_offline_notice(self, channel, channel_type, config):
        """Post the offline/away message once, when a brand-new conversation starts
        outside the configured business hours calendar."""
        calendar = config.get("business_calendar")
        offline_message = (config.get("offline_message") or "").strip()
        if not calendar or not offline_message or self._is_within_business_hours(calendar):
            return
        if channel and channel_type == "livechat":
            author = channel._kashyap_ai_author_partner()
            channel.sudo().message_post(
                body=offline_message,
                message_type="comment",
                subtype_xmlid="mail.mt_comment",
                author_id=author.id if author else False,
            )

    def _resolve_company_language(self, company=None, partner=None):
        company = company or self.env.company
        lang_code = (
            (partner and partner.lang)
            or company.partner_id.lang
            or self.env.user.lang
            or "en_US"
        )
        lang_name = lang_code
        try:
            lang_data = self.env["res.lang"]._get_data(code=lang_code)
            if lang_data and lang_data.name:
                lang_name = lang_data.name.split("/")[0].strip()
        except Exception:
            pass
        return lang_code, lang_name

    @api.model
    def _no_data_fallback_message(self):
        return _(
            "I'm sorry, I don't have that information in our system right now. "
            "I'd be happy to connect you with our team — would that help?"
        )

    def _get_no_data_fallback(self, config):
        lang = (config or {}).get("company_lang_code") or "en_US"
        return self.with_context(lang=lang)._no_data_fallback_message()

    def _build_language_instruction(self, config):
        lang_code = config.get("company_lang_code") or "en_US"
        lang_name = config.get("company_lang_name") or lang_code
        return (
            f"LANGUAGE (mandatory): Write every customer-facing word in {lang_name} ({lang_code}) — "
            "the company's default language from Odoo Settings. "
            "Do not reply in any other language unless the customer explicitly requests a switch."
        )

    def _get_config(self, company=None, partner=None):
        company = company or self.env.company
        lang_code, lang_name = self._resolve_company_language(company, partner=partner)
        icp = self.env["ir.config_parameter"].sudo()
        config = {
            "enabled": icp.get_param("kashyap_ai_callcenter.enabled", "False") in ("True", "1", True),
            "system_prompt": icp.get_param("kashyap_ai_callcenter.system_prompt", ""),
            "livechat_persona": icp.get_param("kashyap_ai_callcenter.livechat_persona", ""),
            "whatsapp_persona": icp.get_param("kashyap_ai_callcenter.whatsapp_persona", ""),
            "confidence_threshold": float(icp.get_param("kashyap_ai_callcenter.confidence_threshold", 0.55) or 0.55),
            "auto_create_quote": icp.get_param("kashyap_ai_callcenter.auto_create_quote", "True") in ("True", "1", True),
            "auto_create_ticket": icp.get_param("kashyap_ai_callcenter.auto_create_ticket", "True") in ("True", "1", True),
            "quote_approval_limit": float(icp.get_param("kashyap_ai_callcenter.quote_approval_limit", 0.0) or 0.0),
            "support_team_id": icp.get_param("kashyap_ai_callcenter.support_team_id"),
            "daily_api_call_limit": int(
                icp.get_param("kashyap_ai_callcenter.daily_api_call_limit", 0) or 0
            ),
            "rate_limit_per_minute": int(
                icp.get_param("kashyap_ai_callcenter.rate_limit_per_minute", 0) or 0
            ),
            "handoff_summary_enabled": icp.get_param(
                "kashyap_ai_callcenter.handoff_summary_enabled", "False"
            ) in ("True", "1", True),
            "sustained_negative_turns": int(
                icp.get_param("kashyap_ai_callcenter.sustained_negative_turns", 0) or 0
            ),
            "escalation_keywords": icp.get_param("kashyap_ai_callcenter.escalation_keywords", ""),
            "frustration_keywords": icp.get_param(
                "kashyap_ai_callcenter.frustration_keywords",
                "unacceptable,ridiculous,worst experience,terrible service,extremely frustrated,"
                "speak to a manager,this is a scam,ripped off,furious",
            ),
            "whatsapp_reengagement_template": icp.get_param(
                "kashyap_ai_callcenter.whatsapp_reengagement_template", ""
            ),
            "knowledge_enabled": icp.get_param("kashyap_ai_callcenter.knowledge_enabled", "True")
            in ("True", "1", True),
            "knowledge_chunk_limit": int(
                icp.get_param("kashyap_ai_callcenter.knowledge_chunk_limit", 8) or 8
            ),
            "knowledge_direct_enabled": icp.get_param(
                "kashyap_ai_callcenter.knowledge_direct_enabled", "True"
            ) in ("True", "1", True),
            "knowledge_direct_min_score": int(
                icp.get_param("kashyap_ai_callcenter.knowledge_direct_min_score", 3) or 3
            ),
            "knowledge_llm_rerank_enabled": icp.get_param(
                "kashyap_ai_callcenter.knowledge_llm_rerank_enabled", "False"
            ) in ("True", "1", True),
            "quick_answer_enabled": icp.get_param(
                "kashyap_ai_callcenter.quick_answer_enabled", "True"
            ) in ("True", "1", True),
            "livechat_typing_enabled": icp.get_param(
                "kashyap_ai_callcenter.livechat_typing_enabled", "True"
            ) in ("True", "1", True),
            "instant_ack_enabled": icp.get_param(
                "kashyap_ai_callcenter.instant_ack_enabled", "True"
            ) in ("True", "1", True),
            "instant_ack_text": icp.get_param(
                "kashyap_ai_callcenter.instant_ack_text",
                "Thanks for your message! Give me just a moment while I check our records for you.",
            ),
            "reply_chunked": icp.get_param(
                "kashyap_ai_callcenter.reply_chunked", "True"
            ) in ("True", "1", True),
            "reply_chunk_delay_ms": int(
                icp.get_param("kashyap_ai_callcenter.reply_chunk_delay_ms", 900) or 900
            ),
            "reply_thinking_delay_ms": int(
                icp.get_param("kashyap_ai_callcenter.reply_thinking_delay_ms", 800) or 800
            ),
            "reply_typing_per_char_ms": int(
                icp.get_param("kashyap_ai_callcenter.reply_typing_per_char_ms", 18) or 18
            ),
            "reply_max_chars": int(
                icp.get_param("kashyap_ai_callcenter.reply_max_chars", DEFAULT_REPLY_MAX_CHARS)
                or DEFAULT_REPLY_MAX_CHARS
            ),
            "reply_typewriter_enabled": icp.get_param(
                "kashyap_ai_callcenter.reply_typewriter_enabled", "True"
            ) in ("True", "1", True),
            "reply_typewriter_ms": int(
                icp.get_param("kashyap_ai_callcenter.reply_typewriter_ms", 28) or 28
            ),
            "failure_handoff_message": icp.get_param(
                "kashyap_ai_callcenter.failure_handoff_message",
                "I'm sorry — I'm having trouble assisting you right now. "
                "I'm redirecting you to one of our representatives who will help you shortly. "
                "Please stay connected.",
            ),
            "failure_forward_operator": icp.get_param(
                "kashyap_ai_callcenter.failure_forward_operator", "True"
            ) in ("True", "1", True),
            "data_access_enabled": icp.get_param(
                "kashyap_ai_callcenter.data_access_enabled", "True"
            ) in ("True", "1", True),
            "llm_timeout": int(icp.get_param("kashyap_ai_callcenter.llm_timeout", 30) or 30),
            "answer_cache_enabled": icp.get_param(
                "kashyap_ai_callcenter.answer_cache_enabled", "False"
            ) in ("True", "1", True),
            "answer_cache_ttl_hours": int(
                icp.get_param("kashyap_ai_callcenter.answer_cache_ttl_hours", 24) or 24
            ),
            "business_calendar": self._get_business_calendar(icp),
            "business_hours_ai_disabled": icp.get_param(
                "kashyap_ai_callcenter.business_hours_ai_disabled", "False"
            ) in ("True", "1", True),
            "offline_message": icp.get_param(
                "kashyap_ai_callcenter.offline_message",
                "Our team is currently offline, but I'm still here and happy to help!",
            ),
            "company_lang_code": lang_code,
            "company_lang_name": lang_name,
        }
        config.update(self._get_llm_config(company_id=company.id))
        return config

apply_method_logging(AICallcenterEngine)
