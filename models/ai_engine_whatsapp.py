# -*- coding: utf-8 -*-
"""Live Chat typing, message delivery, and WhatsApp outbound for the AI engine."""
import json
import logging
import re
import time

from odoo import _, api, fields, models
from odoo.tools import config as odoo_config

from odoo.addons.kashyap_ai_callcenter.models.log_utils import apply_method_logging

_logger = logging.getLogger(__name__)


class AICallcenterEngine(models.AbstractModel):
    _inherit = "ai.callcenter.engine"

    # ------------------------------------------------------------------
    # Reply delivery - aware of WhatsApp's 24h free-form messaging window
    # ------------------------------------------------------------------
    def _within_whatsapp_window(self, conversation, hours=24):
        if not conversation.last_customer_message_at:
            return False
        delta = fields.Datetime.now() - conversation.last_customer_message_at
        return delta.total_seconds() < hours * 3600

    def _deliver_reply(
        self,
        conversation,
        partner,
        channel,
        channel_type,
        reply,
        config,
        typing_already_visible=False,
    ):
        reply = self._format_chat_reply(reply, config)
        if channel_type == "livechat":
            author = channel._kashyap_ai_author_partner()
            if reply and config.get("reply_chunked", True):
                chunks = self._split_reply_chunks(reply)
            else:
                chunks = [reply] if reply else []
            delay = max(0.4, (config.get("reply_chunk_delay_ms") or 900) / 1000.0)
            suggested = []
            if config.get("quick_answer_enabled", True):
                suggested = self.env["ai.callcenter.quick.answer"].sudo().get_suggested_replies(
                    channel_type, company_id=self.env.company.id,
                )

            try:
                for index, chunk in enumerate(chunks):
                    if not chunk:
                        continue
                    self._pause_with_typing(
                        channel,
                        config,
                        chunk,
                        typing_already_visible=typing_already_visible and index == 0,
                    )
                    is_last_chunk = index == len(chunks) - 1
                    posted = channel.sudo().message_post(
                        body=chunk,
                        message_type="comment",
                        subtype_xmlid="mail.mt_comment",
                        author_id=author.id if author else False,
                        ai_cc_typewriter=bool(config.get("reply_typewriter_enabled", True)),
                        ai_cc_quick_replies=json.dumps(suggested) if is_last_chunk and suggested else False,
                    )
                    self._flush_livechat_bus()
                    if index < len(chunks) - 1:
                        self._sleep_if_live(delay)
            finally:
                self._set_livechat_typing(channel, False)
            return
        if channel_type == "whatsapp":
            self._deliver_whatsapp_reply(conversation, partner, reply, config)

    def _deliver_whatsapp_reply(self, conversation, partner, reply, config):
        if self._within_whatsapp_window(conversation):
            self._deliver_whatsapp_message(conversation, partner, reply)
            return
        self._send_whatsapp_reengagement(conversation, partner, reply, config)

    def _send_followup_reminder(self, conversation, reminder_text, action_taken="followup_reminder"):
        """8.2 — shared delivery for stale-record follow-up crons (tickets, leads; quote
        follow-ups keep their own long-standing sale_order.py implementation unchanged).
        Posts on whichever channel the conversation originated on and logs it, same as
        every other AI-authored message in this module."""
        if not conversation:
            return False
        if conversation.channel_type == "livechat" and conversation.channel_id:
            conversation.channel_id.sudo().message_post(
                body=reminder_text, message_type="comment", subtype_xmlid="mail.mt_comment"
            )
        elif conversation.channel_type == "whatsapp" and conversation.partner_id:
            # Real bug, 2026-08-10 audit (H3): every proactive follow-up call site
            # (this method, used by stale-ticket/stale-lead/abandonment-recovery crons)
            # called _deliver_whatsapp_message unconditionally, with no 24h-window
            # check - unlike the normal AI-reply path, which already branches to the
            # template-based re-engagement send when the window has expired. Outside
            # the window, Meta's real API rejects a free-form send; the exception was
            # swallowed inside _deliver_whatsapp_message and silently turned into an
            # unconditional force-escalate with zero message ever reaching the
            # customer - while this method still reported success below regardless.
            if self._within_whatsapp_window(conversation):
                delivered = self._deliver_whatsapp_message(
                    conversation, conversation.partner_id, reminder_text
                )
            else:
                delivered = self._send_whatsapp_reengagement(
                    conversation, conversation.partner_id, reminder_text, {}
                )
            if not delivered:
                # Don't mark this reminder "sent" on a real delivery failure - leaving
                # the flag False lets the cron pick it up again on its next run instead
                # of silently giving up after one failed attempt.
                return False
        else:
            return False
        self.env["ai.callcenter.message"].create({
            "conversation_id": conversation.id,
            "author_type": "ai",
            "body": reminder_text,
            "action_taken": action_taken,
        })
        return True

    def _deliver_whatsapp_message(self, conversation, partner, reply, already_escalating=False):
        """already_escalating=True is used by action_escalate's own WhatsApp
        notification step (ai_conversation.py). Real bug found 2026-08-05 while
        debugging an unrelated test: calling conversation.action_escalate() again from
        inside this method's failure paths, when THIS call is itself part of
        action_escalate() trying to notify the customer, recurses infinitely -
        action_escalate -> _deliver_whatsapp_message -> (no phone/send failure) ->
        action_escalate -> ... forever, since the caller's own
        rec.write({"state": "escalated"}) never runs until this call returns. Every
        other caller (normal reply/reminder delivery, not itself inside an escalate
        flow) keeps the original re-escalate-on-failure behavior unchanged."""
        api = self.env["ai.callcenter.whatsapp.api"].sudo()
        phone = api.get_partner_phone(partner)
        if not phone:
            _logger.warning(
                "AI Call Center: cannot deliver WhatsApp reply for conversation %s - no phone on partner %s",
                conversation.id,
                partner.id,
            )
            if already_escalating:
                return False
            conversation.action_escalate()
            self.env["ai.callcenter.message"].create({
                "conversation_id": conversation.id,
                "author_type": "ai",
                "body": "Could not deliver reply: no WhatsApp phone number on file. Escalated to a human.",
                "action_taken": "escalate_no_phone",
            })
            return False
        try:
            api.send_message(phone, reply)
            return True
        except Exception:
            _logger.exception(
                "AI Call Center: failed to send WhatsApp message for conversation %s",
                conversation.id,
            )
            if not already_escalating:
                conversation.action_escalate()
            return False

    def _send_whatsapp_reengagement(self, conversation, partner, reply, config, already_escalating=False):
        """already_escalating=True mirrors _deliver_whatsapp_message's own parameter
        (2026-08-05 fix) - this method previously called action_escalate()
        unconditionally on all 3 failure branches with no such guard. Currently safe in
        practice only because action_escalate's own WhatsApp branch re-checks the same
        window and finds it still expired, taking a log-and-skip path instead of
        attempting another send - an implicit invariant, not a structural one (2026-08-10
        audit, LOW finding). Made explicit here so it can't silently break if that
        sibling logic ever changes."""
        template = self.env["ai.callcenter.whatsapp.template"].sudo().get_reengagement_template(
            company_id=self.env.company.id
        )
        template_name = template.template_name if template else None
        if not template_name or not partner:
            _logger.warning(
                "AI Call Center: WhatsApp 24h window expired for conversation %s and no "
                "re-engagement template is configured (Settings > AI Call Center). "
                "Reply was not delivered: %s",
                conversation.id,
                reply,
            )
            if already_escalating:
                return False
            conversation.action_escalate()
            self.env["ai.callcenter.message"].create(
                {
                    "conversation_id": conversation.id,
                    "author_type": "ai",
                    "body": "Could not deliver reply: WhatsApp 24h window has expired and no "
                            "re-engagement template is configured. Escalated to a human.",
                    "action_taken": "escalate_no_template",
                }
            )
            return False

        api = self.env["ai.callcenter.whatsapp.api"].sudo()
        phone = api.get_partner_phone(partner)
        if not phone:
            if not already_escalating:
                conversation.action_escalate()
            return False

        try:
            lang_code = template.language_code or "en"
            api.send_template(phone, template_name, reply, language_code=lang_code)
            self.env["ai.callcenter.message"].create(
                {
                    "conversation_id": conversation.id,
                    "author_type": "ai",
                    "body": reply,
                    "action_taken": "whatsapp_template_reengagement",
                }
            )
            return True
        except Exception:
            _logger.exception(
                "AI Call Center: failed to send WhatsApp re-engagement template for conversation %s",
                conversation.id,
            )
            if not already_escalating:
                conversation.action_escalate()
            return False

apply_method_logging(AICallcenterEngine)
