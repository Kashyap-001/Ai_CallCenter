# -*- coding: utf-8 -*-
from odoo import fields, models


class AICallcenterAutomationRule(models.Model):
    _name = "ai.callcenter.automation.rule"
    _description = "AI Call Center Automation Rule"
    _order = "sequence, id"

    name = fields.Char(required=True)
    sequence = fields.Integer(default=10, help="Lower numbers are checked first.")
    active = fields.Boolean(default=True)
    intent_keys = fields.Char(
        string="Match Intents",
        help="Comma-separated intent labels (e.g. \"complaint,refund_request\"). "
             "Leave blank to match any intent.",
    )
    confidence_below = fields.Float(
        string="Confidence Below",
        help="Only match when the AI's confidence is below this value (0-1). "
             "Leave 0 to not condition on a lower bound.",
    )
    confidence_above = fields.Float(
        string="Confidence Above",
        help="Only match when the AI's confidence is above this value (0-1). "
             "Leave 0 to not condition on an upper bound.",
    )
    action = fields.Selection(
        [("escalate", "Escalate to Human"), ("server_action", "Run Server Action")],
        required=True, default="escalate",
    )
    server_action_id = fields.Many2one(
        "ir.actions.server", string="Server Action",
        domain=[("model_id.model", "=", "ai.callcenter.conversation")],
        help="Required when Action is \"Run Server Action\". The matched conversation "
             "is available as the action's active record.",
    )
    company_id = fields.Many2one(
        "res.company", default=lambda self: self.env.company,
    )

    def _matches(self, intent, confidence):
        self.ensure_one()
        if self.intent_keys:
            keys = {k.strip().lower() for k in self.intent_keys.split(",") if k.strip()}
            if (intent or "").strip().lower() not in keys:
                return False
        if self.confidence_below and confidence >= self.confidence_below:
            return False
        if self.confidence_above and confidence <= self.confidence_above:
            return False
        return True

    def find_matching_rule(self, intent, confidence, company_id=None):
        domain = []
        if company_id:
            domain.append(("company_id", "in", [company_id, False]))
        for rule in self.search(domain):
            if rule._matches(intent, confidence):
                return rule
        return self.browse()

    def _apply(self, conversation):
        """Run this rule's configured action against the matched conversation.

        Deliberately has no "escalate" branch: the one real caller (ai_engine.py's
        process_incoming_message) never calls _apply() for an escalate-type rule — it
        defers to the shared action-dispatch block instead, so escalation only ever
        happens once, through the one code path that also delivers the hand-off message.
        A future caller invoking _apply() unconditionally for an escalate-type rule
        should get a clear no-op here, not a second, uncoordinated escalate() call.
        """
        self.ensure_one()
        if self.action == "server_action" and self.server_action_id:
            self.server_action_id.with_context(
                active_model=conversation._name, active_id=conversation.id, active_ids=conversation.ids
            ).run()
