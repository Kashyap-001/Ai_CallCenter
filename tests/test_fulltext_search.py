# -*- coding: utf-8 -*-
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestFullTextSearch(TransactionCase):
    """Native Postgres full-text search (tsvector/GIN) — no vector DB, no external API."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        icp = cls.env["ir.config_parameter"].sudo()
        icp.set_param("pways_ai_callcenter.embedding_enabled", "False")
        icp.set_param("pways_ai_callcenter.knowledge_enabled", "True")
        cls.Chunk = cls.env["ai.callcenter.knowledge.chunk"].sudo()
        cls.document = cls.env["ai.callcenter.knowledge.document"].sudo().create({
            "name": "FTS Test Doc",
            "content_type": "text",
            "state": "ready",
        })
        # Isolate from any other real knowledge content already in this dev DB.
        Document = cls.env["ai.callcenter.knowledge.document"]
        cls.other_docs = Document.search([("active", "=", True), ("id", "!=", cls.document.id)])
        cls.other_docs.write({"active": False})

    @classmethod
    def tearDownClass(cls):
        cls.other_docs.write({"active": True})
        super().tearDownClass()

    def test_fts_column_and_index_exist(self):
        self.env.cr.execute("""
            SELECT column_name FROM information_schema.columns
            WHERE table_name = 'ai_callcenter_knowledge_chunk' AND column_name = 'fts'
        """)
        self.assertTrue(self.env.cr.fetchone())
        self.env.cr.execute("""
            SELECT indexname FROM pg_indexes
            WHERE tablename = 'ai_callcenter_knowledge_chunk'
              AND indexname = 'ai_callcenter_knowledge_chunk_fts_idx'
        """)
        self.assertTrue(self.env.cr.fetchone())

    def test_fts_matches_stemmed_plural_with_zero_literal_overlap(self):
        # Content only ever says "box" (singular) — the query's "boxes" is not a substring
        # of "box", so the ilike/keyword scorer can't find this chunk at all. Postgres
        # full-text stemming ("boxes" -> "box") is the only signal that can surface it.
        chunk = self.Chunk.create({
            "document_id": self.document.id,
            "name": "Packaging",
            "content": "Please repackage the item in its original box before shipping it back.",
            "chunk_type": "text",
        })
        results = self.Chunk.search_relevant("what do I put my boxes in", limit=5)
        self.assertIn(chunk, results)

    def test_fts_scores_empty_for_blank_query(self):
        self.assertEqual(self.Chunk._fts_scores(""), {})
        self.assertEqual(self.Chunk._fts_scores("   "), {})

    def test_fts_scores_respects_company_filter(self):
        other_company = self.env["res.company"].create({"name": "Other Co"})
        self.Chunk.create({
            "document_id": self.document.id,
            "name": "Other Company Section",
            "content": "Confidential pricing details for internal use.",
            "chunk_type": "text",
        })
        self.document.write({"company_id": other_company.id})
        scores = self.Chunk._fts_scores("confidential pricing", company_id=self.env.company.id)
        self.assertEqual(scores, {})
