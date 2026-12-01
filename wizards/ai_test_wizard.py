# -*- coding: utf-8 -*-
from odoo import fields, models


class AITestWizard(models.TransientModel):
    _name = "ai.callcenter.test.wizard"
    _description = "Test the AI Call Center Agent"

    partner_id = fields.Many2one(
        "res.partner", string="Simulate Customer",
        help="Optional customer used to include open tickets in the test context.",
    )
    test_message = fields.Text(
        string="Customer Message", required=True,
        help="Type a sample customer message to see how the AI would respond.",
    )
    ai_reply = fields.Text(
        string="AI Reply", readonly=True,
        help="Natural-language reply the AI would send to the customer.",
    )
    ai_intent = fields.Char(
        string="Detected Intent", readonly=True,
        help="Intent classification returned by the AI (e.g. sales_inquiry).",
    )
    ai_confidence = fields.Float(
        string="Confidence", readonly=True,
        help="Confidence score (0–1). Below your threshold would trigger escalation.",
    )

    def action_run_test(self):
        self.ensure_one()
        engine = self.env["ai.callcenter.engine"]
        config = engine._get_config()

        # Run a lightweight, non-persistent check: reuse the same building
        # blocks as process_incoming_message but without creating a real
        # conversation, so testing doesn't clutter production data.
        system_prompt = engine._build_system_prompt(config, self.test_message, self.partner_id)
        ai_data, llm_error = engine._call_llm(
            config, system_prompt, [{"role": "user", "content": self.test_message}],
            partner=self.partner_id,
        )
        if not ai_data:
            self.ai_reply = llm_error or "No response - check API key / network access / logs."
            return {"type": "ir.actions.do_nothing"}

        self.ai_reply = ai_data.get("reply")
        self.ai_intent = ai_data.get("intent")
        self.ai_confidence = ai_data.get("confidence") or 0.0
        return {
            "type": "ir.actions.act_window",
            "res_model": "ai.callcenter.test.wizard",
            "res_id": self.id,
            "view_mode": "form",
            "target": "new",
        }

from odoo.addons.kashyap_ai_callcenter.models.log_utils import apply_method_logging

apply_method_logging(AITestWizard)
