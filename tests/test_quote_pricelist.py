# -*- coding: utf-8 -*-
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestQuotePricelist(TransactionCase):
    """3.4 Pricelist-aware quotes — sale.order/order_line pricelist_id/price_unit are
    computed fields keyed off partner_id, so _create_quote gets this for free from
    Odoo core. This test locks that in so a future refactor of _create_quote that
    explicitly sets price_unit (bypassing the compute) would be caught."""

    def test_create_quote_applies_customer_pricelist(self):
        pricelist = self.env["product.pricelist"].create({
            "name": "10% Off Test Pricelist",
            "item_ids": [(0, 0, {
                "compute_price": "percentage",
                "percent_price": 10,
                "applied_on": "3_global",
            })],
        })
        partner = self.env["res.partner"].create({
            "name": "Pricelist Quote Customer",
            "property_product_pricelist": pricelist.id,
        })
        product = self.env["product.product"].create({
            "name": "Quote Test Widget", "list_price": 100.0, "sale_ok": True,
        })
        conversation = self.env["ai.callcenter.conversation"].sudo().create({
            "partner_id": partner.id, "channel_type": "livechat",
        })
        engine = self.env["ai.callcenter.engine"].sudo()
        config = {"quote_approval_limit": 0}
        order = engine._create_quote(
            conversation, partner, config,
            [{"product_name": "Quote Test Widget", "quantity": 1}],
        )
        self.assertTrue(order)
        self.assertEqual(order.pricelist_id, pricelist)
        self.assertEqual(order.order_line[0].price_unit, 90.0)
