# -*- coding: utf-8 -*-
import base64

from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestKnowledgeQaImport(TransactionCase):
    """Bulk CSV import wizard (2.7) — thin translator into the existing Q&A markdown pipeline."""

    def _wizard(self, csv_text, **extra):
        vals = {
            "name": "Bulk FAQ",
            "csv_file": base64.b64encode(csv_text.encode("utf-8")),
            "csv_filename": "faq.csv",
        }
        vals.update(extra)
        return self.env["ai.callcenter.knowledge.qa.import.wizard"].create(vals)

    def test_import_creates_ready_qa_document(self):
        csv_text = (
            "question,answer\n"
            "What are your hours?,9am-5pm Mon-Fri\n"
            "Do you ship internationally?,Yes to most countries\n"
        )
        wizard = self._wizard(csv_text)
        action = wizard.action_import()
        document = self.env["ai.callcenter.knowledge.document"].browse(action["res_id"])
        self.assertEqual(document.state, "ready")
        self.assertEqual(document.content_type, "qa")
        self.assertEqual(len(document.chunk_ids), 2)

    def test_import_without_header_row_still_works(self):
        csv_text = "What is your return policy?,30 days\n"
        wizard = self._wizard(csv_text)
        action = wizard.action_import()
        document = self.env["ai.callcenter.knowledge.document"].browse(action["res_id"])
        self.assertEqual(document.state, "ready")
        self.assertEqual(len(document.chunk_ids), 1)

    def test_import_handles_quoted_commas_in_answer(self):
        csv_text = 'question,answer\n"Do you offer discounts?","Yes, 10% off for bulk orders"\n'
        wizard = self._wizard(csv_text)
        action = wizard.action_import()
        document = self.env["ai.callcenter.knowledge.document"].browse(action["res_id"])
        self.assertIn("10% off for bulk orders", document.chunk_ids[0].content)

    def test_empty_csv_raises_user_error(self):
        wizard = self._wizard("question,answer\n")
        with self.assertRaises(UserError):
            wizard.action_import()

    def test_import_sets_team_id_on_document(self):
        team = self.env["ai.callcenter.support.team"].create({"name": "Sales"})
        wizard = self._wizard("Q?,A.\n", team_id=team.id)
        action = wizard.action_import()
        document = self.env["ai.callcenter.knowledge.document"].browse(action["res_id"])
        self.assertEqual(document.team_id, team)
