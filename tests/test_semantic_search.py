# -*- coding: utf-8 -*-
from unittest.mock import patch

from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestSemanticSearch(TransactionCase):
    """Embedding storage, cosine similarity, hybrid search_relevant blending, and tags."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        icp = cls.env["ir.config_parameter"].sudo()
        icp.set_param("kashyap_ai_callcenter.embedding_enabled", "True")
        icp.set_param("kashyap_ai_callcenter.embedding_provider", "api")
        icp.set_param("kashyap_ai_callcenter.embedding_api_url", "https://example.test/embeddings")
        icp.set_param("kashyap_ai_callcenter.embedding_api_key", "test-key")
        icp.set_param("kashyap_ai_callcenter.embedding_model", "test-embed-model")
        icp.set_param("kashyap_ai_callcenter.knowledge_enabled", "True")
        cls.Chunk = cls.env["ai.callcenter.knowledge.chunk"].sudo()
        cls.document = cls.env["ai.callcenter.knowledge.document"].sudo().create({
            "name": "Test Doc",
            "content_type": "text",
            "state": "ready",
        })

    def test_cosine_similarity(self):
        self.assertAlmostEqual(self.Chunk._cosine_similarity([1, 0], [1, 0]), 1.0)
        self.assertAlmostEqual(self.Chunk._cosine_similarity([1, 0], [0, 1]), 0.0)
        self.assertEqual(self.Chunk._cosine_similarity([], [1]), 0.0)
        self.assertEqual(self.Chunk._cosine_similarity([1, 2], [1]), 0.0)

    def test_embedding_disabled_skips_api_call(self):
        icp = self.env["ir.config_parameter"].sudo()
        icp.set_param("kashyap_ai_callcenter.embedding_enabled", "False")
        with patch.object(type(self.Chunk), "_generate_embeddings_batch") as mock_batch:
            chunk = self.Chunk.create({
                "document_id": self.document.id,
                "name": "Section",
                "content": "Some content",
                "chunk_type": "text",
            })
        mock_batch.assert_not_called()
        self.assertFalse(chunk.embedding)
        icp.set_param("kashyap_ai_callcenter.embedding_enabled", "True")

    def test_embedding_generated_on_create(self):
        with patch.object(
            type(self.Chunk), "_generate_embeddings_batch", return_value=[[0.1, 0.2, 0.3]]
        ):
            chunk = self.Chunk.create({
                "document_id": self.document.id,
                "name": "Return Policy",
                "content": "You can return any item within 30 days for a full refund.",
                "chunk_type": "text",
            })
        self.assertEqual(chunk.embedding, "[0.1, 0.2, 0.3]")
        self.assertEqual(chunk.embedding_model, "test-embed-model")

    def test_embedding_regenerated_on_content_write(self):
        with patch.object(
            type(self.Chunk), "_generate_embeddings_batch", return_value=[[0.1, 0.2, 0.3]]
        ):
            chunk = self.Chunk.create({
                "document_id": self.document.id,
                "name": "Return Policy",
                "content": "Original text",
                "chunk_type": "text",
            })
        with patch.object(
            type(self.Chunk), "_generate_embeddings_batch", return_value=[[0.9, 0.9, 0.9]]
        ) as mock_batch:
            chunk.write({"content": "Updated text"})
        mock_batch.assert_called_once()
        self.assertEqual(chunk.embedding, "[0.9, 0.9, 0.9]")

    def test_search_relevant_matches_paraphrase_via_embedding_only(self):
        # This chunk shares zero literal words with the query below — only
        # findable through embedding similarity, not the keyword path.
        with patch.object(
            type(self.Chunk), "_generate_embeddings_batch", return_value=[[1.0, 0.0, 0.0]]
        ):
            chunk = self.Chunk.create({
                "document_id": self.document.id,
                "name": "Return Policy",
                "content": "Send unwanted merchandise back within a month for reimbursement.",
                "chunk_type": "text",
            })
            results = self.Chunk.search_relevant("how do I get my money back", limit=5)
        self.assertIn(chunk, results)

    def test_search_relevant_keyword_path_unaffected_when_embeddings_off(self):
        # Isolate from any other knowledge documents already in the DB (e.g. real content an
        # admin has uploaded) so this test's own fixture is the only candidate match.
        Document = self.env["ai.callcenter.knowledge.document"]
        other_docs = Document.search([("active", "=", True), ("id", "!=", self.document.id)])
        other_docs.write({"active": False})
        self.addCleanup(other_docs.write, {"active": True})

        icp = self.env["ir.config_parameter"].sudo()
        icp.set_param("kashyap_ai_callcenter.embedding_enabled", "False")
        chunk = self.Chunk.create({
            "document_id": self.document.id,
            "name": "Shipping",
            "content": "Standard shipping takes five business days.",
            "chunk_type": "text",
        })
        results = self.Chunk.search_relevant("how long does shipping take", limit=5)
        self.assertIn(chunk, results)
        icp.set_param("kashyap_ai_callcenter.embedding_enabled", "True")

    def test_search_relevant_ignores_chunks_embedded_under_a_stale_model(self):
        """Regression test, 2026-08-05 audit (M5): a chunk whose stored embedding_model
        no longer matches the currently configured model must not be blended into
        ranking at query time, even if its vector happens to share the query's
        dimension. Only the Settings-save backfill used to catch this - the query path
        itself had no guard."""
        Document = self.env["ai.callcenter.knowledge.document"]
        other_docs = Document.search([("active", "=", True), ("id", "!=", self.document.id)])
        other_docs.write({"active": False})
        self.addCleanup(other_docs.write, {"active": True})

        with patch.object(
            type(self.Chunk), "_generate_embeddings_batch", return_value=[[1.0, 0.0, 0.0]]
        ):
            stale_chunk = self.Chunk.create({
                "document_id": self.document.id,
                "name": "Stale Model Chunk",
                # Shares zero literal words with the query - only findable (wrongly) via
                # the embedding-similarity path.
                "content": "Unrelated wording with no shared terms whatsoever.",
                "chunk_type": "text",
            })
        # Simulate a leftover chunk from a provider/model switch that never got
        # backfilled (e.g. changed outside the Settings UI) - same vector, stale label.
        stale_chunk.write({"embedding_model": "some-old-retired-model"})

        with patch.object(
            type(self.Chunk), "_generate_embeddings_batch", return_value=[[1.0, 0.0, 0.0]]
        ):
            results = self.Chunk.search_relevant("totally different search text", limit=5)
        self.assertNotIn(stale_chunk, results)

    def test_option_chunks_never_get_embeddings_generated(self):
        """Regression test, 2026-08-05 audit (L6): option-type chunks are permanently
        excluded from every embedding-search domain (they're matched by
        find_option_match's exact-key lookup instead), so generating an embedding for
        one was pure wasted cost. Confirms _refresh_embeddings now skips them."""
        with patch.object(
            type(self.Chunk), "_generate_embeddings_batch",
            side_effect=AssertionError("must not be called for option chunks"),
        ):
            chunk = self.Chunk.create({
                "document_id": self.document.id,
                "name": "Option 1", "content": "Pricing information",
                "chunk_type": "option", "option_key": "1",
            })
        self.assertFalse(chunk.embedding)

    def test_tag_assignment(self):
        Tag = self.env["ai.callcenter.knowledge.tag"].sudo()
        tag = Tag.create({"name": "Shipping Topic"})
        self.document.write({"tag_ids": [(4, tag.id)]})
        self.assertIn(tag, self.document.tag_ids)
