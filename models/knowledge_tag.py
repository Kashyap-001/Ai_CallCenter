# -*- coding: utf-8 -*-
"""Free-form tags so any company can organize its own knowledge documents."""
from odoo import fields, models


class AICallcenterKnowledgeTag(models.Model):
    _name = "ai.callcenter.knowledge.tag"
    _description = "AI Call Center Knowledge Tag"
    _order = "name"

    name = fields.Char(required=True)
    color = fields.Integer()

    _name_uniq = models.Constraint(
        "UNIQUE(name)",
        "A tag with this name already exists.",
    )
