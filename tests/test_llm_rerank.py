# -*- coding: utf-8 -*-
"""LLM-as-judge knowledge reranking: an alternative to embeddings that reuses the
already-configured chat LLM instead of a separate embeddings API key."""
from unittest.mock import patch

from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestLlmRerank(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # Isolate from this shared dev DB's own live embedding settings (an admin may have
        # semantic search on for real use) — this test suite is specifically about the
        # LLM-rerank alternative and assumes plain keyword-based candidate ordering;
        # real embedding generation on these throwaway "Section N" chunks would otherwise
        # blend in a similarity score and silently change which candidate ranks first.
        icp = cls.env["ir.config_parameter"].sudo()
        icp.set_param("kashyap_ai_callcenter.embedding_enabled", "False")
        cls.engine = cls.env["ai.callcenter.engine"]
        cls.document = cls.env["ai.callcenter.knowledge.document"].sudo().create({
            "name": "Rerank Test Doc",
            "content_type": "text",
            "state": "ready",
        })
        cls.Chunk = cls.env["ai.callcenter.knowledge.chunk"].sudo()
        # 4 candidates — more than a typical limit of 2, so reranking has something to do.
        cls.chunks = cls.Chunk.create([
            {"document_id": cls.document.id, "name": f"Section {i}", "content": f"Content {i}",
             "chunk_type": "text"}
            for i in range(4)
        ])
        cls.config = {"provider": "opencode", "api_key": "test-key", "model": "test-model"}

    def test_rerank_returns_all_when_under_limit(self):
        result = self.engine._rerank_chunks_with_llm(self.chunks[:2], "query", self.config, limit=5)
        self.assertEqual(result, self.chunks[:2])

    def test_rerank_reorders_by_llm_judgment(self):
        # LLM picks indices 2 and 0, in that order — result should follow that order.
        with patch.object(
            type(self.engine), "_call_llm",
            return_value=({"relevant_ids": [2, 0]}, None),
        ):
            result = self.engine._rerank_chunks_with_llm(self.chunks, "query", self.config, limit=2)
        self.assertEqual(list(result.ids), [self.chunks[2].id, self.chunks[0].id])

    def test_rerank_falls_back_on_llm_error(self):
        with patch.object(type(self.engine), "_call_llm", return_value=(None, "API error")):
            result = self.engine._rerank_chunks_with_llm(self.chunks, "query", self.config, limit=2)
        self.assertEqual(list(result.ids), list(self.chunks[:2].ids))

    def test_rerank_uses_a_tight_deadline_not_the_main_calls_full_retry_budget(self):
        # Real production incident, 2026-08-03: this optional call shared the main reply
        # call's full retry budget, and the two stacking together exceeded Odoo's own cron
        # job time limit, force-killing the whole worker mid-transaction. It already falls
        # back gracefully on any failure, so it must ask for a short deadline, not the
        # default ~80s one the main reply call gets.
        with patch.object(
            type(self.engine), "_call_llm", return_value=({"relevant_ids": [0]}, None),
        ) as mock_call_llm:
            self.engine._rerank_chunks_with_llm(self.chunks, "query", self.config, limit=2)
        self.assertEqual(mock_call_llm.call_args.kwargs.get("deadline_seconds"), 15)

    def test_rerank_falls_back_on_malformed_response(self):
        with patch.object(
            type(self.engine), "_call_llm",
            return_value=({"reply": "not the expected shape"}, None),
        ):
            result = self.engine._rerank_chunks_with_llm(self.chunks, "query", self.config, limit=2)
        self.assertEqual(list(result.ids), list(self.chunks[:2].ids))

    def test_rerank_ignores_out_of_range_ids(self):
        with patch.object(
            type(self.engine), "_call_llm",
            return_value=({"relevant_ids": [99, 1, "not-a-number"]}, None),
        ):
            result = self.engine._rerank_chunks_with_llm(self.chunks, "query", self.config, limit=2)
        self.assertEqual(list(result.ids), [self.chunks[1].id])

    def test_knowledge_llm_rerank_enabled_defaults_off(self):
        # Isolate from this shared dev DB's own live setting (an admin may have it on for
        # real use) — this test is specifically about the fallback when the param is unset.
        icp = self.env["ir.config_parameter"].sudo()
        key = "kashyap_ai_callcenter.knowledge_llm_rerank_enabled"
        previous = icp.get_param(key)
        icp.search([("key", "=", key)]).unlink()
        self.addCleanup(lambda: icp.set_param(key, previous) if previous is not None else None)

        config = self.engine._get_config()
        self.assertFalse(config["knowledge_llm_rerank_enabled"])

    def test_build_knowledge_snippet_uses_wider_fetch_when_rerank_enabled(self):
        icp = self.env["ir.config_parameter"].sudo()
        icp.set_param("kashyap_ai_callcenter.knowledge_llm_rerank_enabled", "True")
        icp.set_param("kashyap_ai_callcenter.knowledge_chunk_limit", "2")
        try:
            config = self.engine._get_config()
            self.assertTrue(config["knowledge_llm_rerank_enabled"])
            with patch.object(
                type(self.engine), "_call_llm",
                return_value=({"relevant_ids": [0]}, None),
            ) as mock_call:
                snippet = self.engine._build_knowledge_snippet("Content", config)
            mock_call.assert_called_once()
            self.assertIn("Section 0", snippet)
        finally:
            icp.set_param("kashyap_ai_callcenter.knowledge_llm_rerank_enabled", "False")
