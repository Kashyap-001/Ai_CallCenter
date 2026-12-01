# -*- coding: utf-8 -*-
from odoo import _, api, fields, models
from odoo.exceptions import UserError

from .llm_provider import PROVIDER_SELECTION

DEFAULT_SYSTEM_PROMPT = (
    "You are a sweet, helpful customer service assistant. "
    "Answer every customer question properly and directly within the reply character limit. "
    "Use Odoo data provided to you. Be warm, clear, and complete — never vague."
)
DEFAULT_FAILURE_HANDOFF_MESSAGE = (
    "I'm sorry — I'm having trouble assisting you right now. "
    "I'm redirecting you to one of our representatives who will help you shortly. "
    "Please stay connected."
)
DEFAULT_CLOSING_MESSAGE = (
    "Thanks for chatting with us! If you need anything else, feel free to reach out again."
)
DEFAULT_OFFLINE_MESSAGE = (
    "Our team is currently offline, but I'm still here and happy to help!"
)

SYSTEM_PROMPT_TEMPLATES = {
    "generic": DEFAULT_SYSTEM_PROMPT,
    "retail": (
        "You are a friendly retail customer service assistant. "
        "Help customers find products, check stock and pricing, track orders, and handle "
        "returns/exchanges questions. Always confirm product names/variants before quoting "
        "a price. Use the Odoo product and order data provided to you — never guess prices "
        "or availability. Be warm, concise, and complete within the reply character limit."
    ),
    "support": (
        "You are a technical support assistant. Diagnose the customer's issue clearly "
        "before proposing a fix. Ask one clarifying question at a time if the problem is "
        "ambiguous. Use the ticket/knowledge data provided to you rather than guessing at a "
        "solution. If you cannot resolve the issue confidently, say so and hand off to a "
        "human agent rather than speculating."
    ),
}


class ResConfigSettings(models.TransientModel):
    _inherit = ["res.config.settings"]

    ai_cc_enabled = fields.Boolean(
        string="Enable AI Call Center",
        config_parameter="kashyap_ai_callcenter.enabled",
        help="Master switch. When off, the AI agent will not answer any "
             "WhatsApp or Live Chat message.",
    )
    ai_cc_livechat_mode = fields.Selection(
        [
            ("hybrid_chatbot", "Hybrid: Chatbot menu then AI"),
            ("ai_only", "AI only (no welcome menu)"),
        ],
        string="Live Chat Mode",
        default="hybrid_chatbot",
        config_parameter="kashyap_ai_callcenter.livechat_mode",
        help="Hybrid shows a native Live Chat welcome menu (buttons) before "
             "handing off to the AI. AI only answers every message directly.",
    )
    ai_cc_chatbot_script_id = fields.Many2one(
        "chatbot.script",
        string="Welcome Chatbot Script",
        config_parameter="kashyap_ai_callcenter.chatbot_script_id",
        # L10 fix, 2026-08-05 audit: this field is a reference/reminder only - nothing in
        # this module reads kashyap_ai_callcenter.chatbot_script_id automatically. The old
        # wording ("It provides the welcome menu") read like this Settings field itself
        # wires the script in, which it does not - the admin still has to manually assign
        # it under Live Chat → Channels → Rules for it to take effect.
        help="Reference only - pick the chatbot script you use for the welcome menu here "
             "as a reminder, then assign that SAME script under Live Chat → Channels → "
             "Rules yourself. This field does not configure anything automatically.",
    )
    ai_cc_knowledge_enabled = fields.Boolean(
        string="Use Knowledge Documents",
        default=True,
        config_parameter="kashyap_ai_callcenter.knowledge_enabled",
        help="When enabled, the AI searches uploaded PDF/text knowledge "
             "documents and injects matching excerpts into each reply.",
    )
    ai_cc_knowledge_chunk_limit = fields.Integer(
        string="Knowledge Sections per Reply",
        default=8,
        config_parameter="kashyap_ai_callcenter.knowledge_chunk_limit",
        help="How many document sections to include in the AI context "
             "(higher = more accurate but slower and costlier).",
    )
    ai_cc_knowledge_direct_enabled = fields.Boolean(
        string="Knowledge Direct Replies (no LLM)",
        default=True,
        config_parameter="kashyap_ai_callcenter.knowledge_direct_enabled",
        help="When a knowledge document section matches strongly, reply "
             "instantly from that text without calling the LLM.",
    )
    ai_cc_knowledge_direct_min_score = fields.Integer(
        string="Knowledge Direct Reply Min. Score",
        default=3,
        config_parameter="kashyap_ai_callcenter.knowledge_direct_min_score",
        help="Minimum relevance score (token hits in the section) required "
             "to send a direct knowledge reply. Higher = stricter matching.",
    )
    ai_cc_data_access_enabled = fields.Boolean(
        string="Use Configurable Odoo Data Access",
        default=True,
        config_parameter="kashyap_ai_callcenter.data_access_enabled",
        help="Read customer-related records from Odoo models configured under "
             "AI Call Center → Configuration → AI Data Access.",
    )
    ai_cc_partner_notes_access_enabled = fields.Boolean(
        string="Expose Customer Notes & Tags to AI",
        config_parameter="kashyap_ai_callcenter.partner_notes_access_enabled",
        help="Lets the AI read this customer's internal Notes and Tags (e.g. VIP status, "
             "known issues) as extra context. Off by default for new installs — this data "
             "is only protected by a prompt instruction not to repeat it verbatim, not real "
             "access control. Toggling this off deactivates the 'Customer Profile Notes' "
             "AI Data Access entry; toggling on (re)activates it.",
    )
    ai_cc_quick_answer_enabled = fields.Boolean(
        string="Enable Quick Answers",
        default=True,
        config_parameter="kashyap_ai_callcenter.quick_answer_enabled",
        help="Priority 1: match predefined quick answers before knowledge or the LLM.",
    )
    ai_cc_livechat_typing_enabled = fields.Boolean(
        string="Show Typing Indicator (Live Chat)",
        default=True,
        config_parameter="kashyap_ai_callcenter.livechat_typing_enabled",
        help="Show the bot typing indicator while the AI is preparing a reply.",
    )
    ai_cc_instant_ack_enabled = fields.Boolean(
        string="Send Instant Acknowledgement",
        default=True,
        config_parameter="kashyap_ai_callcenter.instant_ack_enabled",
        help="Post a short holding message immediately before the AI reply (Live Chat).",
    )
    ai_cc_instant_ack_text = fields.Char(
        string="Instant Acknowledgement Text",
        default="Thanks for your message! Give me just a moment while I check our records for you.",
        config_parameter="kashyap_ai_callcenter.instant_ack_text",
    )
    ai_cc_reply_chunked = fields.Boolean(
        string="Send Long Replies in Parts",
        default=True,
        config_parameter="kashyap_ai_callcenter.reply_chunked",
        help="Split long AI replies into several chat bubbles with short pauses (Live Chat).",
    )
    ai_cc_reply_chunk_delay_ms = fields.Integer(
        string="Delay Between Message Parts (ms)",
        default=900,
        config_parameter="kashyap_ai_callcenter.reply_chunk_delay_ms",
        help="Pause between chunked Live Chat messages to simulate natural typing.",
    )
    ai_cc_reply_thinking_delay_ms = fields.Integer(
        string="Thinking Delay Before Reply (ms)",
        default=800,
        config_parameter="kashyap_ai_callcenter.reply_thinking_delay_ms",
        help="Minimum pause with the typing indicator before the AI posts each reply bubble.",
    )
    ai_cc_reply_typing_per_char_ms = fields.Integer(
        string="Typing Speed (ms per character)",
        default=18,
        config_parameter="kashyap_ai_callcenter.reply_typing_per_char_ms",
        help="Extra delay based on reply length so longer answers feel like they are being typed.",
    )
    ai_cc_reply_max_chars = fields.Integer(
        string="Max Characters per Chat Reply",
        default=280,
        config_parameter="kashyap_ai_callcenter.reply_max_chars",
        help="Every Live Chat / WhatsApp reply is capped at this length as one short message "
             "using complete sentences only. Paragraphs and long text are trimmed automatically.",
    )
    ai_cc_reply_language = fields.Char(
        string="Reply Language",
        compute="_compute_ai_cc_reply_language",
        help="AI replies are written in the company's language from "
             "Settings → Companies → [Your Company] → General Information → Language.",
    )
    ai_cc_reply_typewriter_enabled = fields.Boolean(
        string="Typewriter Effect on Screen",
        default=True,
        config_parameter="kashyap_ai_callcenter.reply_typewriter_enabled",
        help="Reveal each Live Chat reply character by character on the visitor's screen.",
    )
    ai_cc_reply_typewriter_ms = fields.Integer(
        string="Typewriter Speed (ms per character)",
        default=28,
        config_parameter="kashyap_ai_callcenter.reply_typewriter_ms",
        help="Delay between each character shown during the on-screen typewriter effect.",
    )
    ai_cc_active_llm_provider_id = fields.Many2one(
        "ai.callcenter.llm.provider",
        string="Active LLM Provider",
        domain="[('active', '=', True)]",
        help="The LLM provider used for AI replies. Configure multiple providers "
             "under AI Call Center → Configuration → LLM Providers and activate one.",
    )
    # Legacy settings fields kept for backward compatibility with older views /
    # cached settings forms. Values are synced with the active LLM provider record.
    ai_cc_provider = fields.Selection(
        PROVIDER_SELECTION,
        string="AI Provider",
        config_parameter="kashyap_ai_callcenter.provider",
    )
    ai_cc_api_key = fields.Char(
        string="API Key",
        config_parameter="kashyap_ai_callcenter.api_key",
    )
    ai_cc_api_endpoint = fields.Char(
        string="Custom / Self-hosted Endpoint",
        config_parameter="kashyap_ai_callcenter.api_endpoint",
    )
    ai_cc_model = fields.Char(
        string="Model",
        config_parameter="kashyap_ai_callcenter.model",
    )
    ai_cc_azure_endpoint = fields.Char(
        string="Azure Resource Endpoint",
        config_parameter="kashyap_ai_callcenter.azure_endpoint",
    )
    ai_cc_azure_deployment = fields.Char(
        string="Azure Deployment Name",
        config_parameter="kashyap_ai_callcenter.azure_deployment",
    )
    ai_cc_azure_api_version = fields.Char(
        string="Azure API Version",
        default="2024-08-01-preview",
        config_parameter="kashyap_ai_callcenter.azure_api_version",
    )
    ai_cc_openrouter_site_url = fields.Char(
        string="OpenRouter Site URL (optional)",
        config_parameter="kashyap_ai_callcenter.openrouter_site_url",
    )
    ai_cc_openrouter_app_name = fields.Char(
        string="OpenRouter App Name (optional)",
        default="Kashyap AI Call Center",
        config_parameter="kashyap_ai_callcenter.openrouter_app_name",
    )
    ai_cc_system_prompt = fields.Text(
        string="Business Knowledge / System Prompt",
        default=DEFAULT_SYSTEM_PROMPT,
        help="Describe your business, policies, and tone of voice. "
             "The AI must only answer from this text plus Odoo knowledge, products, and tickets.",
    )
    ai_cc_prompt_template_choice = fields.Selection(
        [
            ("generic", "Generic"),
            ("retail", "Retail / eCommerce"),
            ("support", "Technical Support"),
        ],
        string="Prompt Preset",
        default="generic",
        help="Pick a starting-point preset, then customize the prompt below to your business. "
             "Applying a preset overwrites the current prompt text (not saved until you click Save).",
    )

    def action_apply_prompt_template(self):
        self.ensure_one()
        self.ai_cc_system_prompt = SYSTEM_PROMPT_TEMPLATES.get(
            self.ai_cc_prompt_template_choice, DEFAULT_SYSTEM_PROMPT
        )

    ai_cc_livechat_persona = fields.Text(
        string="Live Chat Persona (optional)",
        help="Extra tone/style instructions appended to the system prompt only for Live Chat "
             "replies (e.g. more casual). Leave blank to use the same tone everywhere.",
    )
    ai_cc_whatsapp_persona = fields.Text(
        string="WhatsApp Persona (optional)",
        help="Extra tone/style instructions appended to the system prompt only for WhatsApp "
             "replies (e.g. shorter, more formal). Leave blank to use the same tone everywhere.",
    )
    ai_cc_confidence_threshold = fields.Float(
        string="Escalation Confidence Threshold",
        default=0.55,
        config_parameter="kashyap_ai_callcenter.confidence_threshold",
        help="If the AI's confidence in its answer/action falls below this "
             "value (0-1), the conversation is escalated to a human agent.",
    )
    ai_cc_daily_api_call_limit = fields.Integer(
        string="Daily LLM Call Budget",
        default=0,
        config_parameter="kashyap_ai_callcenter.daily_api_call_limit",
        help="Maximum LLM API calls per day across all conversations. Once reached, new "
             "messages are handed off to a human instead of calling the LLM. 0 = unlimited.",
    )
    ai_cc_rate_limit_per_minute = fields.Integer(
        string="Rate Limit (messages/min per customer)",
        default=0,
        config_parameter="kashyap_ai_callcenter.rate_limit_per_minute",
        help="Maximum inbound messages a single customer can send per minute before "
             "further messages are silently dropped (flood/abuse protection). "
             "0 = unlimited.",
    )
    ai_cc_bot_partner_id = fields.Many2one(
        "res.partner",
        string="AI Bot Identity (optional)",
        config_parameter="kashyap_ai_callcenter.bot_partner_id",
        help="Optional dedicated contact used as the sender for AI-authored messages, "
             "instead of impersonating whatever human is set as the channel's Live Chat "
             "operator. Leave blank to keep today's default (post as the operator).",
    )
    ai_cc_escalation_server_action_id = fields.Many2one(
        "ir.actions.server",
        string="Server Action on Escalation (optional)",
        config_parameter="kashyap_ai_callcenter.escalation_server_action_id",
        domain=[("model_id.model", "=", "ai.callcenter.conversation")],
        help="Optional: run a custom server action whenever a conversation is escalated to "
             "a human — e.g. create an activity, post to Slack/Teams via a webhook call, or "
             "any other automation you configure via Settings > Technical > Server Actions. "
             "The escalated conversation is available as the action's active record.",
    )
    ai_cc_sustained_negative_turns = fields.Integer(
        string="Sustained Negative Sentiment Turns",
        default=0,
        config_parameter="kashyap_ai_callcenter.sustained_negative_turns",
        help="Auto-escalate when the customer's tone reads negative for this many "
             "consecutive turns in a row. 0 = disabled (single-message frustration "
             "keywords still apply separately).",
    )
    ai_cc_handoff_summary_enabled = fields.Boolean(
        string="Generate Handoff Summary",
        default=False,
        config_parameter="kashyap_ai_callcenter.handoff_summary_enabled",
        help="When escalating to a human agent, ask the LLM for a short 2-3 sentence "
             "summary of the conversation so the agent doesn't have to re-read the thread. "
             "Costs one extra LLM call per escalation (not per message).",
    )
    ai_cc_answer_cache_enabled = fields.Boolean(
        string="Enable Answer Cache",
        default=False,
        config_parameter="kashyap_ai_callcenter.answer_cache_enabled",
        help="Cache generic (non-customer-specific) AI replies so a repeated FAQ-style "
             "question skips the LLM entirely. Only applies to general questions with no "
             "customer-specific data — never order/ticket/account-specific replies.",
    )
    ai_cc_answer_cache_ttl_hours = fields.Integer(
        string="Answer Cache TTL (hours)",
        default=24,
        config_parameter="kashyap_ai_callcenter.answer_cache_ttl_hours",
    )
    ai_cc_llm_timeout = fields.Integer(
        string="LLM Timeout (seconds)",
        default=30,
        config_parameter="kashyap_ai_callcenter.llm_timeout",
        help="Maximum time to wait for the LLM provider to respond before giving up and "
             "handing off to a human. Raise this if using a slower self-hosted model.",
    )
    ai_cc_auto_create_quote = fields.Boolean(
        string="Allow AI to auto-create Quotations",
        default=True,
        config_parameter="kashyap_ai_callcenter.auto_create_quote",
    )
    ai_cc_auto_create_ticket = fields.Boolean(
        string="Allow AI to auto-create Support Tickets",
        default=True,
        config_parameter="kashyap_ai_callcenter.auto_create_ticket",
    )
    ai_cc_quote_approval_limit = fields.Float(
        string="Require human approval above amount",
        default=0.0,
        config_parameter="kashyap_ai_callcenter.quote_approval_limit",
        help="If the untaxed amount of an AI-drafted quotation exceeds this "
             "value, it is kept in draft and flagged for human review "
             "instead of being sent automatically. Set to 0 to disable.",
    )
    ai_cc_support_team_id = fields.Many2one(
        "ai.callcenter.support.team",
        string="Default Support Team",
        config_parameter="kashyap_ai_callcenter.support_team_id",
    )
    ai_cc_failure_handoff_message = fields.Text(
        string="Failure Handoff Message",
        default=DEFAULT_FAILURE_HANDOFF_MESSAGE,
        help="Sent to the customer when the AI cannot reply (API error, timeout, etc.). "
             "The chat stays open and a human agent is requested when possible.",
    )
    ai_cc_closing_message_enabled = fields.Boolean(
        string="Send Closing Message",
        default=True,
        config_parameter="kashyap_ai_callcenter.closing_message_enabled",
        help="Send a message to the customer when an agent marks the conversation Resolved.",
    )
    ai_cc_closing_message = fields.Text(
        string="Closing Message",
        default=DEFAULT_CLOSING_MESSAGE,
        help="Sent to the customer when an agent marks the conversation Resolved.",
    )
    ai_cc_business_calendar_id = fields.Many2one(
        "resource.calendar", string="Business Hours Calendar",
        config_parameter="kashyap_ai_callcenter.business_calendar_id",
        help="When set, a new conversation started outside these hours shows the offline "
             "message once. The AI keeps answering regardless — only human agents are offline.",
    )
    ai_cc_offline_message = fields.Text(
        string="Offline / Away Message",
        default=DEFAULT_OFFLINE_MESSAGE,
        help="Shown once when a new conversation starts outside the business hours calendar.",
    )
    ai_cc_business_hours_ai_disabled = fields.Boolean(
        string="Disable AI Outside Business Hours",
        default=False,
        config_parameter="kashyap_ai_callcenter.business_hours_ai_disabled",
        help="When on (requires a Business Hours Calendar above), the AI stops answering "
             "entirely outside those hours and hands off to a human instead — rather than "
             "the default of the AI still answering with just an offline notice.",
    )
    ai_cc_ticket_auto_close_days = fields.Integer(
        string="Auto-close Stale Tickets After (days)",
        default=0,
        config_parameter="kashyap_ai_callcenter.ticket_auto_close_days",
        help="Automatically move a ticket to its team's closing stage after this many "
             "days with no activity. 0 = disabled.",
    )
    ai_cc_failure_forward_operator = fields.Boolean(
        string="Forward Live Chat to Agent on Failure",
        default=True,
        config_parameter="kashyap_ai_callcenter.failure_forward_operator",
        help="When the AI fails on Live Chat, try to invite an available human operator "
             "automatically. If none is online, the session stays open as 'Looking for help'.",
    )
    ai_cc_escalation_keywords = fields.Char(
        string="Force-Escalation Keywords",
        default="cancel my account,legal action,lawyer,refund immediately,fraud",
        config_parameter="kashyap_ai_callcenter.escalation_keywords",
        help="Comma-separated keywords/phrases that always trigger an "
             "immediate handoff to a human agent, regardless of AI confidence.",
    )
    ai_cc_frustration_keywords = fields.Char(
        string="Frustration Keywords",
        default="unacceptable,ridiculous,worst experience,terrible service,extremely frustrated,"
                "speak to a manager,this is a scam,ripped off,furious",
        config_parameter="kashyap_ai_callcenter.frustration_keywords",
        help="Comma-separated keywords/phrases that indicate a frustrated or angry customer "
             "and always trigger an immediate handoff, checked before the AI even replies.",
    )
    ai_cc_whatsapp_enabled = fields.Boolean(
        string="Enable WhatsApp Channel",
        config_parameter="kashyap_ai_callcenter.whatsapp_enabled",
        help="Enable inbound/outbound WhatsApp via Meta Cloud API webhook.",
    )
    ai_cc_whatsapp_api_url = fields.Char(
        string="WhatsApp API URL",
        default="https://graph.facebook.com/v21.0",
        config_parameter="kashyap_ai_callcenter.whatsapp_api_url",
    )
    ai_cc_whatsapp_phone_number_id = fields.Char(
        string="WhatsApp Phone Number ID",
        config_parameter="kashyap_ai_callcenter.whatsapp_phone_number_id",
    )
    ai_cc_whatsapp_access_token = fields.Char(
        string="WhatsApp Access Token",
        config_parameter="kashyap_ai_callcenter.whatsapp_access_token",
    )
    ai_cc_whatsapp_verify_token = fields.Char(
        string="WhatsApp Webhook Verify Token",
        config_parameter="kashyap_ai_callcenter.whatsapp_verify_token",
        help="Must match the verify token configured in your Meta app webhook.",
    )
    ai_cc_whatsapp_app_secret = fields.Char(
        string="WhatsApp App Secret",
        config_parameter="kashyap_ai_callcenter.whatsapp_app_secret",
        help="Meta App Secret (from your Facebook App's Basic Settings, not the access token) "
             "used to verify the X-Hub-Signature-256 header on inbound webhook requests. "
             "Leave empty to skip signature verification (not recommended in production).",
    )
    ai_cc_whatsapp_reengagement_template = fields.Char(
        string="WhatsApp Re-engagement Template Name (legacy)",
        config_parameter="kashyap_ai_callcenter.whatsapp_reengagement_template",
        help="Superseded by AI Call Center > Configuration > WhatsApp Templates — kept only "
             "as the one-time migration source for existing installs. New/changed values "
             "here are no longer used at runtime; manage templates in the list instead.",
    )
    ai_cc_embedding_enabled = fields.Boolean(
        string="Enable Semantic Search",
        config_parameter="kashyap_ai_callcenter.embedding_enabled",
        help="Also match customer questions to knowledge documents by meaning, not just "
             "shared words. Optional — knowledge matching works exactly as before if left "
             "off or unconfigured.",
    )
    ai_cc_embedding_provider = fields.Selection(
        [("api", "External API"), ("local", "Local Model (no API key)")],
        string="Embedding Provider",
        default="api",
        config_parameter="kashyap_ai_callcenter.embedding_provider",
        help="External API: call any OpenAI-compatible embeddings endpoint (needs a URL + key "
             "below). Local Model: generate embeddings on this server using a small open-source "
             "model (fastembed) — no external API call, no key needed, but the `fastembed` "
             "Python package must be installed (see requirements.txt). Response time impact is "
             "negligible either way — the embedding step is milliseconds against a chat reply "
             "that already takes 1-3+ seconds.",
    )
    ai_cc_embedding_api_url = fields.Char(
        string="Embedding API URL",
        default="https://api.openai.com/v1/embeddings",
        config_parameter="kashyap_ai_callcenter.embedding_api_url",
        help="Any OpenAI-compatible embeddings endpoint (OpenAI, Voyage, a self-hosted "
             "server, etc.).",
    )
    ai_cc_embedding_api_key = fields.Char(
        string="Embedding API Key",
        config_parameter="kashyap_ai_callcenter.embedding_api_key",
    )
    ai_cc_embedding_model = fields.Char(
        string="Embedding Model",
        default="text-embedding-3-small",
        config_parameter="kashyap_ai_callcenter.embedding_model",
        help="Model name for the External API provider only — see Local Model Name below "
             "for the Local provider (kept separate so switching providers never silently "
             "reuses an incompatible model name from the other one).",
    )
    ai_cc_embedding_model_local = fields.Char(
        string="Local Model Name",
        default="nomic-ai/nomic-embed-text-v1.5",
        config_parameter="kashyap_ai_callcenter.embedding_model_local",
        help="fastembed model identifier for the Local provider. Must be one of "
             "fastembed's supported models (TextEmbedding.list_supported_models()).",
    )
    ai_cc_knowledge_llm_rerank_enabled = fields.Boolean(
        string="Rerank Knowledge Matches with the Chat LLM",
        config_parameter="kashyap_ai_callcenter.knowledge_llm_rerank_enabled",
        help="Ask the already-configured chat LLM to judge which keyword-matched knowledge "
             "sections are most relevant, instead of (or alongside) plain keyword scoring. "
             "No separate API key needed — reuses your existing LLM provider. Adds one extra "
             "LLM call per message when triggered, so it's off by default.",
    )

    def _get_active_llm_provider(self):
        icp = self.env["ir.config_parameter"].sudo()
        active_id = icp.get_param("kashyap_ai_callcenter.active_llm_provider_id")
        Provider = self.env["ai.callcenter.llm.provider"].sudo()
        if active_id:
            provider = Provider.browse(int(active_id)).exists()
            if provider:
                return provider
        return Provider.get_active_provider()

    def _sync_legacy_llm_fields_from_provider(self, res, provider):
        if not provider:
            return res
        res.update({
            "ai_cc_provider": provider.provider,
            "ai_cc_api_key": provider.api_key,
            "ai_cc_api_endpoint": provider.api_endpoint,
            "ai_cc_model": provider.model,
            "ai_cc_azure_endpoint": provider.azure_endpoint,
            "ai_cc_azure_deployment": provider.azure_deployment,
            "ai_cc_azure_api_version": provider.azure_api_version,
            "ai_cc_openrouter_site_url": provider.openrouter_site_url,
            "ai_cc_openrouter_app_name": provider.openrouter_app_name,
            "ai_cc_active_llm_provider_id": provider.id,
        })
        return res

    @api.depends("company_id")
    def _compute_ai_cc_reply_language(self):
        engine = self.env["ai.callcenter.engine"]
        for settings in self:
            code, name = engine._resolve_company_language(settings.company_id)
            settings.ai_cc_reply_language = f"{name} ({code})"

    def _sync_provider_from_legacy_llm_fields(self):
        provider = self._get_active_llm_provider()
        if not provider:
            return
        provider.write({
            "provider": self.ai_cc_provider or provider.provider,
            "api_key": self.ai_cc_api_key or "",
            "api_endpoint": self.ai_cc_api_endpoint or "",
            "model": self.ai_cc_model or provider.model,
            "azure_endpoint": self.ai_cc_azure_endpoint or "",
            "azure_deployment": self.ai_cc_azure_deployment or "",
            "azure_api_version": self.ai_cc_azure_api_version or "2024-08-01-preview",
            "openrouter_site_url": self.ai_cc_openrouter_site_url or "",
            "openrouter_app_name": self.ai_cc_openrouter_app_name or "Kashyap AI Call Center",
        })

    @api.model
    def get_values(self):
        res = super().get_values()
        icp = self.env["ir.config_parameter"].sudo()
        res["ai_cc_system_prompt"] = icp.get_param(
            "kashyap_ai_callcenter.system_prompt",
            DEFAULT_SYSTEM_PROMPT,
        )
        res["ai_cc_failure_handoff_message"] = icp.get_param(
            "kashyap_ai_callcenter.failure_handoff_message",
            DEFAULT_FAILURE_HANDOFF_MESSAGE,
        )
        res["ai_cc_closing_message"] = icp.get_param(
            "kashyap_ai_callcenter.closing_message",
            DEFAULT_CLOSING_MESSAGE,
        )
        res["ai_cc_offline_message"] = icp.get_param(
            "kashyap_ai_callcenter.offline_message",
            DEFAULT_OFFLINE_MESSAGE,
        )
        res["ai_cc_livechat_persona"] = icp.get_param("kashyap_ai_callcenter.livechat_persona", "")
        res["ai_cc_whatsapp_persona"] = icp.get_param("kashyap_ai_callcenter.whatsapp_persona", "")
        provider = self._get_active_llm_provider()
        if provider:
            self._sync_legacy_llm_fields_from_provider(res, provider)
        else:
            active_id = icp.get_param("kashyap_ai_callcenter.active_llm_provider_id")
            res["ai_cc_active_llm_provider_id"] = int(active_id) if active_id else False
        return res

    def set_values(self):
        super().set_values()
        icp = self.env["ir.config_parameter"].sudo()
        # Live-toggle the "Customer Profile Notes" AI Data Access entry (if it exists)
        # to match this setting, so an admin can turn the exposure on/off at any time,
        # not just at first-install — _ensure_partner_notes_access only gates whether a
        # NEW one gets created, it doesn't touch an existing one.
        partner_notes_access = self.env["ai.callcenter.data.access"].sudo().with_context(
            active_test=False
        ).search([("model_name", "=", "res.partner")], limit=1)
        if partner_notes_access:
            partner_notes_access.active = bool(self.ai_cc_partner_notes_access_enabled)
        icp.set_param(
            "kashyap_ai_callcenter.system_prompt",
            self.ai_cc_system_prompt or "",
        )
        icp.set_param(
            "kashyap_ai_callcenter.failure_handoff_message",
            self.ai_cc_failure_handoff_message or "",
        )
        icp.set_param(
            "kashyap_ai_callcenter.closing_message",
            self.ai_cc_closing_message or "",
        )
        icp.set_param(
            "kashyap_ai_callcenter.offline_message",
            self.ai_cc_offline_message or "",
        )
        icp.set_param("kashyap_ai_callcenter.livechat_persona", self.ai_cc_livechat_persona or "")
        icp.set_param("kashyap_ai_callcenter.whatsapp_persona", self.ai_cc_whatsapp_persona or "")
        if self.ai_cc_embedding_enabled:
            if self.ai_cc_embedding_provider == "local":
                # Pre-warm here (on the admin's explicit save click) rather than on a real
                # customer's first message — the one-time model download/load cost lands on
                # the person who just turned this on, not a customer waiting for a reply.
                current_model = self.ai_cc_embedding_model_local or "nomic-ai/nomic-embed-text-v1.5"
                try:
                    self.env["ai.callcenter.knowledge.chunk"]._get_local_embedding_model(current_model)
                except ImportError:
                    raise UserError(_(
                        "Local embedding model selected, but the 'fastembed' Python package "
                        "isn't installed on this server. Add it (see requirements.txt) and try "
                        "again, or switch the Embedding Provider back to External API."
                    ))
            else:
                current_model = self.ai_cc_embedding_model or "text-embedding-3-small"
            # Backfill: knowledge chunks only get (re)embedded on their own create/write —
            # a chunk created before this feature was ever enabled, or under a different
            # provider/model, never gets one automatically otherwise. Without this, turning
            # embeddings on here silently does nothing for content that already exists.
            stale_chunks = self.env["ai.callcenter.knowledge.chunk"].sudo().search([
                "|", ("embedding", "=", False), ("embedding_model", "!=", current_model),
            ])
            if stale_chunks:
                stale_chunks._refresh_embeddings()
        if self.ai_cc_active_llm_provider_id:
            self.ai_cc_active_llm_provider_id.action_set_active()
            icp.set_param(
                "kashyap_ai_callcenter.active_llm_provider_id",
                str(self.ai_cc_active_llm_provider_id.id),
            )
            self._sync_provider_from_legacy_llm_fields()
        elif self.ai_cc_provider or self.ai_cc_api_key or self.ai_cc_model:
            self._sync_provider_from_legacy_llm_fields()

from odoo.addons.kashyap_ai_callcenter.models.log_utils import apply_method_logging

apply_method_logging(ResConfigSettings)
