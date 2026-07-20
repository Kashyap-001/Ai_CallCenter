# -*- coding: utf-8 -*-
from odoo import api, models


class RatingRating(models.Model):
    _inherit = "rating.rating"

    @api.model_create_multi
    def create(self, vals_list):
        ratings = super().create(vals_list)
        channel_ratings = ratings.filtered(lambda r: r.res_model == "discuss.channel")
        if channel_ratings:
            conversations = self.env["ai.callcenter.conversation"].sudo().search(
                [("channel_id", "in", channel_ratings.mapped("res_id"))]
            )
            conversation_by_channel = {c.channel_id.id: c for c in conversations}
            for rating in channel_ratings:
                conversation = conversation_by_channel.get(rating.res_id)
                if conversation:
                    conversation.csat_rating = rating.rating
        return ratings
