# -*- coding: utf-8 -*-
"""Regression test, 2026-08-05 audit (L7): find_best_match summed the raw
keyword-occurrence count uncapped, while search_relevant already caps the identical
signal at _MAX_KEYWORD_SCORE (20) so a long chunk with repeated tokens can't out-rank
a short, precisely on-topic one purely on word count. find_best_match now applies the
same cap to the same signal, for consistency between the two "best chunk" entry
points."""
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestKeywordScoreCap(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Chunk = cls.env["ai.callcenter.knowledge.chunk"].sudo()
        cls.document = cls.env["ai.callcenter.knowledge.document"].sudo().create({
            "name": "Score Cap Test Doc", "content_type": "text", "state": "ready",
        })
        Document = cls.env["ai.callcenter.knowledge.document"]
        cls.other_docs = Document.search([("active", "=", True), ("id", "!=", cls.document.id)])
        cls.other_docs.write({"active": False})

    @classmethod
    def tearDownClass(cls):
        cls.other_docs.write({"active": True})
        super().tearDownClass()

    def test_repeated_token_score_is_capped(self):
        # "warranty" repeated 30x - raw occurrence count would be 30, well above the cap.
        chunk = self.Chunk.create({
            "document_id": self.document.id,
            "name": "Repeated Token Section",
            "content": "warranty " * 30,
            "chunk_type": "text",
        })
        best_chunk, score = self.Chunk.find_best_match("warranty", min_score=0)
        self.assertEqual(best_chunk, chunk)
        self.assertEqual(score, self.Chunk._MAX_KEYWORD_SCORE)
