# -*- coding: utf-8 -*-
import requests
from unittest.mock import MagicMock, patch

from odoo.tests import TransactionCase, tagged


def _openai_response(content):
    resp = MagicMock()
    resp.raise_for_status = lambda: None
    resp.json.return_value = {"choices": [{"message": {"content": content}}]}
    return resp


def _status_response(status_code, content=None):
    resp = MagicMock()
    resp.status_code = status_code
    if status_code >= 400:
        resp.raise_for_status = MagicMock(side_effect=requests.HTTPError(response=resp))
    else:
        resp.raise_for_status = lambda: None
    if content is not None:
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
            "odoo.addons.kashyap_ai_callcenter.models.ai_engine_llm.requests.post",
            side_effect=responses,
        ), patch("odoo.addons.kashyap_ai_callcenter.models.ai_engine_llm.time.sleep"):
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


@tagged("post_install", "-at_install")
class TestResponseFormatFallback(TransactionCase):
    """Real bug, 2026-08-03: OpenCode Zen's free DeepSeek route started hard-rejecting
    `response_format: json_object` with a 400 ("DFLASH speculative decoding does not support
    grammar-constrained decoding yet") - confirmed live against the real API, not assumed.
    Every message hit this, not just empty-content flakiness. `_call` now retries once
    without `response_format` on a 400, since the prompt already asks for JSON in plain text."""

    def setUp(self):
        super().setUp()
        self.engine = self.env["ai.callcenter.engine"].sudo()

    def _run(self, responses, extra_payload=None):
        with patch(
            "odoo.addons.kashyap_ai_callcenter.models.ai_engine_llm.requests.post",
            side_effect=responses,
        ), patch("odoo.addons.kashyap_ai_callcenter.models.ai_engine_llm.time.sleep"):
            return self.engine._openai_compatible_chat(
                "http://fake-endpoint", {}, "fake-model",
                "system prompt", [{"role": "user", "content": "hi"}],
                extra_payload=extra_payload,
            )

    def test_falls_back_when_response_format_rejected_with_400(self):
        result = self._run(
            [_status_response(400), _status_response(200, "real reply")],
            extra_payload={"response_format": {"type": "json_object"}},
        )
        self.assertEqual(result, "real reply")

    def test_400_without_response_format_still_raises(self):
        with self.assertRaises(requests.HTTPError):
            self._run([_status_response(400)])


@tagged("post_install", "-at_install")
class TestTimeoutRetry(TransactionCase):
    """Real bug, 2026-08-03: a tool-calling turn is two LLM round-trips, and the free
    reasoning model's follow-up call outright exceeded the 30s read timeout in production
    (confirmed via the live Odoo log traceback) - not just empty content on a 200. A timeout
    now uses the same retry-with-backoff budget as empty content."""

    def setUp(self):
        super().setUp()
        self.engine = self.env["ai.callcenter.engine"].sudo()

    def _run(self, responses):
        with patch(
            "odoo.addons.kashyap_ai_callcenter.models.ai_engine_llm.requests.post",
            side_effect=responses,
        ), patch("odoo.addons.kashyap_ai_callcenter.models.ai_engine_llm.time.sleep"):
            return self.engine._openai_compatible_chat(
                "http://fake-endpoint", {}, "fake-model",
                "system prompt", [{"role": "user", "content": "hi"}],
            )

    def test_recovers_from_a_timeout_then_a_real_reply(self):
        result = self._run([requests.exceptions.Timeout("read timed out"), _openai_response("real reply")])
        self.assertEqual(result, "real reply")

    def test_raises_after_timing_out_on_every_retry(self):
        with self.assertRaises(requests.exceptions.RequestException):
            self._run([requests.exceptions.Timeout("read timed out")
                       for _ in range(self.engine.EMPTY_CONTENT_RETRIES + 1)])


@tagged("post_install", "-at_install")
class TestServerErrorRetry(TransactionCase):
    """Real bug, 2026-08-03: right after the timeout fix went live, the same free gateway
    returned a flat 500 mid-conversation (confirmed via the live traceback) - a 3rd distinct
    failure shape in one session. Generalized the retry wrapper to cover any transient failure
    (timeout, connection error, 5xx) instead of adding a 4th special case for the next one."""

    def setUp(self):
        super().setUp()
        self.engine = self.env["ai.callcenter.engine"].sudo()

    def _run(self, responses):
        with patch(
            "odoo.addons.kashyap_ai_callcenter.models.ai_engine_llm.requests.post",
            side_effect=responses,
        ), patch("odoo.addons.kashyap_ai_callcenter.models.ai_engine_llm.time.sleep"):
            return self.engine._openai_compatible_chat(
                "http://fake-endpoint", {}, "fake-model",
                "system prompt", [{"role": "user", "content": "hi"}],
            )

    def test_recovers_from_a_500_then_a_real_reply(self):
        result = self._run([_status_response(500), _openai_response("real reply")])
        self.assertEqual(result, "real reply")

    def test_a_400_is_not_retried_as_a_server_error(self):
        with self.assertRaises(requests.HTTPError):
            self._run([_status_response(400)])


@tagged("post_install", "-at_install")
class TestLLMCallDeadline(TransactionCase):
    """Real production incident, 2026-08-03: retries x MAX_TOOL_TURNS x a 30s timeout could
    multiply well past Odoo's own cron job wall-clock limit (120s) - when that limit hit,
    Odoo force-killed and reloaded the ENTIRE worker mid-transaction, orphaning the job with
    no failure ever logged (confirmed via the live server log: "virtual real time limit
    (158/120s) reached"). Every retry/tool-turn loop now shares one wall-clock deadline."""

    def setUp(self):
        super().setUp()
        self.engine = self.env["ai.callcenter.engine"].sudo()

    def test_retry_loop_gives_up_once_the_deadline_passes_instead_of_exhausting_all_retries(self):
        # monotonic() is called: once for the initial deadline, once for the tool-turn
        # guard, then once inside the retry loop - make that third call already past the
        # deadline so it gives up after the single failed attempt instead of retrying.
        with patch(
            "odoo.addons.kashyap_ai_callcenter.models.ai_engine_llm.requests.post",
            side_effect=[_status_response(500)],
        ) as mock_post, patch(
            "odoo.addons.kashyap_ai_callcenter.models.ai_engine_llm.time.sleep",
        ), patch(
            "odoo.addons.kashyap_ai_callcenter.models.ai_engine_llm.time.monotonic",
            side_effect=[0, 1, 100],
        ):
            with self.assertRaises(requests.exceptions.RequestException):
                self.engine._openai_compatible_chat(
                    "http://fake-endpoint", {}, "fake-model",
                    "system prompt", [{"role": "user", "content": "hi"}],
                    deadline_seconds=10,
                )
        self.assertEqual(mock_post.call_count, 1)

    def test_tool_turn_loop_stops_before_a_second_turn_once_the_deadline_passes(self):
        tool_call_response = _openai_response(None)
        tool_call_response.json.return_value = {
            "choices": [{"message": {
                "content": None,
                "tool_calls": [{
                    "id": "call_1", "type": "function",
                    "function": {"name": "search_customer_data", "arguments": "{}"},
                }],
            }}]
        }
        with patch(
            "odoo.addons.kashyap_ai_callcenter.models.ai_engine_llm.requests.post",
            side_effect=[tool_call_response],
        ) as mock_post, patch.object(
            type(self.engine), "_execute_tool_call", return_value="tool result",
        ), patch(
            "odoo.addons.kashyap_ai_callcenter.models.ai_engine_llm.time.monotonic",
            side_effect=[0, 1, 100],
        ):
            with self.assertRaises(requests.exceptions.RequestException):
                self.engine._openai_compatible_chat(
                    "http://fake-endpoint", {}, "fake-model",
                    "system prompt", [{"role": "user", "content": "hi"}],
                    deadline_seconds=10,
                )
        # Only the first turn's call happened - the second turn's guard raised before
        # ever calling out again.
        self.assertEqual(mock_post.call_count, 1)

    def test_openai_style_forced_final_call_is_skipped_once_past_deadline(self):
        """2026-08-10 audit, M3: the turn-cap-hit "ask once more without tools" call was
        previously unconditional even past the deadline - one more full-timeout round
        trip on top of an already-blown budget."""
        from odoo.addons.kashyap_ai_callcenter.models.ai_engine_llm import MAX_TOOL_TURNS
        tool_call_response = _openai_response(None)
        tool_call_response.json.return_value = {
            "choices": [{"message": {
                "content": None,
                "tool_calls": [{
                    "id": "call_1", "type": "function",
                    "function": {"name": "search_customer_data", "arguments": "{}"},
                }],
            }}]
        }
        # deadline calc, then per-turn checks (all before deadline), then the final
        # forced-call check (past deadline) - MAX_TOOL_TURNS turns + 1 initial + 1 final.
        monotonic_values = [0] + list(range(1, MAX_TOOL_TURNS + 1)) + [100]
        with patch(
            "odoo.addons.kashyap_ai_callcenter.models.ai_engine_llm.requests.post",
            side_effect=[tool_call_response] * MAX_TOOL_TURNS,
        ) as mock_post, patch.object(
            type(self.engine), "_execute_tool_call", return_value="tool result",
        ), patch(
            "odoo.addons.kashyap_ai_callcenter.models.ai_engine_llm.time.monotonic",
            side_effect=monotonic_values,
        ):
            with self.assertRaises(requests.exceptions.RequestException):
                self.engine._openai_compatible_chat(
                    "http://fake-endpoint", {}, "fake-model",
                    "system prompt", [{"role": "user", "content": "hi"}],
                    deadline_seconds=10,
                )
        # All MAX_TOOL_TURNS turn calls happened, but the extra forced-final-answer
        # call never fired.
        self.assertEqual(mock_post.call_count, MAX_TOOL_TURNS)


def _anthropic_response(content_blocks):
    resp = MagicMock()
    resp.raise_for_status = lambda: None
    resp.json.return_value = {"content": content_blocks}
    return resp


def _anthropic_error_response(status_code):
    resp = MagicMock()
    resp.status_code = status_code
    resp.raise_for_status = MagicMock(side_effect=requests.HTTPError(response=resp))
    return resp


@tagged("post_install", "-at_install")
class TestAnthropicDeadlineAndRetry(TransactionCase):
    """2026-08-10 audit, H2: _call_anthropic (the module's default provider) had none of
    the deadline/empty-content-retry hardening the other 6 providers got after the
    2026-08-03 incident (stacked retries blowing past Odoo's 120s cron watchdog). These
    mirror the equivalent _openai_compatible_chat tests above, against _call_anthropic."""

    def setUp(self):
        super().setUp()
        self.engine = self.env["ai.callcenter.engine"].sudo()
        self.config = {"provider": "anthropic", "api_key": "test-key", "model": "claude-sonnet-4-5"}

    def test_recovers_from_empty_content_then_a_real_reply(self):
        empty_response = _anthropic_response([{"type": "text", "text": ""}])
        real_response = _anthropic_response([{"type": "text", "text": '{"reply": "ok"}'}])
        with patch(
            "odoo.addons.kashyap_ai_callcenter.models.ai_engine_llm.requests.post",
            side_effect=[empty_response, real_response],
        ) as mock_post, patch(
            "odoo.addons.kashyap_ai_callcenter.models.ai_engine_llm.time.sleep",
        ):
            raw_text = self.engine._call_anthropic(
                self.config, "system prompt", [{"role": "user", "content": "hi"}],
            )
        self.assertEqual(mock_post.call_count, 2)
        self.assertIn("ok", raw_text)

    def test_retry_loop_gives_up_once_the_deadline_passes(self):
        # An error response (data=None from _call_or_none), not an empty-but-present
        # one - the "give up and raise" branch only fires when data stayed None, same
        # as the equivalent _openai_compatible_chat test above. An empty-but-present
        # response returns that (empty) data as-is once the deadline passes, matching
        # the pre-existing _openai_compatible_chat behavior this mirrors.
        error_response = _anthropic_error_response(500)
        with patch(
            "odoo.addons.kashyap_ai_callcenter.models.ai_engine_llm.requests.post",
            side_effect=[error_response],
        ) as mock_post, patch(
            "odoo.addons.kashyap_ai_callcenter.models.ai_engine_llm.time.sleep",
        ), patch(
            "odoo.addons.kashyap_ai_callcenter.models.ai_engine_llm.time.monotonic",
            side_effect=[0, 1, 100],
        ):
            with self.assertRaises(requests.exceptions.RequestException):
                self.engine._call_anthropic(
                    self.config, "system prompt", [{"role": "user", "content": "hi"}],
                )
        self.assertEqual(mock_post.call_count, 1)

    def test_tool_turn_loop_stops_before_a_second_turn_once_the_deadline_passes(self):
        tool_use_block = {
            "type": "tool_use", "id": "toolu_1", "name": "search_customer_data",
            "input": {"data_source": "x", "query": ""},
        }
        with patch(
            "odoo.addons.kashyap_ai_callcenter.models.ai_engine_llm.requests.post",
            side_effect=[_anthropic_response([tool_use_block])],
        ) as mock_post, patch.object(
            type(self.engine), "_execute_tool_call", return_value="tool result",
        ), patch(
            "odoo.addons.kashyap_ai_callcenter.models.ai_engine_llm.time.monotonic",
            side_effect=[0, 1, 100],
        ):
            with self.assertRaises(requests.exceptions.RequestException):
                self.engine._call_anthropic(
                    self.config, "system prompt", [{"role": "user", "content": "hi"}],
                )
        self.assertEqual(mock_post.call_count, 1)

    def test_forced_final_call_is_skipped_once_past_deadline(self):
        from odoo.addons.kashyap_ai_callcenter.models.ai_engine_llm import MAX_TOOL_TURNS
        tool_use_block = {
            "type": "tool_use", "id": "toolu_1", "name": "search_customer_data",
            "input": {"data_source": "x", "query": ""},
        }
        monotonic_values = [0] + list(range(1, MAX_TOOL_TURNS + 1)) + [100]
        with patch(
            "odoo.addons.kashyap_ai_callcenter.models.ai_engine_llm.requests.post",
            side_effect=[_anthropic_response([tool_use_block])] * MAX_TOOL_TURNS,
        ) as mock_post, patch.object(
            type(self.engine), "_execute_tool_call", return_value="tool result",
        ), patch(
            "odoo.addons.kashyap_ai_callcenter.models.ai_engine_llm.time.monotonic",
            side_effect=monotonic_values,
        ):
            with self.assertRaises(requests.exceptions.RequestException):
                self.engine._call_anthropic(
                    self.config, "system prompt", [{"role": "user", "content": "hi"}],
                )
        self.assertEqual(mock_post.call_count, MAX_TOOL_TURNS)
