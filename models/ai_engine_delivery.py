# -*- coding: utf-8 -*-
"""Live Chat typing, message delivery, and WhatsApp outbound for the AI engine."""
import logging
import re
import time

from odoo import _, api, fields, models
from odoo.tools import config as odoo_config

from odoo.addons.pways_ai_callcenter.models.log_utils import apply_method_logging

_logger = logging.getLogger(__name__)


class AICallcenterEngine(models.AbstractModel):
    _inherit = "ai.callcenter.engine"

    # ------------------------------------------------------------------
    # Quick answers, typing, and chunked delivery
    # ------------------------------------------------------------------
    def _flush_livechat_bus(self):
        """Commit so typing indicators and chat bubbles reach the visitor immediately."""
        if odoo_config["test_enable"]:
            return
        self.env.cr.commit()

    def _sleep_if_live(self, seconds):
        if odoo_config["test_enable"] or seconds <= 0:
            return
        time.sleep(seconds)

    def _compute_typing_delay(self, config, text):
        thinking_ms = max(200, int(config.get("reply_thinking_delay_ms") or 800))
        per_char_ms = max(5, int(config.get("reply_typing_per_char_ms") or 18))
        typed_ms = min(len(text or "") * per_char_ms, 3500)
        return max(thinking_ms, typed_ms) / 1000.0

    def _pause_with_typing(self, channel, config, chunk_text, typing_already_visible=False):
        """Simulate thinking/typing before posting a chat bubble."""
        if channel and config.get("reply_typewriter_enabled", True):
            delay = 0.3
            if config.get("livechat_typing_enabled"):
                if not typing_already_visible:
                    self._set_livechat_typing(channel, True)
                self._sleep_if_live(delay)
                self._set_livechat_typing(channel, False)
            else:
                self._sleep_if_live(delay)
            return
        delay = self._compute_typing_delay(config, chunk_text)
        if not config.get("livechat_typing_enabled"):
            self._sleep_if_live(delay)
            return
        if not typing_already_visible:
            self._set_livechat_typing(channel, True)
        self._sleep_if_live(delay)
        self._set_livechat_typing(channel, False)

    def _split_reply_chunks(self, text, max_chunks=5, target_len=220):
        text = (text or "").strip()
        if not text:
            return []
        paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
        if len(paragraphs) > 1 and len(paragraphs) <= max_chunks:
            return paragraphs

        sentences = re.split(r"(?<=[.!?])\s+", text)
        chunks = []
        buffer = ""
        for sentence in sentences:
            sentence = sentence.strip()
            if not sentence:
                continue
            if len(buffer) + len(sentence) + 1 <= target_len:
                buffer = f"{buffer} {sentence}".strip()
            else:
                if buffer:
                    chunks.append(buffer)
                buffer = sentence
        if buffer:
            chunks.append(buffer)

        if not chunks:
            return [text]
        if len(chunks) <= max_chunks:
            return chunks

        merged = []
        bucket = ""
        per_bucket = max(1, len(chunks) // max_chunks)
        for idx, chunk in enumerate(chunks):
            bucket = f"{bucket} {chunk}".strip() if bucket else chunk
            if (idx + 1) % per_bucket == 0 or idx == len(chunks) - 1:
                merged.append(bucket)
                bucket = ""
        return merged[:max_chunks]

    def _set_livechat_typing(self, channel, is_typing):
        if channel and hasattr(channel, "_pways_ai_set_typing"):
            channel._pways_ai_set_typing(is_typing)
            self._flush_livechat_bus()

    def _send_instant_ack(self, channel, channel_type, config):
        if channel_type != "livechat" or not config.get("instant_ack_enabled"):
            return
        ack = self._format_chat_reply(config.get("instant_ack_text") or "", config)
        if not ack:
            return
        author = channel.livechat_operator_id if channel.livechat_operator_id else False
        channel.sudo().message_post(
            body=ack,
            message_type="comment",
            subtype_xmlid="mail.mt_comment",
            author_id=author.id if author else False,
        )
        self._flush_livechat_bus()

    def _log_ai_message(
        self, conversation, body, action_taken="none", intent=None, confidence=None, full_body=None
    ):
        vals = {
            "conversation_id": conversation.id,
            "author_type": "ai",
            "body": body,
            "intent": intent,
            "confidence": confidence,
            "action_taken": action_taken,
        }
        if full_body and full_body.strip() and full_body.strip() != (body or "").strip():
            vals["full_body"] = full_body.strip()
        self.env["ai.callcenter.message"].create(vals)

apply_method_logging(AICallcenterEngine)
