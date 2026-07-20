# -*- coding: utf-8 -*-
from odoo import fields, models


class AICallcenterSupportCategory(models.Model):
    _name = "ai.callcenter.support.category"
    _description = "AI Call Center Support Ticket Category"
    _order = "sequence, name"

    name = fields.Char(required=True, translate=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one(
        "res.company", default=lambda self: self.env.company,
    )

    _name_uniq = models.Constraint(
        "UNIQUE(name, company_id)",
        "A category with this name already exists.",
    )
