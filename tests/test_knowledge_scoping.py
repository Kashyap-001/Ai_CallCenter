# -*- coding: utf-8 -*-
import base64
from datetime import timedelta

from odoo import fields
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestKnowledgeScoping(TransactionCase):
    """Per-team knowledge scoping (2.5) and expiry (2.6)."""

    def _md_file(self, content):
        return base64.b64encode((content or "").encode("utf-8"))

    def _create_qa_doc(self, name, question, answer, **extra):
        vals = {
            "name": name,
            "content_type": "qa",
            "filename": "doc.md",
            "file_data": self._md_file(f"## Q&A\n\nQ: {question}\nA: {answer}\n"),
        }
        vals.update(extra)
        return self.env["ai.callcenter.knowledge.document"].create(vals)

    def setUp(self):
        super().setUp()
        self.chunk_model = self.env["ai.callcenter.knowledge.chunk"]
        self.team_a = self.env["ai.callcenter.support.team"].create({"name": "Team A"})
        self.team_b = self.env["ai.callcenter.support.team"].create({"name": "Team B"})
        # Isolate from any other active knowledge content in this DB.
        others = self.env["ai.callcenter.knowledge.document"].search(
            [("id", "!=", False)]
        )
        others.write({"active": False})
        self.addCleanup(others.write, {"active": True})

    def test_team_scoped_document_hidden_from_other_team(self):
        self._create_qa_doc(
            "Team A FAQ", "What are Team A hours?", "9am-5pm", team_id=self.team_a.id
        )
        chunk = self.chunk_model.find_qa_match(
            "What are Team A hours?", team_id=self.team_b.id
        )
        self.assertFalse(chunk)

    def test_team_scoped_document_visible_to_own_team(self):
        self._create_qa_doc(
            "Team A FAQ", "What are Team A hours?", "9am-5pm", team_id=self.team_a.id
        )
        chunk = self.chunk_model.find_qa_match(
            "What are Team A hours?", team_id=self.team_a.id
        )
        self.assertTrue(chunk)

    def test_untagged_document_visible_to_every_team(self):
        self._create_qa_doc("General FAQ", "What is your return policy?", "30 days")
        chunk = self.chunk_model.find_qa_match(
            "What is your return policy?", team_id=self.team_a.id
        )
        self.assertTrue(chunk)

    def test_expired_document_excluded_from_direct_match(self):
        doc = self._create_qa_doc(
            "Old Promo", "Is the summer sale still on?", "Yes, 20% off"
        )
        doc.expiry_date = fields.Date.today() - timedelta(days=1)
        chunk = self.chunk_model.find_qa_match("Is the summer sale still on?")
        self.assertFalse(chunk)

    def test_future_expiry_still_matches(self):
        doc = self._create_qa_doc(
            "Current Promo", "Is the winter sale still on?", "Yes, 10% off"
        )
        doc.expiry_date = fields.Date.today() + timedelta(days=30)
        chunk = self.chunk_model.find_qa_match("Is the winter sale still on?")
        self.assertTrue(chunk)

    def test_expired_document_excluded_from_fulltext_search(self):
        doc = self._create_qa_doc(
            "Old Shipping Info", "How long does delivery take?", "It varies by carrier logistics"
        )
        doc.expiry_date = fields.Date.today() - timedelta(days=1)
        chunks = self.chunk_model.search_relevant("how long does shipping delivery take")
        self.assertNotIn(doc.chunk_ids[:1].id, [c.id for c in chunks])
