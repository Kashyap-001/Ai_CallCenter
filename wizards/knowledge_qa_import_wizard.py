# -*- coding: utf-8 -*-
"""Bulk-import a CSV of question/answer pairs as a knowledge document.

Thin translator only: builds the same Q&A markdown format
``knowledge_document.py`` already parses, then hands off to the existing
create/process pipeline. No separate ingestion path, no Excel dependency.
"""
import base64
import csv
import io

from odoo import _, fields, models
from odoo.exceptions import UserError


class AICallcenterKnowledgeQaImportWizard(models.TransientModel):
    _name = "ai.callcenter.knowledge.qa.import.wizard"
    _description = "Bulk Import Knowledge Q&A from CSV"

    name = fields.Char(
        string="Document Title", required=True, default="Bulk Imported FAQ",
    )
    team_id = fields.Many2one("ai.callcenter.support.team", string="Team")
    csv_file = fields.Binary(string="CSV File", required=True)
    csv_filename = fields.Char(string="Filename")

    def _parse_csv(self):
        self.ensure_one()
        try:
            raw = base64.b64decode(self.csv_file).decode("utf-8-sig")
        except (ValueError, UnicodeDecodeError) as exc:
            raise UserError(_("Could not read the CSV file: %s", exc)) from exc

        reader = csv.reader(io.StringIO(raw))
        rows = [row for row in reader if any((cell or "").strip() for cell in row)]
        if rows and rows[0][:2] and {c.strip().lower() for c in rows[0][:2]} <= {"question", "answer"}:
            rows = rows[1:]

        pairs = []
        for row in rows:
            if len(row) < 2:
                continue
            question, answer = row[0].strip(), row[1].strip()
            if question and answer:
                pairs.append((question, answer))

        if not pairs:
            raise UserError(_(
                "No question/answer rows found. Expected two columns: "
                "question, answer (an optional header row is fine)."
            ))
        return pairs

    def action_import(self):
        self.ensure_one()
        pairs = self._parse_csv()

        lines = ["## Questions & Answers", ""]
        for index, (question, answer) in enumerate(pairs, start=1):
            lines.append(f"### Q{index}. {question}")
            lines.append(answer)
            lines.append("")
        markdown = "\n".join(lines)

        document = self.env["ai.callcenter.knowledge.document"].create({
            "name": self.name,
            "content_type": "qa",
            "team_id": self.team_id.id,
            "filename": "bulk_import.md",
            "file_data": base64.b64encode(markdown.encode("utf-8")),
        })

        return {
            "type": "ir.actions.act_window",
            "res_model": "ai.callcenter.knowledge.document",
            "res_id": document.id,
            "view_mode": "form",
            "target": "current",
        }
