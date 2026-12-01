# -*- coding: utf-8 -*-
"""Failure logging, handoff, and queue error handling."""
import logging

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import config as odoo_config
from odoo.tools import html2plaintext

from odoo.addons.kashyap_ai_callcenter.models.engine_constants import (
    DEFAULT_REPLY_MAX_CHARS,
    RESPONSE_SCHEMA_INSTRUCTIONS,
)
from odoo.addons.kashyap_ai_callcenter.models.log_utils import apply_method_logging

_logger = logging.getLogger(__name__)


class AICallcenterEngine(models.AbstractModel):
    _inherit = "ai.callcenter.engine"

    def _log_failure(
        self,
        failure_type,
        error_message,
        *,
        conversation=None,
        queue=None,
        partner=None,
        channel=None,
        channel_type=None,
        customer_message=None,
        technical_detail=None,
        handoff_message=None,
    ):
        return self.env["ai.callcenter.failure.log"].sudo().create(
            {
                "failure_type": failure_type,
                "error_message": error_message,
                "technical_detail": technical_detail or "",
                "conversation_id": conversation.id if conversation else False,
                "queue_id": queue.id if queue else False,
                "partner_id": partner.id if partner else False,
                "channel_id": channel.id if channel else False,
                "channel_type": channel_type or "other",
                "customer_message": customer_message or "",
                "handoff_message": handoff_message or "",
            }
        )

    def _handle_processing_failure(
        self,
        conversation,
        partner,
        channel,
        channel_type,
        config,
        failure_type,
        error_message,
        customer_body=None,
        queue=None,
        technical_detail=None,
    ):
        """Log the failure, tell the customer we are redirecting, and hand off to a human."""
        if conversation.state == "escalated":
            return (config.get("failure_handoff_message") or "").strip()
        if channel and channel_type == "livechat":
            self._set_livechat_typing(channel, False)
        handoff_message = self._format_chat_reply(
            (config.get("failure_handoff_message") or "").strip()
            or (
                "I'm sorry — I'm having trouble assisting you right now. "
                "I'm redirecting you to one of our representatives who will help you shortly. "
                "Please stay connected."
            ),
            config,
        )
        self._log_failure(
            failure_type,
            error_message,
            conversation=conversation,
            queue=queue,
            partner=partner,
            channel=channel,
            channel_type=channel_type,
            customer_message=customer_body,
            technical_detail=technical_detail,
            handoff_message=handoff_message,
        )
        self.env["ai.callcenter.message"].create(
            {
                "conversation_id": conversation.id,
                "author_type": "ai",
                "body": f"[Failure] {error_message}",
                "action_taken": f"failure:{failure_type}",
            }
        )
        conversation.action_escalate(
            customer_message=handoff_message,
            forward_operator=bool(config.get("failure_forward_operator")),
            failure_escalation=True,
        )
        return handoff_message

    def _fail_queue_job_with_handoff(self, job, error_message, failure_type="queue_failure"):
        """Immediately notify the customer and forward when a queue job fails."""
        config = self._get_config()
        conversation = self._get_or_create_conversation(
            job.partner_id, job.channel_id, job.channel_type
        )
        # Defense-in-depth: a quote/ticket/lead may have already been created earlier in
        # this same turn before something else failed. The customer still gets the normal
        # "having trouble" message (that side effect isn't undone), but an agent reviewing
        # the failure log should not be left unaware a real record already exists.
        technical_detail = None
        recent_cutoff = fields.Datetime.subtract(fields.Datetime.now(), minutes=2)
        recent_names = []
        for recordset in (conversation.sale_order_ids, conversation.ticket_ids, conversation.lead_ids):
            recent_names += recordset.filtered(lambda r: r.create_date >= recent_cutoff).mapped("display_name")
        if recent_names:
            technical_detail = (
                "Note: the following record(s) were already created this turn before "
                "the failure: " + ", ".join(recent_names)
            )
        try:
            return self._handle_processing_failure(
                conversation,
                job.partner_id,
                job.channel_id,
                job.channel_type,
                config,
                failure_type=failure_type,
                error_message=error_message,
                customer_body=job.body,
                queue=job,
                technical_detail=technical_detail,
            )
        except Exception:
            _logger.exception(
                "AI Call Center: handoff failed for queue job %s — posting fallback message",
                job.id,
            )
            fallback = (
                config.get("failure_handoff_message")
                or "I'm sorry — I'm having trouble right now. "
                "A representative will help you shortly. Please stay connected."
            )
            # Real bug, 2026-08-10 audit (M2): this fallback only ever handled the
            # livechat channel (job.channel_id is always falsy for WhatsApp - no
            # discuss.channel is involved), so a WhatsApp customer hitting this same
            # failure got neither the fallback message nor an escalated conversation
            # state, while a livechat customer got both.
            if job.channel_id and job.channel_type == "livechat":
                self._set_livechat_typing(job.channel_id, False)
                author = job.channel_id._kashyap_ai_author_partner()
                job.channel_id.sudo().message_post(
                    body=fallback,
                    message_type="comment",
                    subtype_xmlid="mail.mt_comment",
                    author_id=author.id if author else False,
                )
                job.channel_id.sudo().write({
                    "ai_cc_active": False,
                    "livechat_status": "need_help",
                })
            elif job.channel_type == "whatsapp" and job.partner_id:
                # already_escalating=True since conversation.write below already marks
                # this escalated - avoids the 2026-08-05 recursion class if this send
                # itself also fails.
                self._deliver_whatsapp_message(
                    conversation, job.partner_id, fallback, already_escalating=True
                )
            conversation.write({"state": "escalated"})
            return False

apply_method_logging(AICallcenterEngine)
