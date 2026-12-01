# -*- coding: utf-8 -*-
"""AI Call Center engine — main entry point and message orchestration.

The engine is split across focused modules (all extend ``ai.callcenter.engine``):

- ``engine_constants.py`` — LLM prompts and shared constants
- ``ai_engine_config.py`` — settings and configuration loading
- ``ai_engine_reply.py`` — reply formatting and direct-answer rules
- ``ai_engine_prompt.py`` — system prompt and context snippets
- ``ai_engine_llm.py`` — LLM provider dispatch and API calls
- ``ai_engine_failure.py`` — failure logging and human handoff
- ``ai_engine_actions.py`` — quote and ticket creation
- ``ai_engine_delivery.py`` — Live Chat typing and UX
- ``ai_engine_handlers.py`` — quick answers and knowledge direct replies
- ``ai_engine_whatsapp.py`` — WhatsApp delivery
"""
import logging

from odoo import _, api, fields, models

from odoo.addons.kashyap_ai_callcenter.models.log_utils import apply_method_logging

_logger = logging.getLogger(__name__)

class AICallcenterEngine(models.AbstractModel):
    """Stateless helper model - the actual brains of the AI agent.

    Call `self.env['ai.callcenter.engine'].process_incoming_message(...)`
    whenever a new inbound customer message arrives from WhatsApp or Live Chat.
    """

    _name = "ai.callcenter.engine"
    _description = "AI Call Center Engine"

    def _body_matches_keywords(self, body, csv_keywords):
        """True if any comma-separated keyword/phrase appears in body (case-insensitive)."""
        keywords = [k.strip().lower() for k in (csv_keywords or "").split(",") if k.strip()]
        return any(k in (body or "").lower() for k in keywords)

    def process_incoming_message(self, partner, channel, channel_type, body, queue=None):
        """Main entry point called from discuss.channel / whatsapp hooks.

        :param partner: res.partner record of the customer (may be empty)
        :param channel: discuss.channel record (may be empty)
        :param channel_type: 'livechat' or 'whatsapp'
        :param body: plain text of the incoming customer message
        :return: the text reply that was sent to the customer (or False)
        """
        config = self._get_config(partner=partner)
        if not config["enabled"]:
            return False

        conversation = self._get_or_create_conversation(partner, channel, channel_type)
        if not conversation.message_ids:
            self._maybe_send_offline_notice(channel, channel_type, config)
        if conversation.state == "escalated":
            if (
                channel_type == "livechat"
                and channel
                and channel.ai_cc_active
                and not channel._kashyap_has_human_operator()
            ):
                conversation.write({"state": "active"})
            else:
                return False

        conversation.write({"last_customer_message_at": fields.Datetime.now()})
        self.env["ai.callcenter.message"].create(
            {
                "conversation_id": conversation.id,
                "author_type": "customer",
                "body": body,
            }
        )

        if self._partner_rate_limited(partner, config):
            _logger.warning(
                "AI Call Center: partner %s exceeded the per-minute message rate limit — "
                "dropping this message without a reply.",
                partner.id if partner else None,
            )
            return False

        # Hard-coded keyword escalation, independent of the LLM.
        if self._body_matches_keywords(body, config["escalation_keywords"]):
            conversation.action_escalate()
            self.env["ai.callcenter.message"].create(
                {
                    "conversation_id": conversation.id,
                    "author_type": "ai",
                    "body": "Escalated automatically due to keyword match.",
                    "action_taken": "escalate",
                }
            )
            return False

        # Cheap frustration-phrase check, runs before any LLM cost is spent.
        if self._body_matches_keywords(body, config.get("frustration_keywords")):
            conversation.action_escalate()
            self.env["ai.callcenter.message"].create(
                {
                    "conversation_id": conversation.id,
                    "author_type": "ai",
                    "body": "Escalated automatically due to detected frustration.",
                    "action_taken": "escalate:frustration",
                }
            )
            return False

        livechat_thinking = (
            channel_type == "livechat"
            and channel
            and config.get("livechat_typing_enabled")
        )
        if livechat_thinking:
            self._set_livechat_typing(channel, True)

        ai_data = None
        llm_error = None
        awaiting_llm_reply = True
        try:
            option_reply = self._handle_knowledge_option_answer(
                conversation,
                partner,
                channel,
                channel_type,
                body,
                config,
                typing_already_visible=livechat_thinking,
            )
            if option_reply:
                awaiting_llm_reply = False
                return option_reply

            quick_reply = self._handle_quick_answer(
                conversation,
                partner,
                channel,
                channel_type,
                body,
                config,
                typing_already_visible=livechat_thinking,
            )
            if quick_reply:
                awaiting_llm_reply = False
                return quick_reply

            knowledge_reply = self._handle_knowledge_direct_answer(
                conversation,
                partner,
                channel,
                channel_type,
                body,
                config,
                typing_already_visible=livechat_thinking,
            )
            if knowledge_reply:
                awaiting_llm_reply = False
                return knowledge_reply

            lookup_reply = self._handle_direct_lookup(
                conversation,
                partner,
                channel,
                channel_type,
                body,
                config,
                typing_already_visible=livechat_thinking,
            )
            if lookup_reply:
                awaiting_llm_reply = False
                return lookup_reply

            cached_reply = self._handle_answer_cache(
                conversation,
                partner,
                channel,
                channel_type,
                body,
                config,
                typing_already_visible=livechat_thinking,
            )
            if cached_reply:
                awaiting_llm_reply = False
                return cached_reply

            if (
                config.get("business_hours_ai_disabled")
                and config.get("business_calendar")
                and not self._is_within_business_hours(config["business_calendar"])
            ):
                self._handle_processing_failure(
                    conversation,
                    partner,
                    channel,
                    channel_type,
                    config,
                    failure_type="outside_business_hours",
                    error_message="Outside configured business hours; AI is disabled during off-hours.",
                    customer_body=body,
                    queue=queue,
                )
                return False

            if self._daily_budget_exceeded(config):
                self._handle_processing_failure(
                    conversation,
                    partner,
                    channel,
                    channel_type,
                    config,
                    failure_type="budget_exceeded",
                    error_message="Daily LLM API call budget exceeded.",
                    customer_body=body,
                    queue=queue,
                )
                return False

            self._send_instant_ack(channel, channel_type, config)

            system_prompt = self._build_system_prompt(config, body, partner, channel_type=channel_type)
            history = self._build_history(conversation)
            ai_data, llm_error = self._call_llm(config, system_prompt, history, partner=partner)
        finally:
            if livechat_thinking and awaiting_llm_reply and not ai_data:
                self._set_livechat_typing(channel, False)

        if not ai_data:
            self._handle_processing_failure(
                conversation,
                partner,
                channel,
                channel_type,
                config,
                failure_type="llm_failure",
                error_message=llm_error or "LLM returned no response",
                customer_body=body,
                queue=queue,
            )
            return False

        full_answer = (ai_data.get("full_answer") or ai_data.get("reply") or "").strip()
        reply = self._compose_customer_reply(
            full_answer,
            ai_data.get("reply"),
            body,
            config,
        )
        action = ai_data.get("action") or "none"
        raw_confidence = ai_data.get("confidence")
        if raw_confidence is None:
            _logger.warning(
                "AI Call Center: LLM response omitted 'confidence' field (intent=%s, action=%s) — "
                "defaulting to 0.0, which will force an escalate below the confidence threshold.",
                ai_data.get("intent"), action,
            )
        confidence = float(raw_confidence or 0)

        conversation.write(
            {
                "last_intent": ai_data.get("intent"),
                "last_confidence": confidence,
                "sentiment": ai_data.get("sentiment") if ai_data.get("sentiment") in ("positive", "neutral", "negative") else "neutral",
            }
        )

        escalation_ready = ai_data.get("escalation_ready", True)
        pending_escalation = False
        if action == "escalate" and not escalation_ready:
            previous_ai_msgs = conversation.message_ids.filtered(lambda m: m.author_type == "ai")
            if previous_ai_msgs and previous_ai_msgs[-1].action_taken == "escalate_pending":
                # Already asked once — escalate for real now rather than stall forever.
                escalation_ready = True
            else:
                pending_escalation = True
                action = "none"

        if not pending_escalation and confidence < config["confidence_threshold"] and action != "escalate":
            action = "escalate"

        threshold = int(config.get("sustained_negative_turns") or 0)
        if not pending_escalation and action != "escalate" and threshold > 0 and conversation.sentiment == "negative":
            previous_sentiments = (
                conversation.message_ids.filtered(lambda m: m.author_type == "ai" and m.sentiment)
                .sorted("id", reverse=True)[: threshold - 1]
                .mapped("sentiment")
            )
            if len(previous_sentiments) == threshold - 1 and all(s == "negative" for s in previous_sentiments):
                action = "escalate"

        matched_rule = self.env["ai.callcenter.automation.rule"].sudo().find_matching_rule(
            ai_data.get("intent"), confidence, company_id=self.env.company.id
        )
        if matched_rule and not pending_escalation:
            if matched_rule.action == "escalate":
                # Deferred to the existing action-dispatch block below (same as the
                # confidence-threshold/sustained-sentiment checks above) so escalation
                # only actually happens once, through the one code path that also
                # delivers the hand-off message - never called directly here.
                action = "escalate"
            else:
                matched_rule._apply(conversation)

        action_taken = "none"
        if action == "create_quote" and config["auto_create_quote"]:
            sale_order = self._create_quote(conversation, partner, config, ai_data.get("quote_lines"))
            if sale_order:
                action_taken = f"quote:{sale_order.name}"
                # Real bug, 2026-08-10 live behavioral check: this unconditionally
                # appended the internal quotation number to the customer-facing reply,
                # regardless of what the LLM itself said - a deterministic, code-level
                # instance of the exact leak the system prompt's "never mention the
                # internal record" rule (engine_constants.py) is meant to prevent, not
                # something the LLM chose to say. Generic acknowledgment instead.
                reply = self._format_chat_reply(
                    f"{reply} I've put together a quote for you — let me know if you'd "
                    "like to proceed.",
                    config,
                )
                self._create_lead_for_quote(conversation, partner, config, ai_data)
        elif action == "create_ticket" and config["auto_create_ticket"]:
            ticket = self._create_via_data_access(
                "create_ticket", conversation, partner, config, ai_data
            ) or self._create_ticket(conversation, partner, config, ai_data)
            if ticket:
                action_taken = f"ticket:{ticket.id}"
                # Same fix as the quote branch above - was leaking the internal ticket id.
                reply = self._format_chat_reply(
                    f"{reply} I've logged this with our support team so they can help "
                    "further.",
                    config,
                )
        elif action in ("create_quote", "create_ticket"):
            # Real bug, 2026-08-05 audit (M3): reachable when the LLM chose this action
            # despite the disabled-action override note now added to the system prompt
            # (models/ai_engine_prompt.py) - a free/lightweight model can still ignore
            # instructions. Previously fell straight through to here with action_taken
            # silently staying "none" and nothing logged. Now at least visible, same
            # "make a silent gap loud via logging" fix already used for the 2026-07-16
            # missing-confidence bug.
            _logger.warning(
                "AI Call Center: LLM chose action=%s for conversation %s but it is "
                "disabled in Settings (auto_create_%s=False) - ignoring.",
                action, conversation.id, action.replace("create_", ""),
            )
        elif config.get("data_access_enabled") and action not in ("none", "escalate", "create_quote", "create_ticket"):
            record = self._create_via_data_access(action, conversation, partner, config, ai_data)
            if record:
                action_taken = f"create:{record._name}:{record.id}"
                # Real bug, 2026-08-10 live behavioral check: this was the actual root
                # cause of a live-observed leak ("I've created AI Check Customer -
                # keyboard catalog inquiry for you.") - record.display_name is an
                # internal field value (e.g. a crm.lead's own name), unconditionally
                # appended regardless of what the LLM's own reply said. Generic
                # acknowledgment instead, matching the system prompt's own documented
                # "never mention the internal record" rule.
                reply = self._format_chat_reply(
                    f"{reply} I've noted this down for our team.",
                    config,
                )
        elif action == "escalate":
            action_taken = "escalate"
            reply = self._format_chat_reply(
                f"{reply} Let me connect you with our team right away.",
                config,
            )
        elif pending_escalation:
            action_taken = "escalate_pending"
            reply = self._format_chat_reply(reply, config)

        self.env["ai.callcenter.message"].create(
            {
                "conversation_id": conversation.id,
                "author_type": "ai",
                "body": reply,
                "full_body": full_answer if full_answer and full_answer != reply else False,
                "intent": ai_data.get("intent"),
                "confidence": confidence,
                "action_taken": action_taken,
                "sentiment": conversation.sentiment,
            }
        )

        if (
            config.get("answer_cache_enabled")
            and action_taken == "none"
            and ai_data.get("intent") == "general_question"
        ):
            # Only cache genuinely generic replies (no side effect, no customer-specific
            # data source) - never order/ticket/account-specific answers, so the cache can
            # never serve one customer's personal data back to a different customer.
            self.env["ai.callcenter.answer.cache"].sudo().store(
                body, channel_type, reply, company_id=self.env.company.id,
                lang=config.get("company_lang_code"),
            )

        if channel:
            self._deliver_reply(
                conversation,
                partner,
                channel,
                channel_type,
                reply,
                config,
                typing_already_visible=livechat_thinking,
            )
        elif channel_type == "whatsapp" and partner:
            self._deliver_whatsapp_reply(conversation, partner, reply, config)

        if action == "escalate":
            conversation.action_escalate(forward_operator=bool(config.get("failure_forward_operator", True)))

        return reply

apply_method_logging(AICallcenterEngine)
