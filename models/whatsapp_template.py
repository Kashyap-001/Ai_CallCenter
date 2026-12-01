# -*- coding: utf-8 -*-
from odoo import _, api, fields, models


class AICallcenterWhatsappTemplate(models.Model):
    _name = "ai.callcenter.whatsapp.template"
    _description = "AI Call Center WhatsApp Template"
    _order = "sequence, id"

    name = fields.Char(
        required=True,
        help="Internal label, e.g. Re-engagement (English) or Order Follow-up (Spanish).",
    )
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    template_name = fields.Char(
        required=True,
        help="Exact template name as approved in Meta WhatsApp Manager (e.g. reengagement_v1).",
    )
    language_code = fields.Char(
        required=True, default="en",
        help="WhatsApp template language code, e.g. en, en_US, es. Must match the "
             "language the template was approved in — not necessarily an Odoo lang code.",
    )
    variable_count = fields.Integer(
        default=0,
        help="Number of {{1}}, {{2}}... body variables this template expects. "
             "Informational only — the AI always sends its reply text as the single body "
             "variable today; use 0 for templates with no variables.",
    )
    is_reengagement_default = fields.Boolean(
        string="Use for 24h Window Re-engagement",
        help="When the customer service window has expired, this template is used to "
             "reach back out. Only one template should be marked default.",
    )
    company_id = fields.Many2one(
        "res.company", default=lambda self: self.env.company,
    )

    _template_name_lang_uniq = models.Constraint(
        "UNIQUE(template_name, language_code, company_id)",
        "A template with this name and language already exists.",
    )

    @api.constrains("is_reengagement_default", "company_id")
    def _check_single_reengagement_default(self):
        for template in self.filtered("is_reengagement_default"):
            sibling = self.search([
                ("is_reengagement_default", "=", True),
                ("company_id", "=", template.company_id.id),
                ("id", "!=", template.id),
            ], limit=1)
            if sibling:
                sibling.is_reengagement_default = False

    @api.model
    def _migrate_legacy_reengagement_template(self):
        """One-time migration from the old single ai_cc_whatsapp_reengagement_template
        Settings field into a real template record."""
        # LOW finding, 2026-08-10 audit: search_count([]) applies the default
        # active_test=True, so it counts 0 (and this "one-time" migration silently
        # re-fires, recreating a duplicate) if an admin has archived every template.
        if self.with_context(active_test=False).search_count([]):
            return
        icp = self.env["ir.config_parameter"].sudo()
        legacy_name = icp.get_param("kashyap_ai_callcenter.whatsapp_reengagement_template", "")
        if not legacy_name:
            return
        self.create({
            "name": _("Re-engagement (migrated from Settings)"),
            "template_name": legacy_name,
            "language_code": "en",
            "is_reengagement_default": True,
        })

    def get_reengagement_template(self, company_id=None):
        domain = [("is_reengagement_default", "=", True)]
        if company_id:
            domain.append(("company_id", "in", [company_id, False]))
        return self.search(domain, limit=1)
