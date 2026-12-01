# -*- coding: utf-8 -*-
"""LLM provider dispatch and API calls for the AI Call Center engine."""
import json
import logging
import re
import time

import requests

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from odoo.addons.kashyap_ai_callcenter.models.engine_constants import (
    ANTHROPIC_API_URL,
    ANTHROPIC_VERSION,
    OPENCODE_ZEN_API_URL,
)
from odoo.addons.kashyap_ai_callcenter.models.log_utils import apply_method_logging

_logger = logging.getLogger(__name__)

MAX_TOOL_TURNS = 4


class AICallcenterEngine(models.AbstractModel):
    _inherit = "ai.callcenter.engine"

    def _daily_budget_exceeded(self, config):
        """Atomically increment today's LLM call counter and report whether the configured
        daily cap has now been exceeded. 0/blank limit = unlimited (default, no behavior change).
        The counter key embeds the date, so it self-resets every day with no cleanup needed."""
        limit = int(config.get("daily_api_call_limit") or 0)
        if limit <= 0:
            return False
        key = f"kashyap_ai_callcenter.api_calls_{fields.Datetime.now().strftime('%Y%m%d')}"
        self.env.cr.execute(
            """
            INSERT INTO ir_config_parameter (key, value)
            VALUES (%(key)s, '1')
            ON CONFLICT (key) DO UPDATE
                SET value = (ir_config_parameter.value::int + 1)::varchar
            RETURNING value::int
            """,
            {"key": key},
        )
        count = self.env.cr.fetchone()[0]
        return count > limit

    def _partner_rate_limited(self, partner, config):
        """8.8 — per-partner flood protection: max N inbound messages per rolling minute.
        Same atomic-counter pattern as _daily_budget_exceeded, keyed per-partner-per-minute
        so it self-resets every minute with no cleanup needed. 0/blank limit = unlimited
        (default). Anonymous messages with no partner are not rate-limited by this check."""
        if not partner:
            return False
        limit = int(config.get("rate_limit_per_minute") or 0)
        if limit <= 0:
            return False
        minute_bucket = fields.Datetime.now().strftime("%Y%m%d%H%M")
        key = f"kashyap_ai_callcenter.rate_{partner.id}_{minute_bucket}"
        self.env.cr.execute(
            """
            INSERT INTO ir_config_parameter (key, value)
            VALUES (%(key)s, '1')
            ON CONFLICT (key) DO UPDATE
                SET value = (ir_config_parameter.value::int + 1)::varchar
            RETURNING value::int
            """,
            {"key": key},
        )
        count = self.env.cr.fetchone()[0]
        return count > limit

    def _llm_provider_dispatch(self):
        """Provider name -> handler, shared by _call_llm and _test_llm_connection so
        adding a new provider only ever needs updating in one place."""
        return {
            "anthropic": self._call_anthropic,
            "openai": self._call_openai,
            "google": self._call_google,
            "azure_openai": self._call_azure_openai,
            "openrouter": self._call_openrouter,
            "opencode": self._call_opencode,
            "custom": self._call_custom,
        }

    def _call_llm(self, config, system_prompt, history, partner=None, deadline_seconds=None):
        provider = config.get("provider") or "anthropic"
        if not config.get("api_key") and provider != "custom":
            raise UserError(
                "AI Call Center: no API key configured. "
                "Go to AI Call Center → Configuration → LLM Providers."
            )

        if deadline_seconds is not None:
            # Shallow copy - never mutate the shared config dict callers pass in.
            config = {**config, "_llm_deadline_seconds": deadline_seconds}
        dispatch = self._llm_provider_dispatch()
        handler = dispatch.get(provider, self._call_anthropic)
        try:
            raw_text = handler(config, system_prompt, history, partner)
        except UserError as exc:
            return None, str(exc)
        except Exception as exc:
            _logger.exception("AI Call Center: LLM call failed (provider=%s)", provider)
            return None, str(exc)

        return self._parse_json_reply(raw_text), None

    # -- Agentic tool-calling: one generic tool on top of ai.callcenter.data.access --------
    def _get_tool_schema(self):
        """Anthropic-shaped {name, description, input_schema} tool spec, or None when no
        data.access sources are configured. Additive: existing static context snippets are
        unaffected either way — this only offers the LLM an extra on-demand lookup."""
        return self.env["ai.callcenter.data.access"].sudo().get_tool_schema(
            company_id=self.env.company.id
        )

    def _execute_tool_call(self, name, arguments, partner):
        if not partner:
            return "No customer context available for this lookup."
        if name != "search_customer_data":
            return f"Unknown tool: {name}"
        arguments = arguments or {}
        return self.env["ai.callcenter.data.access"].sudo().execute_tool_search(
            arguments.get("data_source") or "",
            arguments.get("query") or "",
            partner,
            company_id=self.env.company.id,
        )

    def _test_llm_connection(self, config):
        """Send a minimal prompt to verify credentials, model, and network access."""
        provider = config.get("provider") or "anthropic"
        if not config.get("api_key") and provider != "custom":
            raise UserError(
                "AI Call Center: no API key configured on this LLM provider."
            )
        if provider == "azure_openai" and (
            not config.get("azure_endpoint") or not config.get("azure_deployment")
        ):
            raise UserError(
                "AI Call Center: Azure OpenAI requires the Resource Endpoint "
                "and Deployment Name before testing."
            )

        dispatch = self._llm_provider_dispatch()
        handler = dispatch.get(provider, self._call_anthropic)
        system_prompt = "You are a connectivity test assistant."
        history = [{"role": "user", "content": "Reply with exactly: OK"}]
        try:
            return handler(config, system_prompt, history)
        except UserError:
            raise
        except requests.HTTPError as exc:
            detail = ""
            if exc.response is not None:
                try:
                    detail = exc.response.json()
                    detail = detail.get("error", detail)
                    if isinstance(detail, dict):
                        detail = detail.get("message") or detail.get("type") or str(detail)
                except Exception:
                    detail = (exc.response.text or "")[:500]
            raise UserError(
                "Connection test failed (HTTP %s): %s"
                % (exc.response.status_code if exc.response else "?", detail or str(exc))
            ) from exc
        except requests.RequestException as exc:
            raise UserError("Connection test failed: %s" % exc) from exc
        except Exception as exc:
            _logger.exception("AI Call Center: LLM connection test failed (provider=%s)", provider)
            raise UserError("Connection test failed: %s" % exc) from exc

    def _parse_json_reply(self, raw_text):
        if raw_text is None:
            return None
        raw_text = raw_text.replace("```json", "").replace("```", "").strip()
        try:
            return json.loads(raw_text)
        except Exception:
            _logger.warning("AI Call Center: could not parse LLM JSON response: %s", raw_text)
            return {
                "reply": raw_text or "Sorry, I couldn't process that. A human agent will follow up shortly.",
                "intent": "other",
                "sentiment": "neutral",
                "confidence": 0.0,
                "action": "escalate",
                "quote_lines": [],
                "ticket_priority": "1",
                "ticket_category": "General",
                "ticket_summary": raw_text,
            }

    def _openai_style_messages(self, system_prompt, history):
        """Builds a messages array with role/content, OpenAI-chat-completions style
        (used by OpenAI, Azure OpenAI, and any custom OpenAI-compatible endpoint)."""
        messages = [{"role": "system", "content": system_prompt}]
        for h in history:
            messages.append({"role": h.get("role", "user"), "content": h.get("content", "")})
        return messages

    # -- Anthropic (Claude) --------------------------------------------------
    def _call_anthropic(self, config, system_prompt, history, partner=None):
        headers = {
            "content-type": "application/json",
            "x-api-key": config["api_key"],
            "anthropic-version": ANTHROPIC_VERSION,
        }
        messages = list(history)
        tool_schema = self._get_tool_schema()
        tools_payload = [tool_schema] if tool_schema else None

        timeout = config.get("llm_timeout") or 30
        # Real bug, 2026-08-10 audit: this provider (the module's default) had none of
        # the LLM_CALL_DEADLINE_SECONDS/EMPTY_CONTENT_RETRIES hardening the other 6
        # providers got after the 2026-08-03 incident (stacked retries blowing past
        # Odoo's 120s cron watchdog, force-killing the worker mid-transaction) - up to
        # MAX_TOOL_TURNS (4) full-timeout calls plus one more unconditional "final
        # answer" call, worst case ~150s, with zero deadline check anywhere.
        deadline_seconds = config.get("_llm_deadline_seconds") or self.LLM_CALL_DEADLINE_SECONDS
        deadline = time.monotonic() + deadline_seconds

        def _call(with_tools):
            payload = {
                "model": config["model"],
                "max_tokens": 1024,
                "system": system_prompt,
                "messages": messages,
            }
            if with_tools and tools_payload:
                payload["tools"] = tools_payload
            resp = requests.post(ANTHROPIC_API_URL, headers=headers, data=json.dumps(payload), timeout=timeout)
            resp.raise_for_status()
            return resp.json()

        def _call_or_none(with_tools):
            # Same transient-failure tolerance as the OpenAI-compatible path (timeout/
            # connection-drop/5xx -> retry; 4xx is not retried, retrying won't fix it).
            try:
                return _call(with_tools)
            except requests.exceptions.Timeout:
                return None
            except requests.exceptions.ConnectionError:
                return None
            except requests.exceptions.HTTPError as exc:
                if exc.response is not None and exc.response.status_code >= 500:
                    return None
                raise

        def _has_content(data):
            blocks = data.get("content", [])
            if any(b.get("type") == "tool_use" for b in blocks):
                return True
            return bool("".join(b.get("text", "") for b in blocks if b.get("type") == "text").strip())

        def _call_until_nonempty(with_tools):
            data = _call_or_none(with_tools)
            if data is not None and _has_content(data):
                return data
            for retry in range(self.EMPTY_CONTENT_RETRIES):
                if time.monotonic() >= deadline:
                    _logger.warning(
                        "AI Call Center: Anthropic call deadline (%ss) reached, giving up after %s attempt(s)",
                        deadline_seconds, retry + 1,
                    )
                    break
                _logger.warning(
                    "AI Call Center: Anthropic returned empty content or a transient error "
                    "(attempt %s), retrying", retry + 1,
                )
                time.sleep(0.5 * (retry + 1))
                data = _call_or_none(with_tools)
                if data is not None and _has_content(data):
                    return data
            if data is None:
                raise requests.exceptions.RequestException(
                    "Anthropic request kept failing (timeout/connection/5xx) after %s retries"
                    % self.EMPTY_CONTENT_RETRIES
                )
            return data

        for _turn in range(MAX_TOOL_TURNS):
            if time.monotonic() >= deadline:
                raise requests.exceptions.RequestException(
                    "LLM call deadline (%ss) reached during tool-calling turns" % deadline_seconds
                )
            data = _call_until_nonempty(with_tools=True)
            content_blocks = data.get("content", [])
            tool_use_blocks = [b for b in content_blocks if b.get("type") == "tool_use"]
            if not tool_use_blocks:
                text_parts = [b.get("text", "") for b in content_blocks if b.get("type") == "text"]
                return "\n".join(text_parts).strip()

            messages.append({"role": "assistant", "content": content_blocks})
            messages.append({
                "role": "user",
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": block["id"],
                        "content": self._execute_tool_call(block["name"], block.get("input") or {}, partner),
                    }
                    for block in tool_use_blocks
                ],
            })

        # Turn cap hit — ask once more without tools to force a final answer, unless
        # already out of budget (was previously unconditional even past deadline).
        if time.monotonic() >= deadline:
            raise requests.exceptions.RequestException(
                "LLM call deadline (%ss) reached before the final forced-answer call" % deadline_seconds
            )
        data = _call_until_nonempty(with_tools=False)
        text_parts = [b.get("text", "") for b in data.get("content", []) if b.get("type") == "text"]
        return "\n".join(text_parts).strip()

    # -- Shared OpenAI-compatible chat-completions call, with a capped tool loop -----------
    def _to_openai_tool(self, tool_schema):
        return {
            "type": "function",
            "function": {
                "name": tool_schema["name"],
                "description": tool_schema["description"],
                "parameters": tool_schema["input_schema"],
            },
        }

    # Reasoning models (e.g. DeepSeek via OpenCode) emit a large "reasoning_content" block
    # BEFORE the real "content", and free/shared-tier gateways can be flaky under load - a
    # real bug found live 2026-07-22: even with a generous max_tokens budget, "content"
    # still comes back genuinely empty a meaningful fraction of the time (confirmed via raw
    # API inspection: finish_reason "stop", real token usage, just an empty answer) -
    # non-deterministic on the provider's end, not something max_tokens alone fixes. Retrying
    # the same request is what actually recovers most of these before giving up and
    # escalating the customer for what was really just a transient blank response.
    EMPTY_CONTENT_RETRIES = 4
    # Real production incident, 2026-08-03: retries × MAX_TOOL_TURNS × a 30s timeout can
    # multiply past Odoo's own cron job wall-clock limit (120s default) - when that hit,
    # Odoo force-killed and reloaded the ENTIRE worker mid-transaction, which is far worse
    # than one escalated message (every job "stuck" with no failure logged, because the
    # process never got back to its own exception handling). Every retry/tool-turn loop
    # below now shares one wall-clock deadline instead of a pure attempt-count budget, so
    # worst case for a whole call (all tool turns, all retries) stays safely under the cron
    # limit and the caller's normal failure handling/escalation always gets a chance to run.
    LLM_CALL_DEADLINE_SECONDS = 80

    def _openai_compatible_chat(
        self, url, headers, model, system_prompt, history, partner=None,
        timeout=30, extra_payload=None, deadline_seconds=None,
    ):
        messages = self._openai_style_messages(system_prompt, history)
        tool_schema = self._get_tool_schema()
        tools_payload = [self._to_openai_tool(tool_schema)] if tool_schema else None
        deadline = time.monotonic() + (deadline_seconds or self.LLM_CALL_DEADLINE_SECONDS)

        def _call(with_tools):
            payload = {"model": model, "messages": messages, "max_tokens": 4096}
            if extra_payload:
                payload.update(extra_payload)
            if with_tools and tools_payload:
                payload["tools"] = tools_payload
            resp = requests.post(url, headers=headers, data=json.dumps(payload), timeout=timeout)
            if resp.status_code == 400 and payload.get("response_format"):
                # Some OpenAI-compatible backends (confirmed live on OpenCode Zen's free
                # DeepSeek route: "DFLASH speculative decoding does not support
                # grammar-constrained decoding yet") reject JSON mode outright with a hard
                # 400 on every call - not the empty-content flakiness handled above. The
                # system prompt already asks for JSON in plain text, and _parse_json_reply
                # extracts it from free-form text too, so retrying once without
                # response_format is a safe, self-healing fallback rather than escalating
                # every customer message to a human.
                payload.pop("response_format", None)
                resp = requests.post(url, headers=headers, data=json.dumps(payload), timeout=timeout)
            resp.raise_for_status()
            return resp.json()

        def _call_or_none(with_tools):
            # Free/shared-tier gateways fail in more ways than just empty content - confirmed
            # live 2026-08-03 across a single debugging session: a 30s read timeout on a slow
            # tool-calling follow-up, then (this same day) a flat 500 from the gateway itself.
            # Rather than adding a new special case per error shape as each one shows up,
            # treat every transient failure (timeout, connection drop, 5xx) the same way:
            # None -> retry with the existing backoff loop below. Only 4xx client errors
            # (bad request, auth, etc.) are NOT retried here - retrying won't fix those.
            try:
                return _call(with_tools)
            except requests.exceptions.Timeout:
                return None
            except requests.exceptions.ConnectionError:
                return None
            except requests.exceptions.HTTPError as exc:
                if exc.response is not None and exc.response.status_code >= 500:
                    return None
                raise

        def _call_until_nonempty(with_tools):
            data = _call_or_none(with_tools)
            if data is not None:
                content = (data["choices"][0]["message"].get("content") or "").strip()
                if content or data["choices"][0]["message"].get("tool_calls"):
                    return data
            for retry in range(self.EMPTY_CONTENT_RETRIES):
                if time.monotonic() >= deadline:
                    _logger.warning(
                        "AI Call Center: LLM call deadline (%ss) reached, giving up after %s attempt(s)",
                        deadline_seconds or self.LLM_CALL_DEADLINE_SECONDS, retry + 1,
                    )
                    break
                _logger.warning(
                    "AI Call Center: LLM returned empty content or a transient error (attempt %s), retrying",
                    retry + 1,
                )
                # Empty-content failures on the free gateway come in bursts (rate-limit/
                # overload windows), not independently at random - firing again instantly
                # tends to land in the same bad window. A short, growing backoff gives it
                # a chance to clear before the next attempt.
                time.sleep(0.5 * (retry + 1))
                data = _call_or_none(with_tools)
                if data is not None:
                    content = (data["choices"][0]["message"].get("content") or "").strip()
                    if content or data["choices"][0]["message"].get("tool_calls"):
                        return data
            if data is None:
                raise requests.exceptions.RequestException(
                    "LLM request kept failing (timeout/connection/5xx) after %s retries"
                    % self.EMPTY_CONTENT_RETRIES
                )
            return data

        for _turn in range(MAX_TOOL_TURNS):
            if time.monotonic() >= deadline:
                # Out of budget before even starting another turn - stop calling out
                # entirely rather than risk yet another 30s+ attempt blowing past Odoo's
                # own cron job time limit. Raising (not returning "") lets the normal
                # llm_failure/escalation path handle it, same as any other real failure.
                raise requests.exceptions.RequestException(
                    "LLM call deadline (%ss) reached during tool-calling turns"
                    % (deadline_seconds or self.LLM_CALL_DEADLINE_SECONDS)
                )
            data = _call_until_nonempty(with_tools=True)
            message = data["choices"][0]["message"]
            tool_calls = message.get("tool_calls")
            if not tool_calls:
                return (message.get("content") or "").strip()

            messages.append({
                "role": "assistant",
                "content": message.get("content"),
                "tool_calls": tool_calls,
            })
            for call in tool_calls:
                try:
                    arguments = json.loads(call["function"].get("arguments") or "{}")
                except ValueError:
                    arguments = {}
                result_text = self._execute_tool_call(call["function"]["name"], arguments, partner)
                messages.append({
                    "role": "tool",
                    "tool_call_id": call["id"],
                    "content": result_text,
                })

        # Turn cap hit — ask once more without tools to force a final answer, unless
        # already out of budget (2026-08-10 audit, M3: this call was previously
        # unconditional, adding one more full-timeout round trip even past deadline).
        if time.monotonic() >= deadline:
            raise requests.exceptions.RequestException(
                "LLM call deadline (%ss) reached before the final forced-answer call"
                % (deadline_seconds or self.LLM_CALL_DEADLINE_SECONDS)
            )
        data = _call_until_nonempty(with_tools=False)
        return (data["choices"][0]["message"].get("content") or "").strip()

    # -- OpenAI ---------------------------------------------------------------
    def _call_openai(self, config, system_prompt, history, partner=None):
        url = "https://api.openai.com/v1/chat/completions"
        headers = {
            "content-type": "application/json",
            "authorization": f"Bearer {config['api_key']}",
        }
        return self._openai_compatible_chat(
            url, headers, config["model"] or "gpt-4.1", system_prompt, history, partner,
            timeout=config.get("llm_timeout") or 30,
            extra_payload={"response_format": {"type": "json_object"}},
            deadline_seconds=config.get("_llm_deadline_seconds"),
        )

    # -- Google Gemini ----------------------------------------------------------
    def _call_google(self, config, system_prompt, history, partner=None):
        model = config["model"] or "gemini-2.5-flash"
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        headers = {"content-type": "application/json"}
        contents = []
        for h in history:
            role = "model" if h.get("role") == "assistant" else "user"
            contents.append({"role": role, "parts": [{"text": h.get("content", "")}]})
        payload = {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": contents,
            # Same class of bug as the OpenAI-compatible path: Gemini 2.5 models can
            # spend part of the token budget on internal "thinking" before the real
            # answer - a low/default cap can leave nothing for actual output.
            "generationConfig": {"responseMimeType": "application/json", "maxOutputTokens": 4096},
        }
        def _call():
            resp = requests.post(
                url, headers=headers, params={"key": config["api_key"]}, data=json.dumps(payload),
                timeout=config.get("llm_timeout") or 30,
            )
            resp.raise_for_status()
            data = resp.json()
            parts = data["candidates"][0]["content"]["parts"]
            return "".join(p.get("text", "") for p in parts).strip()

        deadline = time.monotonic() + (config.get("_llm_deadline_seconds") or self.LLM_CALL_DEADLINE_SECONDS)
        text = _call()
        for retry in range(self.EMPTY_CONTENT_RETRIES):
            if text:
                return text
            if time.monotonic() >= deadline:
                _logger.warning("AI Call Center: Gemini call deadline reached, giving up")
                break
            _logger.warning(
                "AI Call Center: Gemini returned empty content (attempt %s), retrying", retry + 1,
            )
            time.sleep(0.5 * (retry + 1))
            text = _call()
        return text

    # -- Azure OpenAI -----------------------------------------------------------
    def _call_azure_openai(self, config, system_prompt, history, partner=None):
        if not config.get("azure_endpoint") or not config.get("azure_deployment"):
            raise UserError(
                "AI Call Center: Azure OpenAI requires the Resource Endpoint and "
                "Deployment Name on the active LLM Provider."
            )
        endpoint = config["azure_endpoint"].rstrip("/")
        url = (
            f"{endpoint}/openai/deployments/{config['azure_deployment']}/chat/completions"
            f"?api-version={config.get('azure_api_version') or '2024-08-01-preview'}"
        )
        headers = {
            "content-type": "application/json",
            "api-key": config["api_key"],
        }
        return self._openai_compatible_chat(
            url, headers, config["model"], system_prompt, history, partner,
            timeout=config.get("llm_timeout") or 30,
            extra_payload={"response_format": {"type": "json_object"}},
            deadline_seconds=config.get("_llm_deadline_seconds"),
        )

    # -- OpenRouter (aggregator: Claude/GPT/Gemini/Llama/etc. via one API) -------
    def _call_openrouter(self, config, system_prompt, history, partner=None):
        url = "https://openrouter.ai/api/v1/chat/completions"
        headers = {
            "content-type": "application/json",
            "authorization": f"Bearer {config['api_key']}",
        }
        if config.get("openrouter_site_url"):
            headers["HTTP-Referer"] = config["openrouter_site_url"]
        if config.get("openrouter_app_name"):
            headers["X-Title"] = config["openrouter_app_name"]
        return self._openai_compatible_chat(
            url, headers, config["model"] or "anthropic/claude-sonnet-4.5",
            system_prompt, history, partner,
            timeout=config.get("llm_timeout") or 30,
            extra_payload={"response_format": {"type": "json_object"}},
            deadline_seconds=config.get("_llm_deadline_seconds"),
        )

    # -- OpenCode Zen (OpenAI-compatible gateway) --------------------------------
    def _call_opencode(self, config, system_prompt, history, partner=None):
        headers = {
            "content-type": "application/json",
            "authorization": f"Bearer {config['api_key']}",
        }
        return self._openai_compatible_chat(
            OPENCODE_ZEN_API_URL, headers, config["model"] or "claude-sonnet-4-5",
            system_prompt, history, partner,
            timeout=config.get("llm_timeout") or 30,
            extra_payload={"response_format": {"type": "json_object"}},
            deadline_seconds=config.get("_llm_deadline_seconds"),
        )

    # -- Custom / self-hosted (OpenAI-compatible, e.g. Ollama/vLLM/LM Studio) ----
    def _call_custom(self, config, system_prompt, history, partner=None):
        url = config.get("api_endpoint") or "http://localhost:11434/v1/chat/completions"
        headers = {"content-type": "application/json"}
        if config.get("api_key"):
            headers["authorization"] = f"Bearer {config['api_key']}"
        return self._openai_compatible_chat(
            url, headers, config["model"] or "llama3", system_prompt, history, partner,
            timeout=config.get("llm_timeout") or 30,
            extra_payload={"response_format": {"type": "json_object"}},
            deadline_seconds=config.get("_llm_deadline_seconds"),
        )

apply_method_logging(AICallcenterEngine)
