# -*- coding: utf-8 -*-
"""Categories to group Quick Answers for admin organization (e.g. Hours, Shipping, Pricing, Returns)."""
from odoo import fields, models


class AICallcenterQuickAnswerCategory(models.Model):
    _name = "ai.callcenter.quick.answer.category"
    _description = "AI Call Center Quick Answer Category"
    _order = "name"

    name = fields.Char(required=True)
    color = fields.Integer()

    _name_uniq = models.Constraint(
        "UNIQUE(name)",
        "A category with this name already exists.",
    )
