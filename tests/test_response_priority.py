# -*- coding: utf-8 -*-
import base64
from unittest.mock import patch

from odoo import Command
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestResponsePriority(TransactionCase):
    """Quick answers and knowledge should be tried before the LLM."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        icp = cls.env["ir.config_parameter"].sudo()
        icp.set_param("kashyap_ai_callcenter.enabled", "True")
        icp.set_param("kashyap_ai_callcenter.instant_ack_enabled", "False")
        icp.set_param("kashyap_ai_callcenter.livechat_typing_enabled", "False")
        icp.set_param("kashyap_ai_callcenter.knowledge_enabled", "True")
        icp.set_param("kashyap_ai_callcenter.knowledge_direct_enabled", "True")
        icp.set_param("kashyap_ai_callcenter.knowledge_direct_min_score", "2")
        icp.set_param("kashyap_ai_callcenter.quick_answer_enabled", "True")

        cls.bot_partner = cls.env["res.partner"].create({"name": "AI Bot"})
        cls.customer = cls.env["res.partner"].create({"name": "Visitor"})
        cls.livechat_channel = cls.env["im_livechat.channel"].create({
            "name": "Priority Test Chat",
            "user_ids": [(6, 0, [cls.env.ref("base.user_admin").id])],
        })

    def _create_channel(self):
        return self.env["discuss.channel"].create({
            "name": "Priority session",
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

    def _process(self, channel, body):
        return self.env["ai.callcenter.engine"].sudo().process_incoming_message(
            self.customer,
            channel,
            "livechat",
            body,
        )

    def test_quick_answer_before_llm(self):
        self.env["ai.callcenter.quick.answer"].create({
            "name": "Priority test",
            "sequence": 1,
            "trigger_type": "contains",
            "trigger_value": "xyzzy priority test",
            "reply": "Instant quick answer without LLM.",
        })
        channel = self._create_channel()
        with patch.object(
            type(self.env["ai.callcenter.engine"]),
            "_call_llm",
            side_effect=AssertionError("LLM should not be called for quick answer"),
        ):
            reply = self._process(channel, "Please xyzzy priority test for me")
        self.assertEqual(reply, "Instant quick answer without LLM.")
        ai_msg = self.env["ai.callcenter.message"].search([
            ("action_taken", "like", "quick_answer:%"),
        ], limit=1)
        self.assertTrue(ai_msg)

    def test_knowledge_direct_before_llm(self):
        # Isolate from any other knowledge documents already in the DB (e.g. real content an
        # admin has uploaded) so this test's own fixture is the only candidate match.
        Document = self.env["ai.callcenter.knowledge.document"]
        other_docs = Document.search([("active", "=", True)])
        other_docs.write({"active": False})
        self.addCleanup(other_docs.write, {"active": True})

        Document.create({
            "name": "Shipping Policy",
            "filename": "shipping.md",
            "file_data": base64.b64encode(
                (
                    "# Shipping Policy\n\n"
                    "## Free Shipping\n\n"
                    "Free shipping on orders over $50. Standard delivery takes 3-5 business days."
                ).encode()
            ),
        })
        channel = self._create_channel()
        with patch.object(
            type(self.env["ai.callcenter.engine"]),
            "_call_llm",
            side_effect=AssertionError("LLM should not be called for knowledge direct match"),
        ):
            reply = self._process(channel, "Do you offer free shipping on orders?")
        self.assertIn("Free shipping", reply)
        ai_msg = self.env["ai.callcenter.message"].search([
            ("action_taken", "like", "knowledge_direct:%"),
        ], limit=1)
        self.assertTrue(ai_msg)

    def test_count_token_occurrences_is_word_boundary_not_substring(self):
        Chunk = self.env["ai.callcenter.knowledge.chunk"]
        self.assertEqual(Chunk._count_token_occurrences("calculated at checkout twice at checkout", "check"), 0)
        self.assertEqual(Chunk._count_token_occurrences("please check my order", "check"), 1)

    def test_substring_match_does_not_trigger_unrelated_knowledge_direct(self):
        # Real bug found live: "check my orders" matched an unrelated Pricing & Discounts
        # chunk purely because "check" is a literal substring of "checkout", plus the
        # generic word "orders" also appearing there - naive substring counting inflated
        # the score past the direct-answer threshold for completely unrelated content.
        Document = self.env["ai.callcenter.knowledge.document"]
        other_docs = Document.search([("active", "=", True)])
        other_docs.write({"active": False})
        self.addCleanup(other_docs.write, {"active": True})

        Document.create({
            "name": "Pricing",
            "filename": "pricing.md",
            "file_data": base64.b64encode(
                (
                    "# Pricing\n\n"
                    "## Discounts\n\n"
                    "Canadian orders have tax calculated at checkout based on province. "
                    "We offer a 10% discount on orders over $150, applied at checkout."
                ).encode()
            ),
        })
        # This class lowers knowledge_direct_min_score to 2 for other tests' convenience;
        # this test needs the real module default (3) to faithfully reproduce the fix,
        # since two legitimate (non-false-positive) "orders" hits alone would still clear
        # a threshold of 2 - the bug was specifically the "check" false hit pushing an
        # already-borderline score over a *realistic* threshold, not the threshold itself.
        self.env["ir.config_parameter"].sudo().set_param(
            "kashyap_ai_callcenter.knowledge_direct_min_score", "3"
        )
        channel = self._create_channel()
        with patch.object(
            type(self.env["ai.callcenter.engine"]), "_call_llm",
            return_value=(
                {"reply": "Let me check on that for you.", "full_answer": "Let me check on that for you.",
                 "intent": "order_status", "sentiment": "neutral", "confidence": 0.8, "action": "none",
                 "escalation_ready": True, "quote_lines": [], "ticket_priority": "1",
                 "ticket_category": "General", "ticket_summary": ""},
                None,
            ),
        ):
            self._process(channel, "check my orders")
        conversation = self.env["ai.callcenter.conversation"].search(
            [("channel_id", "=", channel.id)], limit=1
        )
        ai_msg = self.env["ai.callcenter.message"].search([
            ("conversation_id", "=", conversation.id),
            ("action_taken", "like", "knowledge_direct:%"),
        ], limit=1)
        self.assertFalse(ai_msg, "should not have bypassed the LLM for an unrelated pricing chunk")

    def test_reply_respects_max_chars_and_no_paragraphs(self):
        engine = self.env["ai.callcenter.engine"].sudo()
        icp = self.env["ir.config_parameter"].sudo()
        icp.set_param("kashyap_ai_callcenter.reply_max_chars", "100")
        config = engine._get_config()
        paragraph = "Line one.\n\nLine two with more detail.\n- bullet item"
        formatted = engine._format_chat_reply(paragraph, config)
        self.assertNotIn("\n", formatted)
        self.assertLessEqual(len(formatted), 100)
        self.assertIn("Line one", formatted)
        self.assertTrue(formatted.endswith((".", "!", "?")))

    def test_system_prompt_uses_company_language(self):
        engine = self.env["ai.callcenter.engine"].sudo()
        self.env["res.lang"].with_context(active_test=False).search([
            ("code", "=", "fr_FR"),
        ]).write({"active": True})
        self.env.company.partner_id.sudo().lang = "fr_FR"
        config = engine._get_config(company=self.env.company)
        prompt = engine._build_system_prompt(config, "bonjour", self.customer)
        self.assertIn("fr_FR", prompt)
        self.assertIn("LANGUAGE (mandatory)", prompt)

    def test_distill_moral_from_long_knowledge(self):
        engine = self.env["ai.callcenter.engine"].sudo()
        config = engine._get_config()
        icp = self.env["ir.config_parameter"].sudo()
        icp.set_param("kashyap_ai_callcenter.reply_max_chars", "120")
        config = engine._get_config()
        full = (
            "Free shipping on orders over $50. Standard delivery takes 3-5 business days. "
            "Returns are accepted within 30 days of purchase."
        )
        short = engine._compose_customer_reply(full, "", "Do you offer free shipping?", config)
        self.assertIn("Free shipping", short)
        self.assertLessEqual(len(short), 120)
        self.assertTrue(short.endswith((".", "!", "?")))

    def test_answer_within_limit_keeps_relevant_sentences_in_order(self):
        engine = self.env["ai.callcenter.engine"].sudo()
        icp = self.env["ir.config_parameter"].sudo()
        icp.set_param("kashyap_ai_callcenter.reply_max_chars", "200")
        config = engine._get_config()
        full = (
            "Welcome to our store. Free shipping on orders over $50. "
            "Delivery takes 3-5 business days nationwide."
        )
        answer = engine._answer_within_limit(full, "What is your shipping policy?", config)
        self.assertIn("Free shipping", answer)
        self.assertLessEqual(len(answer), 200)

    def test_compose_prefers_llm_short_reply(self):
        engine = self.env["ai.callcenter.engine"].sudo()
        config = engine._get_config()
        full = "We ship worldwide. Free shipping over $50. Delivery in 3-5 days."
        short = "Yes — free shipping applies on orders over $50."
        reply = engine._compose_customer_reply(full, short, "free shipping?", config)
        self.assertIn("free shipping", reply.lower())

    def test_strips_option_phrasing_from_reply(self):
        engine = self.env["ai.callcenter.engine"].sudo()
        config = engine._get_config()
        optiony = (
            "You can choose option 1 for sales or option 2 for support. "
            "We are open Monday to Friday from 9 AM to 6 PM."
        )
        reply = engine._enforce_direct_answer(optiony, config)
        self.assertNotIn("option 1", reply.lower())
        self.assertIn("open Monday", reply)


@tagged("post_install", "-at_install")
class TestKnowledgeDirectAnswerRelaxedThreshold(TransactionCase):
    """Real regression, 2026-08-10 audit (M1): _handle_knowledge_direct_answer's second
    find_qa_match call (a fallback specifically for clearly question-shaped input that
    missed on the first, stricter pass) had silently become identical to the first call
    - a later per-team-scoping refactor swapped its originally-hardcoded min_score=3 for
    the same min_score variable as the first call, making the "relax the threshold"
    safety net dead code with no error anywhere."""

    def test_second_call_uses_a_relaxed_threshold_distinct_from_the_configured_one(self):
        engine = self.env["ai.callcenter.engine"].sudo()
        partner = self.env["res.partner"].create({"name": "Threshold Test Customer"})
        conversation = self.env["ai.callcenter.conversation"].sudo().create({
            "partner_id": partner.id, "channel_type": "whatsapp",
        })
        config = {
            "knowledge_enabled": True, "knowledge_direct_enabled": True,
            "knowledge_direct_min_score": 5,
        }
        Chunk = self.env["ai.callcenter.knowledge.chunk"].sudo()
        calls = []

        def fake_find_qa_match(body, company_id=None, min_score=None, team_id=None, conversation=None):
            calls.append(min_score)
            return None

        with patch.object(
            type(Chunk), "find_qa_match", side_effect=fake_find_qa_match,
        ), patch.object(
            type(Chunk), "find_best_match", return_value=(None, 0),
        ):
            engine._handle_knowledge_direct_answer(
                conversation, partner, False, "whatsapp",
                "What is your return policy?", config,
            )
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0], 5)
        self.assertEqual(calls[1], 3)
        self.assertLess(calls[1], calls[0])


@tagged("post_install", "-at_install")
class TestKnowledgeDirectAnswerSkipsPersonalDataRequests(TransactionCase):
    """Real bug, 2026-08-10 live behavioral check: "What's the status of my last order?"
    (a real customer with a real confirmed order) matched a topically-plausible knowledge
    chunk verbatim instead of deferring to the LLM + the customer's own partner-scoped
    order data - not a scoring bug (the keyword match was topically correct), but a
    routing gap: even a perfectly-matched chunk can only ever describe a general policy,
    never the customer's actual data."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env["ir.config_parameter"].sudo().set_param(
            "kashyap_ai_callcenter.data_access_enabled", "True"
        )
        cls.partner = cls.env["res.partner"].create({"name": "Personal Data Test Customer"})
        cls.conversation = cls.env["ai.callcenter.conversation"].sudo().create({
            "partner_id": cls.partner.id, "channel_type": "whatsapp",
        })
        cls.engine = cls.env["ai.callcenter.engine"].sudo()
        document = cls.env["ai.callcenter.knowledge.document"].sudo().create({
            "name": "Order Help Doc", "content_type": "text", "state": "ready",
        })
        cls.env["ai.callcenter.knowledge.chunk"].sudo().create({
            "document_id": document.id, "name": "Order Status Help", "chunk_type": "text",
            "content": (
                "Customers can check order status using their order number. To change a "
                "shipping address, the order must not have shipped yet."
            ),
        })
        Document = cls.env["ai.callcenter.knowledge.document"]
        cls.other_docs = Document.search([("active", "=", True), ("id", "!=", document.id)])
        cls.other_docs.write({"active": False})

    @classmethod
    def tearDownClass(cls):
        cls.other_docs.write({"active": True})
        super().tearDownClass()

    def _config(self):
        return {
            "knowledge_enabled": True, "knowledge_direct_enabled": True,
            "knowledge_direct_min_score": 2, "data_access_enabled": True,
        }

    def test_personal_order_question_skips_the_knowledge_shortcut(self):
        result = self.engine._handle_knowledge_direct_answer(
            self.conversation, self.partner, False, "whatsapp",
            "What's the status of my last order?", self._config(),
        )
        self.assertFalse(result)

    def test_general_order_policy_question_still_uses_the_knowledge_shortcut(self):
        result = self.engine._handle_knowledge_direct_answer(
            self.conversation, self.partner, False, "whatsapp",
            "How do I check an order status?", self._config(),
        )
        self.assertTrue(result)

    def test_personal_data_pattern_ignored_without_a_partner(self):
        # No partner identified - nothing to defer to a data-access lookup for, so the
        # knowledge answer is still the best available response rather than silently
        # giving up on an anonymous visitor.
        result = self.engine._handle_knowledge_direct_answer(
            self.conversation, False, False, "whatsapp",
            "What's the status of my last order?", self._config(),
        )
        self.assertTrue(result)
