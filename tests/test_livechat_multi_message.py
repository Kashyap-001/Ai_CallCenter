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
        icp.set_param("pways_ai_callcenter.enabled", "True")
        icp.set_param("pways_ai_callcenter.instant_ack_enabled", "False")
        icp.set_param("pways_ai_callcenter.livechat_typing_enabled", "False")
        icp.set_param("pways_ai_callcenter.confidence_threshold", "0.55")
        icp.set_param("pways_ai_callcenter.failure_forward_operator", "True")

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

        def _mock_llm(_self, _config, _system_prompt, _history, partner=None):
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

        self.assertTrue(channel._pways_ai_should_handle_livechat())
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
        self.assertFalse(channel._pways_has_human_operator())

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
                "pways_ai_callcenter.failure_handoff_message"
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
        icp.set_param("pways_ai_callcenter.knowledge_enabled", "False")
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
