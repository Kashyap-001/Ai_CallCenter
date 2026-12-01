# -*- coding: utf-8 -*-
import json
from unittest.mock import patch

from odoo import Command, fields
from odoo.tests import TransactionCase, tagged


def _llm_payload(*, action="none", confidence=0.95, reply="AI reply"):
    return {
        "reply": reply,
        "intent": "general_question",
        "sentiment": "neutral",
        "confidence": confidence,
        "action": action,
        "quote_lines": [],
        "ticket_priority": "1",
        "ticket_category": "General",
        "ticket_summary": "",
    }


@tagged("post_install", "-at_install")
class TestLivechatMultiMessage(TransactionCase):
    """Ensure the AI keeps replying across long live chat sessions."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        icp = cls.env["ir.config_parameter"].sudo()
        icp.set_param("kashyap_ai_callcenter.enabled", "True")
        icp.set_param("kashyap_ai_callcenter.instant_ack_enabled", "False")
        icp.set_param("kashyap_ai_callcenter.livechat_typing_enabled", "False")
        icp.set_param("kashyap_ai_callcenter.confidence_threshold", "0.55")
        icp.set_param("kashyap_ai_callcenter.failure_forward_operator", "True")

        cls.operator_user = cls.env.ref("base.user_admin")
        cls.livechat_channel = cls.env["im_livechat.channel"].create({
            "name": "AI Test Live Chat",
            "user_ids": [(6, 0, [cls.operator_user.id])],
        })
        cls.bot_partner = cls.env["res.partner"].create({"name": "AI Bot Operator"})
        cls.customer = cls.env["res.partner"].create({"name": "Test Visitor"})

    def _create_discuss_channel(self):
        return self.env["discuss.channel"].create({
            "name": "Visitor session",
            "channel_type": "livechat",
            "livechat_channel_id": self.livechat_channel.id,
            "livechat_operator_id": self.bot_partner.id,
            "ai_cc_active": True,
            "channel_member_ids": [
                Command.create({
                    "partner_id": self.bot_partner.id,
                    "livechat_member_type": "bot",
                }),
                Command.create({
                    "partner_id": self.customer.id,
                    "livechat_member_type": "visitor",
                }),
            ],
        })

    def _post_customer_message(self, channel, body):
        channel.message_post(
            body=body,
            message_type="comment",
            author_id=self.customer.id,
        )

    def _drain_queue(self):
        Queue = self.env["ai.callcenter.queue"].sudo()
        Engine = self.env["ai.callcenter.engine"].sudo()
        for job in Queue.search([("state", "=", "pending")], order="create_date asc"):
            job.write({"state": "processing"})
            Engine.process_incoming_message(
                job.partner_id,
                job.channel_id,
                job.channel_type,
                job.body,
                queue=job,
            )
            job.write({"state": "done", "processed_date": fields.Datetime.now()})

    def _mock_llm_factory(self, escalate_on=None):
        call_count = {"n": 0}

        def _mock_llm(_self, _config, _system_prompt, _history, *args, **kwargs):
            # Signature-agnostic on purpose (*args/**kwargs, not fixed named params) -
            # 2026-08-05 audit (M7): a fixed-signature mock here has broken silently
            # before whenever a new kwarg was added to real _call_llm call sites. This
            # mock needs real call-count state across invocations (to escalate on a
            # specific call), so a plain return_value=/side_effect= Mock can't replace
            # it - but it doesn't need to care about any kwarg's name or presence.
            call_count["n"] += 1
            action = "escalate" if escalate_on and call_count["n"] == escalate_on else "none"
            return _llm_payload(
                action=action,
                reply=f"AI reply #{call_count['n']}",
            ), None

        return _mock_llm, call_count

    def test_fifteen_customer_messages_all_get_ai_replies(self):
        channel = self._create_discuss_channel()
        mock_llm, _counter = self._mock_llm_factory()

        with patch.object(type(self.env["ai.callcenter.engine"]), "_call_llm", mock_llm):
            for index in range(15):
                self._post_customer_message(channel, f"Customer question {index + 1}")
                self._drain_queue()

        conversation = self.env["ai.callcenter.conversation"].search(
            [("channel_id", "=", channel.id)], limit=1
        )
        customer_msgs = conversation.message_ids.filtered(
            lambda m: m.author_type == "customer"
        )
        ai_msgs = conversation.message_ids.filtered(lambda m: m.author_type == "ai")

        self.assertTrue(channel._kashyap_ai_should_handle_livechat())
        self.assertEqual(len(customer_msgs), 15, "Expected 15 logged customer messages")
        self.assertEqual(len(ai_msgs), 15, "Expected 15 AI replies in the conversation log")
        self.assertEqual(conversation.state, "active")
        self.assertTrue(channel.ai_cc_active, "AI mode must stay active for the full session")
        failed_jobs = self.env["ai.callcenter.queue"].search(
            [("channel_id", "=", channel.id), ("state", "=", "failed")]
        )
        self.assertFalse(failed_jobs, "Queue jobs should not permanently fail")

    def test_escalation_without_human_does_not_stop_ai(self):
        """LLM escalation must not kill AI when no live chat operator is available."""
        self.livechat_channel.user_ids = [(5, 0, 0)]
        channel = self._create_discuss_channel()
        mock_llm, _counter = self._mock_llm_factory(escalate_on=2)

        with patch.object(type(self.env["ai.callcenter.engine"]), "_call_llm", mock_llm):
            for index in range(15):
                self._post_customer_message(channel, f"Need help {index + 1}")
                self._drain_queue()

        conversation = self.env["ai.callcenter.conversation"].search(
            [("channel_id", "=", channel.id)], limit=1
        )
        ai_msgs = conversation.message_ids.filtered(lambda m: m.author_type == "ai")
        self.assertEqual(len(ai_msgs), 15, "AI must keep replying after failed escalation")
        self.assertEqual(conversation.state, "active")
        self.assertTrue(channel.ai_cc_active)
        self.assertFalse(channel._kashyap_has_human_operator())

    def test_queue_failure_hands_off_immediately(self):
        """A queue processing error must notify the customer and forward, not block chat."""
        channel = self._create_discuss_channel()
        self._post_customer_message(channel, "Hello, I need help")

        job = self.env["ai.callcenter.queue"].sudo().search(
            [("channel_id", "=", channel.id)], limit=1, order="id desc"
        )
        self.assertTrue(job)

        engine = self.env["ai.callcenter.engine"].sudo()

        def _boom(*_args, **_kwargs):
            raise RuntimeError("Simulated LLM crash")

        with patch.object(type(engine), "process_incoming_message", _boom):
            self.env["ai.callcenter.queue"].sudo()._cron_process_queue(batch_size=5, max_retries=1)

        self.assertEqual(job.state, "failed")
        channel.invalidate_recordset()
        conversation = self.env["ai.callcenter.conversation"].search(
            [("channel_id", "=", channel.id)], limit=1
        )
        discuss_msgs = self.env["mail.message"].sudo().search([
            ("model", "=", "discuss.channel"),
            ("res_id", "=", channel.id),
            ("message_type", "=", "comment"),
        ])
        handoff_text = (
            self.env["ir.config_parameter"].sudo().get_param(
                "kashyap_ai_callcenter.failure_handoff_message"
            )
            or "redirecting you to one of our representatives"
        )
        self.assertTrue(
            any(handoff_text.lower()[:20] in (m.body or "").lower() for m in discuss_msgs),
            "Customer should see a handoff message in live chat",
        )
        self.assertEqual(conversation.state, "escalated")
        self.assertFalse(channel.ai_cc_active)
        failure_logs = self.env["ai.callcenter.failure.log"].sudo().search([
            ("queue_id", "=", job.id),
        ])
        self.assertTrue(failure_logs)

    def test_ai_reply_sets_typewriter_flag_only_on_engine_messages(self):
        icp = self.env["ir.config_parameter"].sudo()
        icp.set_param("kashyap_ai_callcenter.knowledge_enabled", "False")
        channel = self._create_discuss_channel()
        author = channel.livechat_operator_id
        channel.sudo().message_post(
            body="Hello! Welcome — how can we help you today?",
            message_type="comment",
            subtype_xmlid="mail.mt_comment",
            author_id=author.id if author else False,
        )
        engine = self.env["ai.callcenter.engine"].sudo()
        with patch.object(
            type(engine),
            "_call_llm",
            return_value=(_llm_payload(reply="Paris is the capital."), None),
        ):
            engine.process_incoming_message(
                self.customer, channel, "livechat", "What is the capital of France?",
            )
        bot_messages = self.env["mail.message"].sudo().search([
            ("model", "=", "discuss.channel"),
            ("res_id", "=", channel.id),
            ("message_type", "=", "comment"),
            ("author_id", "=", author.id),
        ], order="id")
        self.assertGreaterEqual(len(bot_messages), 2)
        welcome = bot_messages[0]
        ai_reply = bot_messages[-1]
        self.assertFalse(welcome.ai_cc_typewriter)
        self.assertTrue(ai_reply.ai_cc_typewriter)
        self.assertIn("Paris", ai_reply.body)


@tagged("post_install", "-at_install")
class TestReplyChunkingAndTypingDelay(TransactionCase):
    """M14: this file's own namesake feature - splitting one long AI reply into
    multiple chat bubbles - had zero direct test coverage before this; the class
    above tests a different scenario (multiple separate customer messages)."""

    def setUp(self):
        super().setUp()
        self.engine = self.env["ai.callcenter.engine"].sudo()

    def test_multi_paragraph_reply_splits_one_bubble_per_paragraph(self):
        text = "First paragraph about shipping.\n\nSecond paragraph about returns.\n\nThird about warranty."
        chunks = self.engine._split_reply_chunks(text)
        self.assertEqual(chunks, [
            "First paragraph about shipping.",
            "Second paragraph about returns.",
            "Third about warranty.",
        ])

    def test_single_long_paragraph_splits_by_sentence_into_target_len_buckets(self):
        sentence = "This is one sentence about our return policy that repeats. "
        text = (sentence * 10).strip()
        chunks = self.engine._split_reply_chunks(text, max_chunks=5, target_len=220)
        self.assertGreater(len(chunks), 1)
        self.assertLessEqual(len(chunks), 5)
        # No chunk silently drops content - every chunk should be non-trivially long.
        self.assertTrue(all(chunk.strip() for chunk in chunks))

    def test_short_single_sentence_stays_one_chunk(self):
        chunks = self.engine._split_reply_chunks("Just one short reply.")
        self.assertEqual(chunks, ["Just one short reply."])

    def test_empty_text_returns_no_chunks(self):
        self.assertEqual(self.engine._split_reply_chunks(""), [])
        self.assertEqual(self.engine._split_reply_chunks(None), [])

    def test_many_sentences_merge_down_to_max_chunks(self):
        sentences = " ".join(f"Sentence number {i} is here." for i in range(30))
        chunks = self.engine._split_reply_chunks(sentences, max_chunks=3, target_len=40)
        self.assertLessEqual(len(chunks), 3)

    def test_typing_delay_respects_thinking_floor(self):
        config = {"reply_thinking_delay_ms": 800, "reply_typing_per_char_ms": 18}
        delay = self.engine._compute_typing_delay(config, "hi")
        self.assertAlmostEqual(delay, 0.8)

    def test_typing_delay_grows_with_text_length_up_to_cap(self):
        config = {"reply_thinking_delay_ms": 200, "reply_typing_per_char_ms": 18}
        short_delay = self.engine._compute_typing_delay(config, "a" * 10)
        long_delay = self.engine._compute_typing_delay(config, "a" * 500)
        self.assertGreater(long_delay, short_delay)
        # Capped at 3500ms of "typed" time regardless of how long the text is.
        self.assertAlmostEqual(long_delay, 3.5)

    def test_typing_delay_floors_are_enforced_for_too_low_config(self):
        # Positive but below-floor values (0 would hit the "or 800"/"or 18" fallback
        # instead, since 0 is falsy in Python - not what this test is checking).
        config = {"reply_thinking_delay_ms": 50, "reply_typing_per_char_ms": 1}
        delay = self.engine._compute_typing_delay(config, "")
        self.assertAlmostEqual(delay, 0.2)  # 200ms thinking-time floor, not 50ms

    def test_typing_delay_falsy_config_values_fall_back_to_defaults(self):
        # 0 is falsy, so `config.get(...) or 800` treats an explicit 0 the same as
        # "unset" and applies the default (800ms thinking / 18ms per char) - documenting
        # this real, easy-to-misread behavior rather than assuming 0 means "instant".
        config = {"reply_thinking_delay_ms": 0, "reply_typing_per_char_ms": 0}
        delay = self.engine._compute_typing_delay(config, "")
        self.assertAlmostEqual(delay, 0.8)
