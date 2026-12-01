# -*- coding: utf-8 -*-
"""Regression test, 2026-08-05 audit (M8): _call_google/_call_openrouter/_call_custom
had zero test coverage - only _call_openai was exercised. A regression in any of their
request-building or response-parsing could go undetected."""
import json
from unittest.mock import MagicMock, patch

from odoo.tests import TransactionCase, tagged

_PATCH_TARGET = "odoo.addons.kashyap_ai_callcenter.models.ai_engine_llm.requests.post"


def _gemini_response(text):
    resp = MagicMock()
    resp.raise_for_status.return_value = None
    resp.json.return_value = {"candidates": [{"content": {"parts": [{"text": text}]}}]}
    return resp


def _openai_style_response(content):
    resp = MagicMock()
    resp.raise_for_status.return_value = None
    resp.json.return_value = {"choices": [{"message": {"content": content}}]}
    return resp


@tagged("post_install", "-at_install")
class TestGoogleDispatch(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.engine = cls.env["ai.callcenter.engine"]
        cls.config = {"provider": "google", "api_key": "test-google-key", "model": "gemini-2.5-flash"}

    def test_builds_correct_request_and_parses_response(self):
        with patch(_PATCH_TARGET, return_value=_gemini_response("Hello from Gemini")) as mock_post:
            result = self.engine._call_google(
                self.config, "system prompt",
                [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "hello"}],
            )
        self.assertEqual(result, "Hello from Gemini")
        call = mock_post.call_args
        self.assertIn("gemini-2.5-flash:generateContent", call.args[0])
        self.assertEqual(call.kwargs["params"], {"key": "test-google-key"})
        payload = json.loads(call.kwargs["data"])
        self.assertEqual(payload["systemInstruction"]["parts"][0]["text"], "system prompt")
        # assistant role must map to Gemini's "model" role, not pass through unchanged.
        roles = [c["role"] for c in payload["contents"]]
        self.assertEqual(roles, ["user", "model"])

    def test_retries_on_empty_content_then_succeeds(self):
        with patch(
            _PATCH_TARGET, side_effect=[_gemini_response(""), _gemini_response("Second try worked")],
        ) as mock_post:
            result = self.engine._call_google(self.config, "system prompt", [])
        self.assertEqual(mock_post.call_count, 2)
        self.assertEqual(result, "Second try worked")


@tagged("post_install", "-at_install")
class TestOpenrouterDispatch(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.engine = cls.env["ai.callcenter.engine"]

    def test_sets_bearer_auth_and_optional_referer_headers(self):
        config = {
            "provider": "openrouter", "api_key": "test-or-key", "model": "anthropic/claude-sonnet-4.5",
            "openrouter_site_url": "https://example.com", "openrouter_app_name": "My App",
        }
        with patch(_PATCH_TARGET, return_value=_openai_style_response("ok response")) as mock_post:
            result = self.engine._call_openrouter(config, "system prompt", [])
        self.assertEqual(result, "ok response")
        call = mock_post.call_args
        self.assertEqual(call.args[0], "https://openrouter.ai/api/v1/chat/completions")
        headers = call.kwargs["headers"]
        self.assertEqual(headers["authorization"], "Bearer test-or-key")
        self.assertEqual(headers["HTTP-Referer"], "https://example.com")
        self.assertEqual(headers["X-Title"], "My App")

    def test_defaults_model_when_unset(self):
        config = {"provider": "openrouter", "api_key": "k", "model": ""}
        with patch(_PATCH_TARGET, return_value=_openai_style_response("ok")) as mock_post:
            self.engine._call_openrouter(config, "system prompt", [])
        payload = json.loads(mock_post.call_args.kwargs["data"])
        self.assertEqual(payload["model"], "anthropic/claude-sonnet-4.5")


@tagged("post_install", "-at_install")
class TestCustomDispatch(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.engine = cls.env["ai.callcenter.engine"]

    def test_defaults_to_localhost_and_skips_auth_header_without_key(self):
        config = {"provider": "custom", "api_key": "", "model": "llama3"}
        with patch(_PATCH_TARGET, return_value=_openai_style_response("local reply")) as mock_post:
            result = self.engine._call_custom(config, "system prompt", [])
        self.assertEqual(result, "local reply")
        call = mock_post.call_args
        self.assertEqual(call.args[0], "http://localhost:11434/v1/chat/completions")
        self.assertNotIn("authorization", call.kwargs["headers"])

    def test_uses_configured_endpoint_and_auth_header_when_key_present(self):
        config = {
            "provider": "custom", "api_key": "self-hosted-key", "model": "llama3",
            "api_endpoint": "http://my-server:8000/v1/chat/completions",
        }
        with patch(_PATCH_TARGET, return_value=_openai_style_response("ok")) as mock_post:
            self.engine._call_custom(config, "system prompt", [])
        call = mock_post.call_args
        self.assertEqual(call.args[0], "http://my-server:8000/v1/chat/completions")
        self.assertEqual(call.kwargs["headers"]["authorization"], "Bearer self-hosted-key")
