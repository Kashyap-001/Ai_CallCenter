# -*- coding: utf-8 -*-
from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestLocalEmbeddingProvider(TransactionCase):
    """Local (fastembed) embedding provider — additive alongside the existing external-API
    option. These tests mock the local-generation boundary; they never need the real
    ONNX model (slow, network-dependent, not appropriate for the automated suite)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        icp = cls.env["ir.config_parameter"].sudo()
        icp.set_param("kashyap_ai_callcenter.embedding_enabled", "True")
        icp.set_param("kashyap_ai_callcenter.knowledge_enabled", "True")
        cls.Chunk = cls.env["ai.callcenter.knowledge.chunk"].sudo()

    def setUp(self):
        super().setUp()
        icp = self.env["ir.config_parameter"].sudo()
        icp.set_param("kashyap_ai_callcenter.embedding_provider", "api")
        icp.set_param("kashyap_ai_callcenter.embedding_api_url", "https://example.test/embeddings")
        icp.set_param("kashyap_ai_callcenter.embedding_api_key", "test-key")
        icp.set_param("kashyap_ai_callcenter.embedding_model", "")
        icp.set_param("kashyap_ai_callcenter.embedding_model_local", "")

    def test_default_provider_is_api_unchanged_behavior(self):
        config = self.Chunk._get_embedding_config()
        self.assertEqual(config["provider"], "api")
        self.assertEqual(config["model"], "text-embedding-3-small")
        self.assertEqual(config["url"], "https://example.test/embeddings")

    def test_local_provider_needs_no_url_or_key(self):
        icp = self.env["ir.config_parameter"].sudo()
        icp.set_param("kashyap_ai_callcenter.embedding_provider", "local")
        icp.set_param("kashyap_ai_callcenter.embedding_api_url", "")
        icp.set_param("kashyap_ai_callcenter.embedding_api_key", "")
        config = self.Chunk._get_embedding_config()
        self.assertEqual(config["provider"], "local")
        self.assertEqual(config["model"], "nomic-ai/nomic-embed-text-v1.5")

    def test_local_provider_respects_explicit_model_override(self):
        icp = self.env["ir.config_parameter"].sudo()
        icp.set_param("kashyap_ai_callcenter.embedding_provider", "local")
        icp.set_param("kashyap_ai_callcenter.embedding_model_local", "BAAI/bge-small-en-v1.5")
        config = self.Chunk._get_embedding_config()
        self.assertEqual(config["model"], "BAAI/bge-small-en-v1.5")

    def test_switching_to_local_never_inherits_the_api_providers_model_name(self):
        """Regression test: caught live during manual verification (2026-07-22) — the API
        provider's model name ('text-embedding-3-small') must never leak into the local
        provider's model resolution just because both used to share one config key."""
        icp = self.env["ir.config_parameter"].sudo()
        icp.set_param("kashyap_ai_callcenter.embedding_model", "text-embedding-3-small")
        icp.set_param("kashyap_ai_callcenter.embedding_provider", "local")
        config = self.Chunk._get_embedding_config()
        self.assertEqual(config["model"], "nomic-ai/nomic-embed-text-v1.5")
        self.assertNotEqual(config["model"], "text-embedding-3-small")

    def test_generate_embeddings_batch_routes_to_local_when_provider_local(self):
        icp = self.env["ir.config_parameter"].sudo()
        icp.set_param("kashyap_ai_callcenter.embedding_provider", "local")
        with patch.object(
            type(self.Chunk), "_generate_embeddings_local", return_value=[[0.1, 0.2]]
        ) as mock_local, patch("requests.post") as mock_post:
            result = self.Chunk._generate_embeddings_batch(["hello"])
        mock_local.assert_called_once()
        mock_post.assert_not_called()
        self.assertEqual(result, [[0.1, 0.2]])

    def test_generate_embeddings_batch_routes_to_api_when_provider_api(self):
        with patch.object(type(self.Chunk), "_generate_embeddings_local") as mock_local, \
             patch("requests.post") as mock_post:
            mock_post.return_value.raise_for_status.return_value = None
            mock_post.return_value.json.return_value = {
                "data": [{"embedding": [0.3, 0.4], "index": 0}]
            }
            result = self.Chunk._generate_embeddings_batch(["hello"])
        mock_local.assert_not_called()
        mock_post.assert_called_once()
        self.assertEqual(result, [[0.3, 0.4]])

    def test_local_generation_missing_fastembed_returns_none_not_raise(self):
        with patch.object(
            type(self.Chunk), "_get_local_embedding_model", side_effect=ImportError
        ):
            result = self.Chunk._generate_embeddings_local(["hello"], "nomic-ai/nomic-embed-text-v1.5")
        self.assertIsNone(result)

    def test_local_generation_calls_model_embed_and_returns_plain_lists(self):
        class _FakeVector:
            def __init__(self, values):
                self._values = values

            def tolist(self):
                return self._values

        class _FakeModel:
            def embed(self, texts):
                return [_FakeVector([0.1] * 3) for _ in texts]

        with patch.object(
            type(self.Chunk), "_get_local_embedding_model", return_value=_FakeModel()
        ):
            result = self.Chunk._generate_embeddings_local(["a", "b"], "nomic-ai/nomic-embed-text-v1.5")
        self.assertEqual(result, [[0.1, 0.1, 0.1], [0.1, 0.1, 0.1]])

    def test_settings_save_prewarns_local_model(self):
        settings = self.env["res.config.settings"].create({
            "ai_cc_embedding_enabled": True,
            "ai_cc_embedding_provider": "local",
        })
        with patch.object(
            type(self.Chunk), "_get_local_embedding_model"
        ) as mock_warm:
            settings.execute()
        mock_warm.assert_called_once()

    def test_settings_save_raises_clear_error_when_fastembed_missing(self):
        settings = self.env["res.config.settings"].create({
            "ai_cc_embedding_enabled": True,
            "ai_cc_embedding_provider": "local",
        })
        with patch.object(
            type(self.Chunk), "_get_local_embedding_model", side_effect=ImportError
        ):
            with self.assertRaises(UserError):
                settings.execute()

    def test_settings_save_backfills_chunks_that_predate_the_feature(self):
        # Real bug, 2026-07-22: a knowledge chunk created before embeddings were ever
        # enabled/configured (or embedded under a different provider/model) never gets
        # embedded automatically - create()/write() are the only triggers. Enabling the
        # feature in Settings must self-heal existing content, not just pre-warm the
        # model for content added afterward.
        icp = self.env["ir.config_parameter"].sudo()
        icp.set_param("kashyap_ai_callcenter.embedding_enabled", "False")
        document = self.env["ai.callcenter.knowledge.document"].sudo().create({
            "name": "Backfill Test Doc", "content_type": "text", "state": "ready",
        })
        chunk = self.Chunk.create({
            "document_id": document.id, "name": "Section", "content": "Some real content.",
            "chunk_type": "text",
        })
        self.assertFalse(chunk.embedding)

        settings = self.env["res.config.settings"].create({
            "ai_cc_embedding_enabled": True,
            "ai_cc_embedding_provider": "local",
        })
        with patch.object(type(self.Chunk), "_get_local_embedding_model"), patch.object(
            type(self.Chunk), "_generate_embeddings_local", return_value=[[0.1, 0.2, 0.3]]
        ):
            settings.execute()

        chunk.invalidate_recordset()
        self.assertTrue(chunk.embedding)
        self.assertEqual(chunk.embedding_model, "nomic-ai/nomic-embed-text-v1.5")

    def test_settings_save_does_not_reembed_chunks_already_current(self):
        document = self.env["ai.callcenter.knowledge.document"].sudo().create({
            "name": "Already Current Doc", "content_type": "text", "state": "ready",
        })
        icp = self.env["ir.config_parameter"].sudo()
        icp.set_param("kashyap_ai_callcenter.embedding_provider", "local")
        with patch.object(
            type(self.Chunk), "_generate_embeddings_local", return_value=[[0.9, 0.9]]
        ):
            chunk = self.Chunk.create({
                "document_id": document.id, "name": "Section", "content": "Already embedded.",
                "chunk_type": "text",
            })
        self.assertEqual(chunk.embedding_model, "nomic-ai/nomic-embed-text-v1.5")

        settings = self.env["res.config.settings"].create({
            "ai_cc_embedding_enabled": True,
            "ai_cc_embedding_provider": "local",
        })
        with patch.object(type(self.Chunk), "_get_local_embedding_model"), patch.object(
            type(self.Chunk), "_refresh_embeddings"
        ) as mock_refresh:
            settings.execute()
        mock_refresh.assert_not_called()
