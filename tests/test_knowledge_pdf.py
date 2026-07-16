# -*- coding: utf-8 -*-
import base64

from odoo import Command
from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged
from unittest.mock import patch


@tagged("post_install", "-at_install")
class TestKnowledgePdf(TransactionCase):
    """Markdown knowledge documents and content-type validation."""

    def _md_file(self, content):
        return base64.b64encode((content or "").encode("utf-8"))

    def _create_md_doc(self, name, content_type, md_content, filename="document.md"):
        return self.env["ai.callcenter.knowledge.document"].create({
            "name": name,
            "content_type": content_type,
            "filename": filename,
            "file_data": self._md_file(md_content),
        })

    def test_to_readable_text_fixes_hyphenation_and_spacing(self):
        doc = self.env["ai.callcenter.knowledge.document"].new({})
        raw = "We offer free ship-\nment on orders over $50.\n\nStandard   delivery takes 3-5 days."
        readable = doc._to_readable_text(raw)
        self.assertIn("free shipment", readable)
        self.assertNotIn("ship-\n", readable)
        self.assertIn("Standard delivery", readable)

    def test_rejects_non_markdown_upload(self):
        with self.assertRaises(UserError):
            self.env["ai.callcenter.knowledge.document"].create({
                "name": "Handbook",
                "filename": "handbook.pdf",
                "file_data": base64.b64encode(b"%PDF-fake%"),
            })

    def test_process_stores_converted_text(self):
        doc = self._create_md_doc(
            "Policy",
            "text",
            (
                "# Policy\n\n"
                "## Shipping\n\n"
                "We offer free shipping on orders over $50."
            ),
        )
        self.assertEqual(doc.state, "ready")
        self.assertIn("free shipping", (doc.converted_text or "").lower())
        self.assertTrue(doc.chunk_ids)
        self.assertTrue(doc.converted_markdown)
        self.assertIn("# Policy", doc.converted_markdown)
        self.assertTrue(doc.markdown_file)
        self.assertTrue(doc.markdown_filename.endswith(".md"))

    def test_text_markdown_requires_sections(self):
        with self.assertRaises(UserError):
            self._create_md_doc("Too Short", "text", "# Title\n\nShort.")

    def test_options_document_markdown_format(self):
        doc = self._create_md_doc(
            "FAQ Menu",
            "options",
            (
                "# Main Menu\n\n"
                "## Options\n\n"
                "### 1. Pricing\n\n"
                "Our prices start at $10."
            ),
        )
        self.assertIn("## Options", doc.converted_markdown)
        self.assertIn("### 1. Pricing", doc.converted_markdown)
        self.assertIn("$10", doc.converted_markdown)

    def test_qa_content_type_parses_markdown_questions(self):
        doc = self._create_md_doc(
            "Delivery FAQ",
            "qa",
            (
                "# Delivery FAQ\n\n"
                "## Questions & Answers\n\n"
                "### Q1. What are your delivery times?\n\n"
                "Standard delivery takes 3-5 business days.\n\n"
                "### Q2. Do you offer free shipping?\n\n"
                "Free shipping applies on orders over $50."
            ),
        )
        self.assertEqual(doc.state, "ready")
        self.assertEqual(len(doc.chunk_ids), 2)
        self.assertIn("## Questions & Answers", doc.converted_markdown)
        first = doc.chunk_ids.sorted("sequence")[0]
        self.assertEqual(first.chunk_type, "qa")
        self.assertIn("delivery times", first.question_text)
        self.assertIn("3-5 business days", first.answer_text)

    def test_qa_direct_reply_uses_answer_only(self):
        self._create_md_doc(
            "Delivery FAQ",
            "qa",
            (
                "# Delivery FAQ\n\n"
                "## Questions & Answers\n\n"
                "### Q1. What are your delivery times?\n\n"
                "Standard delivery takes 3-5 business days."
            ),
        )
        icp = self.env["ir.config_parameter"].sudo()
        icp.set_param("pways_ai_callcenter.enabled", "True")
        icp.set_param("pways_ai_callcenter.knowledge_enabled", "True")
        icp.set_param("pways_ai_callcenter.knowledge_direct_enabled", "True")
        icp.set_param("pways_ai_callcenter.knowledge_direct_min_score", "1")
        icp.set_param("pways_ai_callcenter.instant_ack_enabled", "False")
        icp.set_param("pways_ai_callcenter.livechat_typing_enabled", "False")

        bot = self.env["res.partner"].create({"name": "AI Bot"})
        customer = self.env["res.partner"].create({"name": "Visitor QA"})
        livechat_channel = self.env["im_livechat.channel"].create({
            "name": "QA Test",
            "user_ids": [(6, 0, [self.env.ref("base.user_admin").id])],
        })
        channel = self.env["discuss.channel"].create({
            "name": "QA session",
            "channel_type": "livechat",
            "livechat_channel_id": livechat_channel.id,
            "livechat_operator_id": bot.id,
            "ai_cc_active": True,
            "channel_member_ids": [
                Command.create({"partner_id": bot.id, "livechat_member_type": "bot"}),
                Command.create({"partner_id": customer.id, "livechat_member_type": "visitor"}),
            ],
        })
        with patch.object(
            type(self.env["ai.callcenter.engine"]),
            "_call_llm",
            side_effect=AssertionError("LLM should not be called for Q&A direct match"),
        ):
            reply = self.env["ai.callcenter.engine"].sudo().process_incoming_message(
                customer, channel, "livechat", "What are your delivery times?",
            )
        self.assertIn("3-5 business days", reply)
        self.assertNotIn("Question:", reply)

    def test_options_content_type_parses_and_matches(self):
        doc = self._create_md_doc(
            "Main Menu",
            "options",
            (
                "# Main Menu\n\n"
                "## Options\n\n"
                "### 1. Pricing\n\n"
                "Our prices start at $10 per unit.\n\n"
                "### 2. Delivery\n\n"
                "Standard delivery takes 3-5 business days.\n\n"
                "### 3. Support\n\n"
                "Email support@company.com."
            ),
        )
        self.assertEqual(doc.state, "ready")
        self.assertEqual(len(doc.chunk_ids), 3)
        chunk_model = self.env["ai.callcenter.knowledge.chunk"].sudo()
        match = chunk_model.find_option_match("2", company_id=self.env.company.id)
        self.assertTrue(match)
        self.assertIn("3-5 business days", match.content)

    def test_options_reply_via_engine(self):
        self._create_md_doc(
            "FAQ Menu",
            "options",
            (
                "# FAQ Menu\n\n"
                "## Options\n\n"
                "### 1. Pricing\n\n"
                "Our prices start at $10 per unit."
            ),
        )
        icp = self.env["ir.config_parameter"].sudo()
        icp.set_param("pways_ai_callcenter.enabled", "True")
        icp.set_param("pways_ai_callcenter.knowledge_enabled", "True")
        icp.set_param("pways_ai_callcenter.knowledge_direct_enabled", "True")
        icp.set_param("pways_ai_callcenter.instant_ack_enabled", "False")
        icp.set_param("pways_ai_callcenter.livechat_typing_enabled", "False")

        bot = self.env["res.partner"].create({"name": "AI Bot"})
        customer = self.env["res.partner"].create({"name": "Visitor"})
        livechat_channel = self.env["im_livechat.channel"].create({
            "name": "Options Test",
            "user_ids": [(6, 0, [self.env.ref("base.user_admin").id])],
        })
        channel = self.env["discuss.channel"].create({
            "name": "Options session",
            "channel_type": "livechat",
            "livechat_channel_id": livechat_channel.id,
            "livechat_operator_id": bot.id,
            "ai_cc_active": True,
            "channel_member_ids": [
                Command.create({"partner_id": bot.id, "livechat_member_type": "bot"}),
                Command.create({"partner_id": customer.id, "livechat_member_type": "visitor"}),
            ],
        })
        with patch.object(
            type(self.env["ai.callcenter.engine"]),
            "_call_llm",
            side_effect=AssertionError("LLM should not be called for option match"),
        ):
            reply = self.env["ai.callcenter.engine"].sudo().process_incoming_message(
                customer, channel, "livechat", "1",
            )
        self.assertIn("$10", reply)

    def test_mcq_content_type_parses_questions(self):
        doc = self._create_md_doc(
            "Science Quiz",
            "mcq",
            (
                "# Science Quiz\n\n"
                "## Multiple Choice Questions\n\n"
                "### Q1. What is the capital of France?\n\n"
                "A) London\n"
                "B) Paris\n"
                "C) Berlin\n"
                "D) Madrid\n\n"
                "Answer: B\n\n"
                "### Q2. Which planet is known as the Red Planet?\n\n"
                "A) Venus\n"
                "B) Mars\n"
                "C) Jupiter\n"
                "D) Saturn\n\n"
                "Answer: B"
            ),
        )
        self.assertEqual(doc.state, "ready")
        self.assertEqual(len(doc.chunk_ids), 2)
        first = doc.chunk_ids.sorted("sequence")[0]
        self.assertEqual(first.chunk_type, "qa")
        self.assertIn("capital of France", first.question_text)
        self.assertIn("Paris", first.answer_text)
        self.assertEqual(first.option_key, "1")

    def test_mcq_find_qa_match_by_question_text(self):
        self._create_md_doc(
            "Science Quiz",
            "mcq",
            (
                "# Science Quiz\n\n"
                "## Multiple Choice Questions\n\n"
                "### Q1. What is the capital of France?\n\n"
                "A) London\nB) Paris\nC) Berlin\nD) Madrid\n\n"
                "Answer: B"
            ),
        )
        chunk_model = self.env["ai.callcenter.knowledge.chunk"].sudo()
        match = chunk_model.find_qa_match(
            "What is the capital of France?",
            company_id=self.env.company.id,
        )
        self.assertTrue(match)
        self.assertIn("Paris", match.answer_text)

    def test_mcq_find_qa_match_by_question_number(self):
        doc = self._create_md_doc(
            "Science Quiz Number",
            "mcq",
            (
                "# Science Quiz\n\n"
                "## Multiple Choice Questions\n\n"
                "### Q1. What is the capital of France?\n\n"
                "A) London\nB) Paris\nC) Berlin\nD) Madrid\n\n"
                "Answer: B\n\n"
                "### Q2. Which planet is known as the Red Planet?\n\n"
                "A) Venus\nB) Mars\nC) Jupiter\nD) Saturn\n\n"
                "Answer: B"
            ),
        )
        chunk_model = self.env["ai.callcenter.knowledge.chunk"].sudo()
        match = chunk_model.find_qa_match(
            "What is the answer to question 2?",
            company_id=self.env.company.id,
        )
        self.assertTrue(match)
        self.assertEqual(match.document_id, doc)
        self.assertIn("Mars", match.resolve_answer_text())

    def test_mcq_direct_reply_via_engine(self):
        self._create_md_doc(
            "Science Quiz",
            "mcq",
            (
                "# Science Quiz\n\n"
                "## Multiple Choice Questions\n\n"
                "### Q1. What is the capital of France?\n\n"
                "A) London\nB) Paris\nC) Berlin\nD) Madrid\n\n"
                "Answer: B"
            ),
        )
        icp = self.env["ir.config_parameter"].sudo()
        icp.set_param("pways_ai_callcenter.enabled", "True")
        icp.set_param("pways_ai_callcenter.knowledge_enabled", "True")
        icp.set_param("pways_ai_callcenter.knowledge_direct_enabled", "True")
        icp.set_param("pways_ai_callcenter.knowledge_direct_min_score", "1")
        icp.set_param("pways_ai_callcenter.instant_ack_enabled", "False")
        icp.set_param("pways_ai_callcenter.livechat_typing_enabled", "False")

        bot = self.env["res.partner"].create({"name": "AI Bot"})
        customer = self.env["res.partner"].create({"name": "Visitor MCQ"})
        livechat_channel = self.env["im_livechat.channel"].create({
            "name": "MCQ Test",
            "user_ids": [(6, 0, [self.env.ref("base.user_admin").id])],
        })
        channel = self.env["discuss.channel"].create({
            "name": "MCQ session",
            "channel_type": "livechat",
            "livechat_channel_id": livechat_channel.id,
            "livechat_operator_id": bot.id,
            "ai_cc_active": True,
            "channel_member_ids": [
                Command.create({"partner_id": bot.id, "livechat_member_type": "bot"}),
                Command.create({"partner_id": customer.id, "livechat_member_type": "visitor"}),
            ],
        })
        with patch.object(
            type(self.env["ai.callcenter.engine"]),
            "_call_llm",
            side_effect=AssertionError("LLM should not be called for MCQ direct match"),
        ):
            reply = self.env["ai.callcenter.engine"].sudo().process_incoming_message(
                customer, channel, "livechat", "What is the capital of France?",
            )
        self.assertIn("Paris", reply)
        self.assertNotRegex(reply.strip().lower(), r"^(?:option\s+)?[a-d][\).]?$")

    def test_mcq_separate_answer_key_page(self):
        doc = self.env["ai.callcenter.knowledge.document"].new({
            "name": "History Quiz",
            "content_type": "mcq",
        })
        pages = [
            (
                "1. What is the capital of France?\n"
                "A) London\nB) Paris\nC) Berlin\nD) Madrid\n\n"
                "2. Which planet is known as the Red Planet?\n"
                "A) Venus\nB) Mars\nC) Jupiter\nD) Saturn"
            ),
            "Answer Key\n1. B\n2. B",
        ]
        pairs = doc._parse_mcq_text("\n\n".join(pages), pages=pages)
        self.assertEqual(len(pairs), 2)
        self.assertIn("Paris", pairs[0]["answer"])
        self.assertIn("Mars", pairs[1]["answer"])

    def test_mcq_answer_key_at_bottom_of_same_page(self):
        doc = self.env["ai.callcenter.knowledge.document"].new({
            "name": "History Quiz",
            "content_type": "mcq",
        })
        page = (
            "1. The caste-system during early Vedic age prohibited\n"
            "A) Interdining\nB) Intermarriage\nC) Change of profession\nD) All of these\n\n"
            "Answer Key: 1. D"
        )
        pairs = doc._parse_mcq_text(page, pages=[page])
        self.assertEqual(len(pairs), 1)
        self.assertIn("All of these", pairs[0]["answer"])

    def test_mcq_create_with_separate_answer_key_section(self):
        doc = self._create_md_doc(
            "History Quiz",
            "mcq",
            (
                "# History Quiz\n\n"
                "## Multiple Choice Questions\n\n"
                "### Q1. What is the capital of France?\n\n"
                "A) London\nB) Paris\nC) Berlin\nD) Madrid\n\n"
                "### Q2. Which planet is known as the Red Planet?\n\n"
                "A) Venus\nB) Mars\nC) Jupiter\nD) Saturn\n\n"
                "## Answer Key\n\n"
                "1. B\n"
                "2. B"
            ),
        )
        self.assertEqual(doc.state, "ready")
        self.assertEqual(len(doc.chunk_ids), 2)
        answers = " ".join(doc.chunk_ids.mapped("answer_text"))
        self.assertIn("Paris", answers)
        self.assertIn("Mars", answers)

    def test_markdown_format_help_shows_example(self):
        doc = self.env["ai.callcenter.knowledge.document"].new({
            "name": "Help",
            "content_type": "mcq",
        })
        help_html = doc._render_markdown_format_help()
        self.assertIn("### Q1.", help_html)
        self.assertIn("Answer: B", help_html)

    def test_mcq_matches_partial_question_text(self):
        self._create_md_doc(
            "History Quiz",
            "mcq",
            (
                "# History Quiz\n\n"
                "## Multiple Choice Questions\n\n"
                "### Q1. The caste-system during early Vedic age prohibited\n\n"
                "A) Interdining\nB) Intermarriage\nC) Change of profession\nD) All of these\n\n"
                "Answer: D\n\n"
                "### Q2. Which planet is known as the Red Planet?\n\n"
                "A) Venus\nB) Mars\nC) Jupiter\nD) Saturn\n\n"
                "Answer: B"
            ),
        )
        chunk_model = self.env["ai.callcenter.knowledge.chunk"].sudo()
        match = chunk_model.find_qa_match(
            "The caste-system during early Vedic age prohibited",
            company_id=self.env.company.id,
        )
        self.assertTrue(match)
        self.assertIn("All of these", match.answer_text)

    def test_mcq_bare_number_selects_question(self):
        doc = self._create_md_doc(
            "Science Quiz",
            "mcq",
            (
                "# Science Quiz\n\n"
                "## Multiple Choice Questions\n\n"
                "### Q1. What is the capital of France?\n\n"
                "A) London\nB) Paris\nC) Berlin\nD) Madrid\n\n"
                "Answer: B\n\n"
                "### Q2. Which planet is known as the Red Planet?\n\n"
                "A) Venus\nB) Mars\nC) Jupiter\nD) Saturn\n\n"
                "Answer: B"
            ),
        )
        chunk_model = self.env["ai.callcenter.knowledge.chunk"].sudo()
        match = chunk_model.search([
            ("document_id", "=", doc.id),
            ("option_key", "=", "2"),
        ], limit=1)
        self.assertTrue(match)
        self.assertIn("Mars", match.resolve_answer_text())

    def test_mcq_rejects_ambiguous_keyword_match(self):
        self._create_md_doc(
            "Science Quiz",
            "mcq",
            (
                "# Science Quiz\n\n"
                "## Multiple Choice Questions\n\n"
                "### Q1. What is the capital of France?\n\n"
                "A) London\nB) Paris\nC) Berlin\nD) Madrid\n\n"
                "Answer: B\n\n"
                "### Q2. What is the capital of Germany?\n\n"
                "A) Munich\nB) Hamburg\nC) Berlin\nD) Frankfurt\n\n"
                "Answer: C"
            ),
        )
        chunk_model = self.env["ai.callcenter.knowledge.chunk"].sudo()
        match = chunk_model.find_qa_match(
            "capital",
            company_id=self.env.company.id,
        )
        self.assertFalse(match)

    def test_mcq_resolve_letter_only_answer_to_full_text(self):
        doc = self._create_md_doc(
            "History Quiz",
            "mcq",
            (
                "# History Quiz\n\n"
                "## Multiple Choice Questions\n\n"
                "### Q1. The caste-system during early Vedic age prohibited\n\n"
                "A) Interdining\nB) Intermarriage\nC) Change of profession\nD) All of these\n\n"
                "Answer: D"
            ),
        )
        chunk = doc.chunk_ids[0]
        chunk.write({"answer_text": "D"})
        resolved = chunk.resolve_answer_text()
        self.assertIn("All of these", resolved)
        self.assertNotRegex(resolved.lower(), r"^d\.?$")

    def test_mcq_direct_reply_shows_option_text_not_letter_only(self):
        doc = self._create_md_doc(
            "Science Quiz",
            "mcq",
            (
                "# Science Quiz\n\n"
                "## Multiple Choice Questions\n\n"
                "### Q1. What is the capital of France?\n\n"
                "A) London\nB) Paris\nC) Berlin\nD) Madrid\n\n"
                "Answer: B"
            ),
        )
        doc.chunk_ids[0].write({"answer_text": "B"})
        icp = self.env["ir.config_parameter"].sudo()
        icp.set_param("pways_ai_callcenter.enabled", "True")
        icp.set_param("pways_ai_callcenter.knowledge_enabled", "True")
        icp.set_param("pways_ai_callcenter.knowledge_direct_enabled", "True")
        icp.set_param("pways_ai_callcenter.knowledge_direct_min_score", "1")
        icp.set_param("pways_ai_callcenter.instant_ack_enabled", "False")
        icp.set_param("pways_ai_callcenter.livechat_typing_enabled", "False")

        bot = self.env["res.partner"].create({"name": "AI Bot"})
        customer = self.env["res.partner"].create({"name": "Visitor MCQ Letter"})
        livechat_channel = self.env["im_livechat.channel"].create({
            "name": "MCQ Letter Test",
            "user_ids": [(6, 0, [self.env.ref("base.user_admin").id])],
        })
        channel = self.env["discuss.channel"].create({
            "name": "MCQ letter session",
            "channel_type": "livechat",
            "livechat_channel_id": livechat_channel.id,
            "livechat_operator_id": bot.id,
            "ai_cc_active": True,
            "channel_member_ids": [
                Command.create({"partner_id": bot.id, "livechat_member_type": "bot"}),
                Command.create({"partner_id": customer.id, "livechat_member_type": "visitor"}),
            ],
        })
        with patch.object(
            type(self.env["ai.callcenter.engine"]),
            "_call_llm",
            side_effect=AssertionError("LLM should not be called for MCQ direct match"),
        ):
            reply = self.env["ai.callcenter.engine"].sudo().process_incoming_message(
                customer, channel, "livechat", "What is the capital of France?",
            )
        self.assertIn("Paris", reply)
        self.assertNotRegex(reply.strip().lower(), r"^(?:option\s+)?b\.?$")
