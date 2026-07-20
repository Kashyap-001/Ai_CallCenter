# -*- coding: utf-8 -*-
from odoo import api, fields, models


class CrmStage(models.Model):
    _inherit = "crm.stage"

    ai_cc_intent_keys = fields.Char(
        string="AI Routed Intents",
        help="Comma-separated intent labels (e.g. \"pricing_inquiry,demo_request\") that "
             "should land a new AI-created lead directly in this stage. Leave blank to use "
             "the pipeline's normal default stage.",
    )

    @api.model
    def resolve_stage_for_intent(self, intent):
        """7.6 — map the AI's detected intent to a CRM stage, mirroring
        ai.callcenter.support.team.resolve_team_for_intent's pattern. Returns an empty
        recordset (not a fallback) when no stage opts in for this intent — callers should
        let crm.lead's own default stage apply in that case. crm.stage has no company_id
        (stages are shared/global in core CRM), so there's no company filter to apply."""
        intent = (intent or "").strip().lower()
        if not intent:
            return self.browse()
        for stage in self.search([("ai_cc_intent_keys", "!=", False)]):
            keys = {k.strip().lower() for k in (stage.ai_cc_intent_keys or "").split(",") if k.strip()}
            if intent in keys:
                return stage
        return self.browse()
