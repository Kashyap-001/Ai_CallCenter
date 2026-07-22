# -*- coding: utf-8 -*-
from unittest.mock import MagicMock, patch

from odoo.tests import TransactionCase, tagged


def _openai_response(content):
    resp = MagicMock()
    resp.raise_for_status = lambda: None
    resp.json.return_value = {"choices": [{"message": {"content": content}}]}
    return resp


@tagged("post_install", "-at_install")
class TestEmptyContentRetry(TransactionCase):
    """Real bug, 2026-07-22: the free `deepseek-v4-flash-free` provider (via opencode)
    genuinely returns an empty `content` field a meaningful fraction of the time (confirmed
    via raw HTTP diagnostics - not a token-budget or JSON-parsing issue). `_openai_compatible_chat`
    now retries on empty content with a short backoff before giving up."""

    def setUp(self):
        super().setUp()
        self.engine = self.env["ai.callcenter.engine"].sudo()

    def _run(self, responses):
        with patch(
            "odoo.addons.pways_ai_callcenter.models.ai_engine_llm.requests.post",
            side_effect=responses,
        ), patch("odoo.addons.pways_ai_callcenter.models.ai_engine_llm.time.sleep"):
            return self.engine._openai_compatible_chat(
                "http://fake-endpoint", {}, "fake-model",
                "system prompt", [{"role": "user", "content": "hi"}],
            )

    def test_retries_recover_from_transient_empty_content(self):
        result = self._run([_openai_response(""), _openai_response(""), _openai_response("real reply")])
        self.assertEqual(result, "real reply")

    def test_gives_up_after_exhausting_retries(self):
        result = self._run([_openai_response("") for _ in range(self.engine.EMPTY_CONTENT_RETRIES + 1)])
        self.assertEqual(result, "")
