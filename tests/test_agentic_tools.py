# -*- coding: utf-8 -*-
"""Agentic tool-calling: the generic search_customer_data tool and its loop
in the OpenAI-compatible and Anthropic call paths."""
import json
from unittest.mock import MagicMock, patch

from odoo.tests import TransactionCase, tagged


def _openai_response(content=None, tool_calls=None):
    message = {"content": content}
    if tool_calls:
        message["tool_calls"] = tool_calls
    resp = MagicMock()
    resp.raise_for_status.return_value = None
    resp.json.return_value = {"choices": [{"message": message}]}
    return resp


def _openai_tool_call(call_id, name, arguments):
    return {"id": call_id, "type": "function", "function": {"name": name, "arguments": json.dumps(arguments)}}


def _anthropic_response(content_blocks):
    resp = MagicMock()
    resp.raise_for_status.return_value = None
    resp.json.return_value = {"content": content_blocks}
    return resp


@tagged("post_install", "-at_install")
class TestAgenticTools(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.customer = cls.env["res.partner"].create({"name": "Tool Test Customer"})
        cls.engine = cls.env["ai.callcenter.engine"]
        cls.Access = cls.env["ai.callcenter.data.access"].sudo()
        model = cls.env["ir.model"].sudo().search([("model", "=", "res.partner")], limit=1)
        cls.access = cls.Access.create({
            "name": "Test Customer Lookup",
            "model_id": model.id,
            "access_mode": "read",
            "partner_field": "id",
            "field_names": "name",
            "prompt_description": "Look up this customer's own record.",
        })
        cls.openai_config = {
            "provider": "openai", "api_key": "test-key", "model": "gpt-4.1",
        }
        cls.anthropic_config = {
            "provider": "anthropic", "api_key": "test-key", "model": "claude-sonnet-4-5",
        }

    def test_get_tool_schema_lists_active_configs(self):
        schema = self.Access.get_tool_schema(company_id=self.env.company.id)
        self.assertEqual(schema["name"], "search_customer_data")
        self.assertIn("Test Customer Lookup", schema["input_schema"]["properties"]["data_source"]["enum"])

    def test_execute_tool_search_returns_formatted_snippet(self):
        result = self.Access.execute_tool_search(
            "Test Customer Lookup", "", self.customer, company_id=self.env.company.id
        )
        self.assertIn("Tool Test Customer", result)

    def test_execute_tool_search_unknown_source(self):
        result = self.Access.execute_tool_search(
            "Nonexistent Source", "", self.customer, company_id=self.env.company.id
        )
        self.assertIn("No such data source", result)

    def test_execute_tool_call_without_partner_is_refused(self):
        result = self.engine._execute_tool_call("search_customer_data", {"data_source": "x", "query": "y"}, None)
        self.assertIn("No customer context", result)

    def test_openai_style_loop_executes_tool_then_returns_final_text(self):
        tool_call = _openai_tool_call(
            "call_1", "search_customer_data",
            {"data_source": "Test Customer Lookup", "query": ""},
        )
        responses = [
            _openai_response(tool_calls=[tool_call]),
            _openai_response(content='{"reply": "Found it.", "confidence": 0.9}'),
        ]
        with patch(
            "odoo.addons.kashyap_ai_callcenter.models.ai_engine_llm.requests.post",
            side_effect=responses,
        ) as mock_post:
            raw_text = self.engine._call_openai(
                self.openai_config, "system prompt", [{"role": "user", "content": "hi"}],
                partner=self.customer,
            )
        self.assertEqual(mock_post.call_count, 2)
        self.assertIn("Found it.", raw_text)
        second_call_payload = json.loads(mock_post.call_args_list[1].kwargs["data"])
        tool_messages = [m for m in second_call_payload["messages"] if m.get("role") == "tool"]
        self.assertTrue(tool_messages)
        self.assertIn("Tool Test Customer", tool_messages[0]["content"])

    def test_openai_style_no_tools_configured_skips_tools_payload(self):
        # Deactivate every active config for this company, not just this test's own record —
        # the dev DB already ships several defaults (sales orders, tickets, invoices, ...).
        all_active = self.Access.get_active_configs(company_id=self.env.company.id)
        all_active.write({"active": False})
        try:
            with patch(
                "odoo.addons.kashyap_ai_callcenter.models.ai_engine_llm.requests.post",
                return_value=_openai_response(content='{"reply": "ok"}'),
            ) as mock_post:
                self.engine._call_openai(
                    self.openai_config, "system prompt", [{"role": "user", "content": "hi"}],
                    partner=self.customer,
                )
            payload = json.loads(mock_post.call_args.kwargs["data"])
            self.assertNotIn("tools", payload)
        finally:
            all_active.write({"active": True})

    def test_openai_style_turn_cap_forces_final_call_without_tools(self):
        tool_call = _openai_tool_call(
            "call_x", "search_customer_data",
            {"data_source": "Test Customer Lookup", "query": ""},
        )
        # Always returns a tool call — never a final answer on its own.
        looping_response = _openai_response(tool_calls=[tool_call])
        final_response = _openai_response(content='{"reply": "forced final"}')
        from odoo.addons.kashyap_ai_callcenter.models.ai_engine_llm import MAX_TOOL_TURNS
        responses = [looping_response] * MAX_TOOL_TURNS + [final_response]
        with patch(
            "odoo.addons.kashyap_ai_callcenter.models.ai_engine_llm.requests.post",
            side_effect=responses,
        ) as mock_post:
            raw_text = self.engine._call_openai(
                self.openai_config, "system prompt", [{"role": "user", "content": "hi"}],
                partner=self.customer,
            )
        self.assertEqual(mock_post.call_count, MAX_TOOL_TURNS + 1)
        self.assertIn("forced final", raw_text)
        last_payload = json.loads(mock_post.call_args_list[-1].kwargs["data"])
        self.assertNotIn("tools", last_payload)

    def test_anthropic_loop_executes_tool_then_returns_final_text(self):
        tool_use_block = {
            "type": "tool_use", "id": "toolu_1", "name": "search_customer_data",
            "input": {"data_source": "Test Customer Lookup", "query": ""},
        }
        responses = [
            _anthropic_response([tool_use_block]),
            _anthropic_response([{"type": "text", "text": '{"reply": "Anthropic found it."}'}]),
        ]
        with patch(
            "odoo.addons.kashyap_ai_callcenter.models.ai_engine_llm.requests.post",
            side_effect=responses,
        ) as mock_post:
            raw_text = self.engine._call_anthropic(
                self.anthropic_config, "system prompt", [{"role": "user", "content": "hi"}],
                partner=self.customer,
            )
        self.assertEqual(mock_post.call_count, 2)
        self.assertIn("Anthropic found it.", raw_text)
        second_call_payload = json.loads(mock_post.call_args_list[1].kwargs["data"])
        tool_result_messages = [m for m in second_call_payload["messages"] if m.get("role") == "user"]
        self.assertTrue(tool_result_messages)
