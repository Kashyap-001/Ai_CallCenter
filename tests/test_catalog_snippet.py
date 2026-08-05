# -*- coding: utf-8 -*-
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestCatalogSnippet(TransactionCase):
    """Catalog snippet must match the query, not return arbitrary saleable products."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.engine = cls.env["ai.callcenter.engine"]
        cls.matching = cls.env["product.product"].create({
            "name": "Wireless Mouse",
            "sale_ok": True,
        })
        cls.other = cls.env["product.product"].create({
            "name": "Office Chair",
            "sale_ok": True,
        })

    def test_query_matches_only_relevant_product(self):
        snippet = self.engine._build_catalog_snippet("Do you have a Wireless Mouse in stock?")
        self.assertIn("Wireless Mouse", snippet)
        self.assertNotIn("Office Chair", snippet)

    def test_no_match_falls_back_to_full_catalog(self):
        # Test-isolation fix, 2026-08-05 audit (M6): the fallback is
        # Product.search([("sale_ok", "=", True)], limit=15) — an unscoped search on a
        # shared dev DB. If 15+ other sale_ok products already exist, "Office Chair" can
        # get pushed out of the top-15 and this test flakes on DB content, not code
        # correctness. Same isolation pattern already established elsewhere in this
        # project (deactivate everything else, restore after).
        Product = self.env["product.product"]
        other_products = Product.search([
            ("sale_ok", "=", True), ("id", "not in", [self.matching.id, self.other.id]),
        ])
        other_products.write({"active": False})
        self.addCleanup(other_products.write, {"active": True})

        snippet = self.engine._build_catalog_snippet("What's the weather today?")
        self.assertIn("Wireless Mouse", snippet)
        self.assertIn("Office Chair", snippet)

    def test_stock_shown_only_when_field_available(self):
        snippet = self.engine._build_catalog_snippet("Wireless Mouse")
        has_stock_field = "qty_available" in self.env["product.product"]._fields
        if has_stock_field:
            self.assertIn("in stock:", snippet)
        else:
            self.assertNotIn("in stock:", snippet)

    def test_matches_by_sku(self):
        self.matching.default_code = "WM-100"
        snippet = self.engine._build_catalog_snippet("do you have WM-100 in stock?")
        self.assertIn("Wireless Mouse", snippet)
        self.assertNotIn("Office Chair", snippet)

    def test_matches_by_barcode(self):
        self.matching.barcode = "1234567890123"
        snippet = self.engine._build_catalog_snippet("looking for barcode 1234567890123")
        self.assertIn("Wireless Mouse", snippet)
        self.assertNotIn("Office Chair", snippet)
