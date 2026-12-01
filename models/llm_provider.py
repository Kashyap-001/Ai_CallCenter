# -*- coding: utf-8 -*-
from odoo import _, api, fields, models
from odoo.exceptions import UserError

PROVIDER_SELECTION = [
    ("anthropic", "Anthropic (Claude)"),
    ("openai", "OpenAI (GPT)"),
    ("google", "Google (Gemini)"),
    ("azure_openai", "Azure OpenAI"),
    ("openrouter", "OpenRouter"),
    ("opencode", "OpenCode Zen"),
    ("custom", "Custom / Self-hosted (OpenAI-compatible)"),
]

DEFAULT_MODELS = {
    "anthropic": "claude-sonnet-4-5",
    "openai": "gpt-4.1",
    "google": "gemini-2.5-flash",
    "azure_openai": "gpt-4.1",
    "openrouter": "anthropic/claude-sonnet-4.5",
    "opencode": "claude-sonnet-4-5",
    "custom": "llama3",
}


class AICallcenterLlmProvider(models.Model):
    _name = "ai.callcenter.llm.provider"
    _description = "AI Call Center LLM Provider"
    _order = "sequence, name, id"

    name = fields.Char(
        required=True,
        help="Label shown in settings, e.g. Production Claude or Dev OpenAI.",
    )
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    is_active = fields.Boolean(
        string="Active Provider",
        default=False,
        help="Only one provider can be active per company. The active provider "
             "is used for all AI replies.",
    )
    provider = fields.Selection(
        selection=PROVIDER_SELECTION,
        string="Provider Type",
        required=True,
        default="anthropic",
    )
    api_key = fields.Char(
        string="API Key",
        help="Not required for a custom endpoint without authentication (e.g. local Ollama).",
    )
    model = fields.Char(
        string="Model",
        default="claude-sonnet-4-5",
        help="Model identifier sent to the provider API.",
    )
    api_endpoint = fields.Char(
        string="Custom Endpoint URL",
        help="OpenAI-compatible /chat/completions URL. Only for Custom / Self-hosted.",
    )
    azure_endpoint = fields.Char(string="Azure Resource Endpoint")
    azure_deployment = fields.Char(string="Azure Deployment Name")
    azure_api_version = fields.Char(
        string="Azure API Version",
        default="2024-08-01-preview",
    )
    openrouter_site_url = fields.Char(string="OpenRouter Site URL (optional)")
    openrouter_app_name = fields.Char(
        string="OpenRouter App Name (optional)",
        default="Kashyap AI Call Center",
    )
    company_id = fields.Many2one(
        "res.company",
        string="Company",
        default=lambda self: self.env.company,
    )
    note = fields.Text(string="Notes")

    @api.onchange("provider")
    def _onchange_provider(self):
        if self.provider and not self.model:
            self.model = DEFAULT_MODELS.get(self.provider, "")

    # Deliberately no @api.constrains guarding "only one active per company" here -
    # real bug found 2026-07-22: an ORM constrains method validates synchronously right
    # after super().create()/write(), which runs BEFORE this model's own create()/write()
    # overrides below get a chance to call _deactivate_siblings() and turn the other
    # record off. That made the single most common real workflow - activating a second
    # provider while a first one is already active - always raise, even via the intended
    # action_set_active() button. _deactivate_siblings() below is what actually
    # maintains the "only one active" invariant end-to-end; it doesn't need (and can't
    # coexist with) a separate constraint checked at the wrong point in the write cycle.

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        for record in records:
            if record.is_active:
                record._deactivate_siblings()
            elif not self.search_count([("is_active", "=", True)]):
                record.write({"is_active": True})
        return records

    def write(self, vals):
        res = super().write(vals)
        if vals.get("is_active"):
            self._deactivate_siblings()
        return res

    def _deactivate_siblings(self):
        for provider in self.filtered("is_active"):
            siblings = self.search(
                [
                    ("is_active", "=", True),
                    ("id", "!=", provider.id),
                    ("company_id", "=", provider.company_id.id),
                ]
            )
            siblings.write({"is_active": False})
            self.env["ir.config_parameter"].sudo().set_param(
                "kashyap_ai_callcenter.active_llm_provider_id",
                str(provider.id),
            )

    def action_set_active(self):
        self.ensure_one()
        self.write({"is_active": True})
        return True

    def action_test_connection(self):
        self.ensure_one()
        if not self.model:
            raise UserError(_("Set a model name before testing the connection."))
        config = self.to_engine_config()
        engine = self.env["ai.callcenter.engine"]
        reply = engine._test_llm_connection(config)
        preview = (reply or "").strip().replace("\n", " ")
        if len(preview) > 120:
            preview = preview[:117] + "..."
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": _("Connection successful"),
                "message": _(
                    "Provider “%(name)s” responded using model “%(model)s”. "
                    "Sample reply: %(reply)s"
                )
                % {
                    "name": self.name,
                    "model": self.model,
                    "reply": preview or _("OK"),
                },
                "type": "success",
                "sticky": False,
            },
        }

    def to_engine_config(self):
        """Return LLM-related keys expected by ai.callcenter.engine._call_llm."""
        self.ensure_one()
        return {
            "provider": self.provider,
            "api_key": self.api_key or "",
            "api_endpoint": self.api_endpoint or "",
            "model": self.model or DEFAULT_MODELS.get(self.provider, ""),
            "azure_endpoint": self.azure_endpoint or "",
            "azure_deployment": self.azure_deployment or "",
            "azure_api_version": self.azure_api_version or "2024-08-01-preview",
            "openrouter_site_url": self.openrouter_site_url or "",
            "openrouter_app_name": self.openrouter_app_name or "Kashyap AI Call Center",
            "llm_provider_id": self.id,
            "llm_provider_name": self.name,
        }

    @api.model
    def get_active_provider(self, company_id=None):
        company_id = company_id or self.env.company.id
        provider = self.search(
            [
                ("is_active", "=", True),
                ("active", "=", True),
                ("company_id", "=", company_id),
            ],
            limit=1,
        )
        if not provider:
            provider = self.search(
                [("is_active", "=", True), ("active", "=", True)],
                limit=1,
                order="sequence, id",
            )
        return provider

    @api.model
    def _migrate_legacy_config(self):
        """Create a provider record from legacy Settings (ir.config_parameter) values."""
        # LOW finding, 2026-08-10 audit: search_count([]) applies the default
        # active_test=True, so it counts 0 (and this "one-time" migration silently
        # re-fires) if an admin has archived every provider record - e.g. temporarily
        # disabling AI by archiving rather than using the master switch.
        if self.with_context(active_test=False).search_count([]):
            return
        icp = self.env["ir.config_parameter"].sudo()
        provider_type = icp.get_param("kashyap_ai_callcenter.provider", "anthropic")
        self.create(
            {
                "name": _("Default (migrated from Settings)"),
                "provider": provider_type,
                "api_key": icp.get_param("kashyap_ai_callcenter.api_key", ""),
                "model": icp.get_param(
                    "kashyap_ai_callcenter.model",
                    DEFAULT_MODELS.get(provider_type, "claude-sonnet-4-5"),
                ),
                "api_endpoint": icp.get_param("kashyap_ai_callcenter.api_endpoint", ""),
                "azure_endpoint": icp.get_param("kashyap_ai_callcenter.azure_endpoint", ""),
                "azure_deployment": icp.get_param(
                    "kashyap_ai_callcenter.azure_deployment", ""
                ),
                "azure_api_version": icp.get_param(
                    "kashyap_ai_callcenter.azure_api_version", "2024-08-01-preview"
                ),
                "openrouter_site_url": icp.get_param(
                    "kashyap_ai_callcenter.openrouter_site_url", ""
                ),
                "openrouter_app_name": icp.get_param(
                    "kashyap_ai_callcenter.openrouter_app_name", "Kashyap AI Call Center"
                ),
                "is_active": True,
            }
        )

from odoo.addons.kashyap_ai_callcenter.models.log_utils import apply_method_logging

apply_method_logging(AICallcenterLlmProvider)
