# -*- coding: utf-8 -*-
import logging

_logger = logging.getLogger(__name__)


def post_init_hook(env):
    """Create default sale.order data access when Sales is installed."""
    if "sale.order" not in env:
        return
    Access = env["ai.callcenter.data.access"].sudo()
    if Access.search([("model_name", "=", "sale.order")], limit=1):
        return
    model = env["ir.model"].sudo().search([("model", "=", "sale.order")], limit=1)
    if not model:
        return
    Access.create({
        "name": "Customer Sales Orders",
        "sequence": 10,
        "model_id": model.id,
        "access_mode": "read",
        "partner_field": "partner_id",
        "domain_filter": "[('state', 'not in', ['cancel'])]",
        "search_limit": 5,
        "search_message_fields": "name,client_order_ref",
        "field_names": "name,state,amount_total,date_order,client_order_ref",
        "prompt_description": "Use for order status, quotation status, and order amount questions.",
    })
