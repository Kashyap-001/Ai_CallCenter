# -*- coding: utf-8 -*-
from odoo import fields, models


class ImLivechatChannel(models.Model):
    _inherit = "im_livechat.channel"

    ai_cc_enabled = fields.Boolean(
        string="AI Agent Enabled",
        default=True,
        help="Uncheck to keep the AI agent out of this specific Live Chat widget "
             "(e.g. a VIP support channel), even while it's on globally in Settings.",
    )
