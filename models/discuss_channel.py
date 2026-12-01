# -*- coding: utf-8 -*-
import logging
import re

from odoo import api, fields, models
from odoo.addons.mail.tools.discuss import Store

_logger = logging.getLogger(__name__)

AI_CHANNEL_TYPES = ("livechat",)


class DiscussChannel(models.Model):
    _inherit = "discuss.channel"

    ai_cc_active = fields.Boolean(
        string="AI Assistant Active",
        default=False,
        help="When set, inbound customer messages on this Live Chat channel "
             "are handled by the Kashyap AI agent (after the welcome chatbot menu).",
    )
    ai_cc_typewriter_enabled = fields.Boolean(
        compute="_compute_ai_cc_typewriter_settings",
        help="Live Chat typewriter effect enabled (from AI Call Center settings).",
    )
    ai_cc_typewriter_ms = fields.Integer(
        compute="_compute_ai_cc_typewriter_settings",
        help="Milliseconds per character for the on-screen typewriter effect.",
    )

    @api.depends()
    def _compute_ai_cc_typewriter_settings(self):
        icp = self.env["ir.config_parameter"].sudo()
        enabled = icp.get_param(
            "kashyap_ai_callcenter.reply_typewriter_enabled", "True"
        ) in ("True", "1", True)
        ms = max(10, min(int(icp.get_param("kashyap_ai_callcenter.reply_typewriter_ms", 28) or 28), 120))
        for channel in self:
            channel.ai_cc_typewriter_enabled = enabled
            channel.ai_cc_typewriter_ms = ms

    def _get_message_create_valid_field_names(self):
        """Allow AI engine to mark typewriter replies and quick-reply chips at message
        creation time."""
        return super()._get_message_create_valid_field_names() | {
            "ai_cc_typewriter", "ai_cc_quick_replies",
        }

    def message_post(self, *, message_type="notification", partner_ids=None, **kwargs):
        message = super().message_post(
            message_type=message_type,
            partner_ids=partner_ids,
            **kwargs,
        )

        try:
            self._kashyap_ai_maybe_reply(message, message_type)
        except Exception:
            _logger.exception(
                "AI Call Center: failed to process inbound message on channel %s", self.id
            )

        return message

    def _kashyap_ai_get_livechat_mode(self):
        return (
            self.env["ir.config_parameter"]
            .sudo()
            .get_param("kashyap_ai_callcenter.livechat_mode", "hybrid_chatbot")
        )

    def _kashyap_ai_is_enabled(self):
        enabled = (
            self.env["ir.config_parameter"]
            .sudo()
            .get_param("kashyap_ai_callcenter.enabled", "False")
        )
        return enabled in ("True", "1")

    def _kashyap_ai_author_partner(self):
        """Partner used as message author when the AI posts. Prefers an explicitly
        configured dedicated bot identity (Settings > AI Call Center); falls back to the
        channel's own livechat operator — today's default, unchanged when nothing is
        configured, so this is backward compatible with every existing install."""
        bot_partner_id = self.env["ir.config_parameter"].sudo().get_param(
            "kashyap_ai_callcenter.bot_partner_id"
        )
        if bot_partner_id:
            partner = self.env["res.partner"].browse(int(bot_partner_id)).exists()
            if partner:
                return partner
        return self.livechat_operator_id

    def _kashyap_has_human_operator(self):
        """Return True once a real human agent (not the chatbot) owns the session."""
        self.ensure_one()
        bot_partners = self.env["res.partner"]
        bot_members = self.channel_member_ids.filtered(
            lambda m: m.livechat_member_type == "bot"
        )
        bot_partners |= bot_members.partner_id
        if self.chatbot_message_ids:
            bot_partners |= self.chatbot_message_ids.mapped(
                "script_step_id.chatbot_script_id.operator_partner_id"
            )
        if not bot_partners and self.ai_cc_active and self.livechat_operator_id:
            bot_partners = self.livechat_operator_id
        configured_bot = self._kashyap_ai_author_partner()
        if configured_bot:
            bot_partners |= configured_bot

        human_agent_history = self.livechat_agent_history_ids.filtered(
            lambda h: h.livechat_member_type == "agent"
            and h.partner_id not in bot_partners
            and h.partner_id.user_ids
        )
        if human_agent_history:
            return True

        operator = self.livechat_operator_id
        if (
            operator
            and operator.user_ids
            and operator not in bot_partners
            and self.channel_member_ids.filtered(
                lambda m: m.partner_id == operator and m.livechat_member_type == "agent"
            )
        ):
            return True
        return False

    def _kashyap_ai_should_handle_livechat(self):
        """Return True when this channel should enqueue messages for the AI engine."""
        self.ensure_one()
        if not self._kashyap_ai_is_enabled():
            return False
        if self.channel_type not in AI_CHANNEL_TYPES:
            return False
        if self.livechat_channel_id and not self.livechat_channel_id.ai_cc_enabled:
            return False
        if self._kashyap_has_human_operator():
            return False
        if self.chatbot_current_step_id:
            step = self.chatbot_current_step_id
            if step.step_type != "forward_ai":
                return False
        mode = self._kashyap_ai_get_livechat_mode()
        if mode == "ai_only":
            return True
        return bool(self.ai_cc_active)

    def _to_store_defaults(self, target):
        return super()._to_store_defaults(target) + [
            Store.Attr(
                "ai_cc_active",
                predicate=lambda channel: channel.channel_type == "livechat",
            ),
            Store.Attr(
                "ai_cc_typewriter_enabled",
                predicate=lambda channel: channel.channel_type == "livechat",
            ),
            Store.Attr(
                "ai_cc_typewriter_ms",
                predicate=lambda channel: channel.channel_type == "livechat",
            ),
        ]

    def _kashyap_activate_ai_mode(self):
        """Leave the scripted chatbot UI and keep the session open for AI replies."""
        self.ensure_one()
        self.sudo().write({
            "ai_cc_active": True,
            "chatbot_current_step_id": False,
        })
        Store(bus_channel=self).add(
            self,
            ["ai_cc_active", "ai_cc_typewriter_enabled", "ai_cc_typewriter_ms"],
        ).bus_send()

    def _kashyap_forward_ai_assistant(self, chatbot_script_step):
        """Hand off from the scripted chatbot to the Kashyap AI agent.

        Unlike the main AI-reply path (``_kashyap_ai_maybe_reply``), this used to have no
        failure safety net at all — an exception here would surface as a bare JSON-RPC
        error with nothing logged, leaving the customer stuck on the menu with no
        explanation. Mirrors the same log-and-handoff pattern the rest of the module uses.
        """
        self.ensure_one()
        try:
            handoff_html = (
                chatbot_script_step.message
                or "I'm your AI assistant. Ask me anything — I can help with products, "
                   "orders, and support questions."
            )
            message = self._chatbot_post_message(
                chatbot_script_step.chatbot_script_id,
                handoff_html,
            )
            self._kashyap_activate_ai_mode()
            return message
        except Exception as exc:
            _logger.exception(
                "AI Call Center: forward_ai handoff failed on channel %s", self.id
            )
            self.env["ai.callcenter.engine"].sudo()._log_failure(
                "other",
                str(exc),
                channel=self,
                channel_type="livechat",
                technical_detail="_kashyap_forward_ai_assistant raised while processing the "
                                  "forward_ai chatbot step.",
            )
            return self.sudo()._kashyap_handoff_to_human_agent(
                "I'm sorry — I ran into a problem connecting you with our AI assistant. "
                "Let me get a team member for you instead.",
            )

    def _kashyap_ai_deactivate(self):
        self.write({"ai_cc_active": False})

    def _kashyap_handoff_to_human_agent(self, customer_message, forward_operator=True):
        """Post a handoff message and try to connect a human live chat operator.

        Returns True when a human operator actually joined the channel.
        """
        self.ensure_one()
        human_before = self._kashyap_has_human_operator()

        author = self._kashyap_ai_author_partner()
        self.sudo().message_post(
            body=customer_message,
            message_type="comment",
            subtype_xmlid="mail.mt_comment",
            author_id=author.id if author else False,
        )

        if not forward_operator or not self.livechat_channel_id:
            if self.channel_type == "livechat" and not self.livechat_end_dt:
                self.sudo().write({"livechat_status": "need_help"})
            return False

        self.sudo().write({"chatbot_current_step_id": False})
        self.sudo()._forward_human_operator()
        if self._kashyap_has_human_operator() and not human_before:
            self._kashyap_ai_deactivate()
            return True

        if getattr(self, "livechat_failure", None) == "no_agent" and not self.livechat_end_dt:
            self.sudo().write({"livechat_status": "need_help"})
        return False

    def _kashyap_ai_set_typing(self, is_typing):
        """Show or hide the Live Chat typing indicator for the bot operator."""
        self.ensure_one()
        if self.channel_type != "livechat":
            return
        bot_partner = self.livechat_operator_id
        if not bot_partner:
            return
        member = self.channel_member_ids.filtered(lambda m: m.partner_id == bot_partner)[:1]
        if member:
            member.sudo()._notify_typing(is_typing)

    def _to_store(self, store, fields):
        super()._to_store(store, fields)

    @api.model
    def _kashyap_ai_partner_is_internal(self, partner):
        """True if this partner is linked to ANY Odoo user, active or not.

        Real bug found 2026-08-06: plain `partner.user_ids` respects Odoo's default
        active_test, so it comes back EMPTY for a partner whose only linked user is
        inactive - which is exactly OdooBot (`res.users` id 1, `__system__`, always
        `active=False`). Any AI-authored message posted with no explicit author_id
        (e.g. a cron's `message_post`, which defaults to `self.env.user`, OdooBot
        during cron execution) was silently misidentified as customer input by every
        `.user_ids`-based guard, got enqueued, and the AI ended up replying to its own
        message - the "2 replies for 1 message" bug seen live in the demo recording.
        Use this helper everywhere a partner needs to be recognized as internal/bot,
        not the raw `.user_ids` truthiness check."""
        return bool(partner.with_context(active_test=False).user_ids)

    def _kashyap_ai_resolve_customer_partner(self, message):
        """Resolve the customer partner for Odoo 19 livechat (partner or guest authors)."""
        self.ensure_one()
        author = message.author_id
        if author and not self._kashyap_ai_partner_is_internal(author):
            return author

        guest = message.author_guest_id
        if guest:
            if guest.email:
                partner = self.env["res.partner"].sudo().search(
                    [("email", "=ilike", guest.email)], limit=1
                )
                # LOW finding, 2026-08-10 audit: a guest supplying an email that
                # happens to match an existing INTERNAL partner's address (e.g. a
                # customer who knows a staff member's email) used to get that internal
                # partner linked as the conversation's customer. Skip the match and
                # fall through to creating a fresh guest partner instead.
                if partner and not self._kashyap_ai_partner_is_internal(partner):
                    return partner
            return self.env["res.partner"].sudo().create({
                "name": guest.name or "Live Chat Visitor",
                "email": guest.email or False,
                "comment": "Auto-created from Live Chat guest session.",
            })

        if hasattr(self, "livechat_customer_partner_ids"):
            partner = self.livechat_customer_partner_ids[:1]
            if partner:
                return partner

        customer_partners = self.channel_partner_ids.filtered(
            lambda p: not self._kashyap_ai_partner_is_internal(p)
        )
        return customer_partners[:1] if customer_partners else self.env["res.partner"]

    def _kashyap_ai_is_bot_author(self, author):
        if not author:
            return False
        if self.livechat_operator_id and author == self.livechat_operator_id:
            return True
        if author == self._kashyap_ai_author_partner():
            return True
        if self.chatbot_message_ids:
            bot_partners = self.chatbot_message_ids.mapped(
                "script_step_id.chatbot_script_id.operator_partner_id"
            )
            if author in bot_partners:
                return True
        return False

    def _kashyap_ai_maybe_reply(self, message, message_type):
        self.ensure_one()
        if not message:
            return

        if self.channel_type not in AI_CHANNEL_TYPES:
            return

        if not self._kashyap_ai_should_handle_livechat():
            return

        if message_type in ("notification", "user_notification"):
            return
        if message.message_type in ("notification", "user_notification"):
            return

        author = message.author_id
        if author and self._kashyap_ai_partner_is_internal(author):
            return
        if self._kashyap_ai_is_bot_author(author):
            return

        body = message.body or ""
        plain_body = re.sub("<[^<]+?>", " ", body).strip()
        if not plain_body:
            return

        partner = self._kashyap_ai_resolve_customer_partner(message)

        try:
            self.env["ai.callcenter.queue"].sudo().create({
                "partner_id": partner.id if partner else False,
                "channel_id": self.id,
                "channel_type": "livechat",
                "body": plain_body,
                # Capture the company that's actually correct right now (already resolved
                # by Odoo's normal per-request/website routing) - defensive, don't rely
                # solely on the field default once this call is wrapped in .sudo().
                "company_id": self.env.company.id,
            })
        except Exception:
            # Real bug, 2026-08-05 audit (M1): a queue.create() failure here used to be
            # swallowed by message_post()'s outer log-only except (see above) with zero
            # customer-visible signal and zero failure-log entry - the message was simply
            # lost. Now logged to the same failure log every other error path uses, and
            # the customer gets the same "having trouble" handoff instead of silence.
            _logger.exception(
                "AI Call Center: failed to enqueue inbound message on channel %s", self.id
            )
            engine = self.env["ai.callcenter.engine"].sudo()
            config = engine._get_config(company=self.env.company)
            handoff_message = (
                (config.get("failure_handoff_message") or "").strip()
                or "I'm sorry - I'm having trouble right now. A representative will help "
                "you shortly. Please stay connected."
            )
            engine._log_failure(
                "queue_failure",
                "queue.create() raised while enqueueing an inbound livechat message",
                channel=self,
                channel_type="livechat",
                partner=partner,
                customer_message=plain_body,
                handoff_message=handoff_message,
            )
            self.sudo().message_post(
                body=handoff_message, message_type="comment", subtype_xmlid="mail.mt_comment",
            )
            return
        cron = self.env.ref("kashyap_ai_callcenter.ir_cron_ai_process_queue", raise_if_not_found=False)
        if cron:
            cron.sudo()._trigger()


from .log_utils import apply_method_logging

apply_method_logging(DiscussChannel)
