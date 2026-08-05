# -*- coding: utf-8 -*-
"""Knowledge documents — import, convert, chunk, and index uploaded content.

Chunk storage and customer-question matching live in ``knowledge_chunk.py``.
"""
import base64
import logging
import re
import unicodedata

from odoo import api, fields, models, _
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

CHUNK_SIZE = 2000
CHUNK_OVERLAP = 250
SUPPORTED_EXTENSIONS = (".md", ".markdown")
# ponytail: one LLM call, no chunk-and-merge for oversized input - skip auto-structuring
# above this size rather than risk truncating/timing out on a huge paste.
AUTO_STRUCTURE_MAX_CHARS = 12000


class AICallcenterKnowledgeDocument(models.Model):
    _name = "ai.callcenter.knowledge.document"
    _description = "AI Call Center Knowledge Document"
    _order = "name"

    name = fields.Char(
        required=True,
        help="Title shown in lists and passed to the AI (e.g. Grade 10 Science Textbook).",
    )
    description = fields.Text(
        help="Optional summary of what this document contains.",
    )
    category = fields.Char(
        help="Optional label to group documents (e.g. Curriculum, Policies, FAQ).",
    )
    tag_ids = fields.Many2many(
        "ai.callcenter.knowledge.tag",
        relation="ai_cc_knowledge_document_tag_rel",
        column1="document_id",
        column2="tag_id",
        string="Tags",
        help="Free-form tags any company can define for its own knowledge organization "
             "(e.g. Shipping, Returns, Pricing). Multiple tags allowed per document.",
    )
    content_type = fields.Selection(
        [
            ("text", "Text / FAQ (search)"),
            ("qa", "Questions & Answers"),
            ("mcq", "Multiple Choice (MCQ)"),
            ("options", "Options menu (pick 1, 2, 3…)"),
        ],
        string="Content Type",
        default="text",
        required=True,
        help="Text: searchable sections. Q&A: question/answer pairs. MCQ: multiple-choice "
             "questions with answers. Options: numbered menu entries for direct replies.",
    )
    source_type = fields.Selection(
        [
            ("file", "Upload Markdown File"),
        ],
        string="Knowledge Source",
        default="file",
        required=True,
        help="Upload a Markdown (.md) file that follows the format for the selected content type.",
    )
    file_data = fields.Binary(
        string="Markdown File",
        attachment=True,
        help="Upload a Markdown (.md) file that matches the selected content type format.",
    )
    filename = fields.Char(string="Filename")
    file_extension = fields.Char(compute="_compute_file_extension", store=True)
    state = fields.Selection(
        [
            ("draft", "Draft"),
            ("processing", "Processing"),
            ("ready", "Ready"),
            ("error", "Error"),
        ],
        default="draft",
        required=True,
        help="Ready documents are searched when the AI answers customers.",
    )
    error_message = fields.Text(readonly=True)
    chunk_ids = fields.One2many(
        "ai.callcenter.knowledge.chunk", "document_id", string="Sections",
    )
    chunk_count = fields.Integer(compute="_compute_chunk_count")
    char_count = fields.Integer(
        string="Characters Extracted", compute="_compute_char_count",
    )
    converted_text = fields.Text(
        string="Readable Text",
        readonly=True,
        copy=False,
        help="Plain text extracted from the uploaded file after cleanup. "
             "Used for search indexing when processing succeeds.",
    )
    converted_markdown = fields.Text(
        string="Markdown Content",
        readonly=True,
        copy=False,
        help="Canonical Markdown version of this document, generated on every process run.",
    )
    markdown_file = fields.Binary(
        string="Markdown File (.md)",
        attachment=True,
        readonly=True,
        copy=False,
        help="Downloadable .md file saved automatically when the document is processed.",
    )
    markdown_filename = fields.Char(string="Markdown Filename", readonly=True, copy=False)
    markdown_format_help = fields.Html(
        string="Required Markdown Format",
        compute="_compute_markdown_format_help",
        sanitize=False,
    )
    active = fields.Boolean(default=True)
    company_id = fields.Many2one(
        "res.company", default=lambda self: self.env.company,
    )
    team_id = fields.Many2one(
        "ai.callcenter.support.team",
        string="Team",
        help="Restrict this document to a specific support team. Leave blank to make it "
             "visible regardless of which team is configured.",
    )
    version = fields.Char(
        help="Optional free-text version label for your own tracking (e.g. v2, 2026-Q3).",
    )
    expiry_date = fields.Date(
        help="After this date the document is automatically excluded from AI knowledge "
             "search, even though it stays visible/editable here. Leave blank to never expire.",
    )
    is_auto_learned = fields.Boolean(
        default=False,
        help="System-managed document holding knowledge auto-learned from verified "
             "conversations/tickets rather than an uploaded file.",
    )
    auto_structure = fields.Boolean(
        string="Auto-structure with AI",
        default=False,
        help="For Text content with no '## Section' headings, ask the configured chat LLM "
             "to insert them before chunking (e.g. a pasted story with no manual formatting). "
             "Skipped if the file already has '## ' headings. Falls back to unstructured "
             "chunking on any AI failure or if the AI appears to have dropped content.",
    )

    @api.depends("content_type")
    def _compute_markdown_format_help(self):
        for doc in self:
            doc.markdown_format_help = doc._render_markdown_format_help()

    @api.constrains("filename", "file_data")
    def _check_markdown_filename(self):
        for doc in self:
            if not doc.file_data:
                continue
            ext = (doc.file_extension or "").lower()
            if ext and ext not in SUPPORTED_EXTENSIONS:
                raise UserError(
                    _(
                        "Only Markdown files (.md) are supported for knowledge documents. "
                        "Selected file: %(name)s",
                        name=doc.filename or ext,
                    )
                )

    def _get_markdown_format_example(self):
        """Return a canonical .md example for the selected content type."""
        self.ensure_one()
        examples = {
            "text": (
                "# Shipping Policy\n\n"
                "## Delivery\n\n"
                "Standard delivery takes 3-5 business days after order confirmation.\n\n"
                "## Returns\n\n"
                "Returns are accepted within 7 days for unused products."
            ),
            "qa": (
                "# Delivery FAQ\n\n"
                "## Questions & Answers\n\n"
                "### Q1. What are your delivery times?\n\n"
                "Standard delivery takes 3-5 business days.\n\n"
                "### Q2. Do you offer free shipping?\n\n"
                "Free shipping applies on orders over $50."
            ),
            "mcq": (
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
                "## Answer Key\n\n"
                "1. B\n"
                "2. B"
            ),
            "options": (
                "# Main Menu\n\n"
                "## Options\n\n"
                "### 1. Pricing\n\n"
                "Our prices start at $10 per unit.\n\n"
                "### 2. Delivery\n\n"
                "Standard delivery takes 3-5 business days."
            ),
        }
        return examples.get(self.content_type, "")

    def _render_markdown_format_help(self):
        self.ensure_one()
        labels = {
            "text": _("Text / FAQ (search)"),
            "qa": _("Questions & Answers"),
            "mcq": _("Multiple Choice (MCQ)"),
            "options": _("Options menu"),
        }
        rules = {
            "text": _(
                "Use <code>## Section</code> headings with paragraphs below each section. "
                "Each section becomes a searchable knowledge chunk."
            ),
            "qa": _(
                "Use <code>## Questions &amp; Answers</code> and one block per question: "
                "<code>### Q1. Your question?</code> followed by the answer paragraph."
            ),
            "mcq": _(
                "Use <code>### Q1. Question</code>, list options <code>A)</code> "
                "<code>B)</code> …, then <code>Answer: B</code> under each question "
                "or a separate <code>## Answer Key</code> section."
            ),
            "options": _(
                "Use <code>## Options</code> and one block per menu item: "
                "<code>### 1. Label</code> followed by the reply text."
            ),
        }
        example = self._get_markdown_format_example()
        label = labels.get(self.content_type, "")
        rule = rules.get(self.content_type, "")
        return (
            f"<p><strong>{label}</strong></p>"
            f"<p>{rule}</p>"
            f"<p><strong>{_('Example .md file:')}</strong></p>"
            f"<pre style='white-space:pre-wrap'>{example}</pre>"
        )

    def _markdown_validation_error(self, reason):
        self.ensure_one()
        hints = {
            "empty": _("The Markdown file is empty or too short."),
            "text": _(
                "No searchable sections found. Add <code>## Section</code> headings "
                "with paragraph text below each heading."
            ),
            "qa": _(
                "No question/answer pairs found. Use "
                "<code>### Q1. Question?</code> followed by the answer, "
                "or <code>Q:</code> / <code>A:</code> lines."
            ),
            "mcq": _(
                "No multiple-choice questions with answers were found. Each question needs "
                "A/B/C/D options and an answer line or an answer-key section."
            ),
            "options": _(
                "No menu options found. Use <code>### 1. Label</code> blocks under "
                "<code>## Options</code>, or lines like "
                "<code>1 | Label | Answer text</code>."
            ),
            "extension": _("Only Markdown (.md) files can be uploaded."),
        }
        return _(
            "%(reason)s\n\n%(example_label)s\n%(example)s",
            reason=hints.get(reason, reason),
            example_label=_("Required Markdown format:"),
            example=self._get_markdown_format_example(),
        )

    def _strip_markdown_for_parsing(self, markdown_text):
        """Convert uploaded Markdown into plain text for existing parsers."""
        structural_headings = {
            "questions & answers",
            "multiple choice questions",
            "options",
            "answer key",
            "answers",
        }
        lines = []
        in_fence = False
        for line in (markdown_text or "").splitlines():
            stripped = line.strip()
            if stripped.startswith("```"):
                in_fence = not in_fence
                continue
            if in_fence:
                # Inside a fenced code block: pass through verbatim, never treat a
                # comment line as a heading/answer-marker just because it starts the
                # same way one would.
                lines.append(stripped)
                continue
            if not stripped:
                if lines and lines[-1]:
                    lines.append("")
                continue
            if stripped == "---":
                continue
            if stripped.startswith("### "):
                lines.append(stripped[4:].strip())
                continue
            if stripped.startswith("## "):
                heading = stripped[3:].strip()
                if heading.lower() in structural_headings or re.match(r"Page\s+\d+", heading, re.I):
                    continue
                lines.append(heading)
                lines.append("")
                continue
            if stripped.startswith("# "):
                continue
            if stripped.lower() in structural_headings:
                continue
            bold_answer = re.match(
                r"^\*\*(?:Correct\s+)?(?:Answer|Ans)\s*[:.)-]\s*([A-Da-d])\*\*$",
                stripped,
                re.I,
            )
            if bold_answer:
                lines.append(f"Answer: {bold_answer.group(1).upper()}")
                continue
            if stripped.startswith("**") and stripped.endswith("**"):
                lines.append(stripped.strip("*").strip())
                continue
            lines.append(stripped)
        return "\n".join(lines).strip()

    def _split_markdown_pages(self, markdown_text):
        """Split Markdown into logical pages (e.g. questions vs answer key)."""
        markdown_text = (markdown_text or "").strip()
        if not markdown_text:
            return []

        parts = re.split(r"\n##\s+Answer(?:\s+Key)?\s*\n", markdown_text, maxsplit=1, flags=re.I)
        if len(parts) == 2:
            return [part.strip() for part in parts if part.strip()]

        page_parts = re.split(r"\n##\s+Page\s+\d+\s*\n", markdown_text)
        if len(page_parts) > 1:
            return [part.strip() for part in page_parts if part.strip()]

        return [markdown_text]

    def _validate_markdown_format(self, markdown_text):
        """Validate uploaded Markdown against the selected content type."""
        self.ensure_one()
        markdown_text = (markdown_text or "").strip()
        if len(markdown_text) < 20:
            raise UserError(self._markdown_validation_error("empty"))

        pages = self._split_markdown_pages(markdown_text)
        pages_plain = [self._strip_markdown_for_parsing(page) for page in pages]
        if self.content_type == "mcq":
            pages_plain = [self._to_readable_mcq_text(page) for page in pages_plain]
        plain = "\n\n".join(p for p in pages_plain if p.strip()).strip()

        if self.content_type == "options":
            if not self._parse_options_markdown(markdown_text) and not self._parse_options_text(plain):
                raise UserError(self._markdown_validation_error("options"))
            return pages_plain

        if self.content_type == "qa":
            pairs = self._get_qa_pairs(plain, pages=pages_plain)
            if not pairs:
                raise UserError(self._markdown_validation_error("qa"))
            return pages_plain

        if self.content_type == "mcq":
            pairs = self._parse_mcq_text(plain, pages=pages_plain)
            if not pairs:
                raise UserError(self._markdown_validation_error("mcq"))
            return pages_plain

        sections = [
            part.strip()
            for part in re.split(r"\n##\s+", plain)
            if part.strip() and len(part.strip()) >= 40
        ]
        if not sections and len(plain) < 40:
            raise UserError(self._markdown_validation_error("text"))
        return pages_plain

    @api.depends("filename")
    def _compute_file_extension(self):
        for doc in self:
            name = (doc.filename or "").lower().strip()
            doc.file_extension = name[name.rfind(".") :] if "." in name else ""

    @api.depends("chunk_ids")
    def _compute_chunk_count(self):
        for doc in self:
            doc.chunk_count = len(doc.chunk_ids)

    @api.depends("chunk_ids.content")
    def _compute_char_count(self):
        for doc in self:
            doc.char_count = sum(len(c.content or "") for c in doc.chunk_ids)

    @api.model
    def _get_or_create_auto_learned_document(self, company_id=None):
        """Find or create the singleton auto-learned knowledge document for a company."""
        company_id = company_id or self.env.company.id
        doc = self.search([
            ("is_auto_learned", "=", True),
            ("company_id", "=", company_id),
        ], limit=1)
        if doc:
            return doc
        return self.create({
            "name": _("Auto-Learned from Conversations"),
            "content_type": "qa",
            "source_type": "file",
            "state": "ready",
            "is_auto_learned": True,
            "company_id": company_id,
        })

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        for doc in records:
            if doc._has_processable_content():
                doc._process_document()
        return records

    def write(self, vals):
        reprocess_keys = {"file_data", "filename", "source_type", "content_type"}
        reprocess = (
            bool(reprocess_keys & set(vals))
            and not self.env.context.get("knowledge_skip_reprocess")
        )
        res = super().write(vals)
        if reprocess:
            self.filtered(lambda d: d._has_processable_content())._process_document()
        return res

    def _has_processable_content(self):
        self.ensure_one()
        return bool(self.file_data)

    def action_process_document(self):
        for doc in self:
            doc._process_document()
        return True

    def action_regenerate_embeddings(self):
        """Manager-only: re-embed this document's chunks — needed after switching the
        embedding provider or model, since old vectors stay stored but stale (wrong
        model/dimension) until each chunk is individually re-saved otherwise."""
        self.mapped("chunk_ids")._refresh_embeddings()
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": _("Embeddings Regenerated"),
                "message": _("%d section(s) re-embedded.", sum(len(d.chunk_ids) for d in self)),
                "type": "success",
                "sticky": False,
            },
        }

    def action_reset_draft(self):
        self.write({
            "state": "draft",
            "error_message": False,
            "converted_text": False,
            "converted_markdown": False,
            "markdown_file": False,
            "markdown_filename": False,
        })
        self.mapped("chunk_ids").unlink()

    def _markdown_basename(self):
        base = re.sub(r"[^\w\s-]", "", self.name or "document").strip()
        base = re.sub(r"[\s_-]+", "_", base)
        return base or f"knowledge_{self.id or 'new'}"

    def _normalize_markdown_upload(self, text):
        """Light cleanup for uploaded .md files while preserving structure."""
        if not text:
            return ""
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", text)
        return text.strip() + "\n"

    def _paragraphs_to_markdown_lines(self, text):
        lines = []
        for para in (text or "").split("\n\n"):
            para = para.strip()
            if not para:
                continue
            if len(para) < 80 and para.isupper() and " " in para:
                lines.extend([f"## {para.title()}", ""])
            elif len(para) < 60 and para.endswith(":") and "\n" not in para:
                lines.extend([f"### {para[:-1].strip()}", ""])
            else:
                lines.append(para)
            lines.append("")
        return lines

    def _build_markdown_content(self, pages, plain_text=None):
        """Convert any extracted document content into a Markdown file body."""
        self.ensure_one()
        lines = [f"# {self.name}", ""]
        if self.description:
            lines.extend([self.description.strip(), ""])
        if self.category:
            lines.extend([f"**Category:** {self.category}", ""])
        if self.filename:
            lines.extend([f"**Source:** `{self.filename}`", ""])
        lines.extend(["---", ""])

        source_text = plain_text or "\n\n".join(p for p in (pages or []) if p.strip()).strip()

        if self.content_type == "options":
            lines.extend(["## Options", ""])
            for option in self._parse_options_text(source_text):
                lines.extend([
                    f"### {option['key']}. {option['label']}",
                    "",
                    option["answer"],
                    "",
                ])
            return "\n".join(lines).strip() + "\n"

        if self.content_type in ("qa", "mcq"):
            title = "## Multiple Choice Questions" if self.content_type == "mcq" else "## Questions & Answers"
            lines.extend([title, ""])
            for index, qa in enumerate(self._get_qa_pairs(source_text, pages=pages), start=1):
                qnum = qa.get("number") or index
                lines.extend([
                    f"### Q{qnum}. {qa['question']}",
                    "",
                ])
                for key in sorted((qa.get("options") or {}).keys()):
                    lines.append(f"{key}) {qa['options'][key]}")
                if qa.get("options"):
                    lines.append("")
                if qa.get("correct_key"):
                    lines.extend([f"**Answer: {qa['correct_key']}**", ""])
                else:
                    lines.extend([qa["answer"], ""])
            return "\n".join(lines).strip() + "\n"

        if len([p for p in (pages or []) if (p or "").strip()]) > 1:
            for page_idx, page_text in enumerate(pages, start=1):
                if not (page_text or "").strip():
                    continue
                lines.extend([f"## Page {page_idx}", ""])
                lines.extend(self._paragraphs_to_markdown_lines(page_text))
        else:
            lines.extend(self._paragraphs_to_markdown_lines(source_text))

        return "\n".join(lines).strip() + "\n"

    def _save_markdown_artifact(self, markdown_content, replace_upload=False):
        """Persist Markdown text and downloadable .md binary on the document.

        When replace_upload is True (PDF/DOCX uploads), the uploaded file is
        replaced with the generated .md so only Markdown is kept on the record.
        """
        self.ensure_one()
        markdown_content = (markdown_content or "").strip()
        if markdown_content and not markdown_content.endswith("\n"):
            markdown_content += "\n"
        md_filename = f"{self._markdown_basename()}.md"
        encoded = (
            base64.b64encode(markdown_content.encode("utf-8"))
            if markdown_content
            else False
        )
        vals = {
            "converted_markdown": markdown_content or False,
            "markdown_file": encoded,
            "markdown_filename": md_filename if markdown_content else False,
        }
        if replace_upload and encoded:
            vals.update({
                "file_data": encoded,
                "filename": md_filename,
            })
        self.with_context(knowledge_skip_reprocess=True).write(vals)

    def _parse_options_markdown(self, markdown_text):
        """Parse ### 1. Label blocks from Markdown options menus."""
        markdown_text = markdown_text or ""
        options = []
        for block in re.split(r"\n(?=###\s+)", markdown_text):
            block = block.strip()
            if not block.startswith("###"):
                continue
            lines = block.split("\n", 1)
            header = lines[0].strip()
            body = lines[1].strip() if len(lines) > 1 else ""
            match = re.match(r"###\s+(\d+)\.\s*(.+)$", header)
            if match and body:
                options.append({
                    "key": match.group(1),
                    "label": match.group(2).strip(),
                    "answer": body,
                })
        return options

    def _to_readable_text(self, text):
        """Normalize raw file/PDF extraction into clean searchable plain text."""
        if not text:
            return ""
        text = unicodedata.normalize("NFKC", text)
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", text)
        # Common PDF ligatures / odd whitespace
        text = text.replace("\u00a0", " ").replace("\ufeff", "")
        # De-hyphenate words split across lines: "ship-\nment" -> "shipment"
        text = re.sub(r"(\w)-\s*\n\s*(\w)", r"\1\2", text)
        # Join broken lines inside paragraphs; keep blank lines as paragraph breaks
        paragraphs = []
        buffer = []
        for line in text.split("\n"):
            stripped = re.sub(r"[ \t]+", " ", line).strip()
            if not stripped:
                if buffer:
                    paragraphs.append(" ".join(buffer))
                    buffer = []
                continue
            if buffer and not buffer[-1].endswith((".", "!", "?", ":", ";")):
                buffer.append(stripped)
            elif buffer:
                paragraphs.append(" ".join(buffer))
                buffer = [stripped]
            else:
                buffer = [stripped]
        if buffer:
            paragraphs.append(" ".join(buffer))
        return "\n\n".join(p for p in paragraphs if p).strip()

    def _looks_like_mcq_document(self, text):
        text = text or ""
        option_lines = len(re.findall(
            r"(?:^|\n)\s*(?:\([A-Da-d]\)|[A-Da-d][\).])\s",
            text,
            re.MULTILINE,
        ))
        answer_lines = len(re.findall(
            r"(?:^|\n)\s*(?:Correct\s+)?(?:Answer|Ans)\s*[:.)-]",
            text,
            re.IGNORECASE | re.MULTILINE,
        ))
        question_lines = len(re.findall(
            r"(?:^|\n)\s*(?:(?:Q(?:uestion)?\s*)?\d+[\).:]|Question\s+\d+)",
            text,
            re.IGNORECASE | re.MULTILINE,
        ))
        return option_lines >= 3 and answer_lines >= 1 and question_lines >= 1

    def _to_readable_mcq_text(self, text):
        """Normalize PDF text while keeping MCQ option and answer lines separate."""
        if not text:
            return ""
        text = unicodedata.normalize("NFKC", text)
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", text)
        text = text.replace("\u00a0", " ").replace("\ufeff", "")
        text = re.sub(r"(\w)-\s*\n\s*(\w)", r"\1\2", text)

        option_line = re.compile(r"^\s*(?:\([A-Da-d]\)|[A-Da-d][\).])\s")
        answer_line = re.compile(
            r"^\s*(?:Correct\s+)?(?:Answer|Ans)\s*[:.)-]",
            re.IGNORECASE,
        )
        question_line = re.compile(
            r"^\s*(?:(?:Q(?:uestion)?\s*)?\d+[\).:]|Question\s+\d+)",
            re.IGNORECASE,
        )

        lines_out = []
        for line in text.split("\n"):
            stripped = re.sub(r"[ \t]+", " ", line).strip()
            if not stripped:
                if lines_out and lines_out[-1]:
                    lines_out.append("")
                continue
            keep_separate = (
                stripped.endswith("?")
                or question_line.match(stripped)
                or option_line.match(stripped)
                or answer_line.match(stripped)
                or (len(re.findall(r"(?:\([A-Da-d]\)|[A-Da-d][\).])\s*", stripped)) >= 2)
            )
            if keep_separate or not lines_out or not lines_out[-1]:
                lines_out.append(stripped)
            else:
                lines_out[-1] = f"{lines_out[-1]} {stripped}"
        return "\n".join(lines_out).strip()

    def _auto_structure_with_llm(self, raw_text):
        """Ask the configured chat LLM to insert '## Section' headings into unheaded text
        so it chunks by topic instead of blind 2000-char windows. Reuses the same
        _call_llm path as knowledge-rerank - no separate provider/key needed. Copy-only:
        the AI is told to insert headings, never rewrite/shorten content. Falls back to
        the original text (still gets chunked, just blindly) on any failure, missing
        provider, oversized input, or if the result looks like content got dropped."""
        if len(raw_text) > AUTO_STRUCTURE_MAX_CHARS:
            return raw_text
        engine = self.env["ai.callcenter.engine"].sudo()
        config = engine._get_config(company=self.company_id or self.env.company)
        if not config.get("api_key") and config.get("provider") != "custom":
            return raw_text
        prompt = (
            "Add Markdown '## Short Title' heading lines to structure the text below into "
            "logical sections (one per scene, chapter, or topic change). Do NOT summarize, "
            "rewrite, shorten, or remove any sentence - copy the original text exactly, only "
            "inserting heading lines between sections.\n\n"
            'Reply with ONLY JSON, no other text: {"structured_markdown": "<full text with '
            'headings inserted>"}'
        )
        result, error = engine._call_llm(
            config, prompt, [{"role": "user", "content": raw_text}], deadline_seconds=30
        )
        structured = (result or {}).get("structured_markdown") or (result or {}).get("reply")
        if error or not structured:
            return raw_text
        # Safety net: if stripping the inserted headings leaves noticeably less text than
        # the original, the AI dropped content - trust the original over a lossy rewrite.
        stripped = re.sub(r"(?m)^#{1,6}\s.*$", "", structured).strip()
        if len(stripped) < len(raw_text) * 0.85:
            return raw_text
        return structured

    def _process_document(self):
        self.ensure_one()
        if not self._has_processable_content():
            raise UserError(
                _("Please upload a Markdown (.md) file before processing.")
            )

        ext = (self.file_extension or "").lower()
        if ext not in SUPPORTED_EXTENSIONS:
            raise UserError(self._markdown_validation_error("extension"))

        self.write({
            "state": "processing",
            "error_message": False,
            "converted_text": False,
            "converted_markdown": False,
            "markdown_file": False,
            "markdown_filename": False,
        })
        self.chunk_ids.unlink()

        try:
            raw = base64.b64decode(self.file_data)
            raw_md = self._normalize_markdown_upload(self._extract_text_pages(raw)[0])
            if (
                self.auto_structure
                and self.content_type == "text"
                and not re.search(r"(?m)^##\s", raw_md)
            ):
                raw_md = self._auto_structure_with_llm(raw_md)
            pages_plain = self._validate_markdown_format(raw_md)
            converted = "\n\n".join(p for p in pages_plain if p.strip()).strip()
            self.write({"converted_text": converted or False})
            self._save_markdown_artifact(raw_md, replace_upload=False)

            if not converted:
                raise UserError(self._markdown_validation_error("empty"))

            if self.content_type == "options":
                chunks = self._build_chunks_from_options(converted, markdown_text=raw_md)
            elif self.content_type in ("qa", "mcq"):
                chunks = self._build_chunks_from_qa(converted, pages=pages_plain)
            else:
                chunks = self._build_chunks_from_headings(raw_md, pages_plain)
            if not chunks:
                raise UserError(self._markdown_validation_error(self.content_type))

            self.env["ai.callcenter.knowledge.chunk"].create(chunks)
            self.write({"state": "ready", "error_message": False})
        except UserError as exc:
            self.write({"state": "error", "error_message": str(exc)})
            raise
        except Exception as exc:
            _logger.exception("Knowledge document processing failed for %s", self.id)
            self.write({"state": "error", "error_message": str(exc)})
            raise UserError(_("Failed to process document: %s", exc)) from exc

    def _extract_text_pages(self, raw_bytes):
        for encoding in ("utf-8", "utf-8-sig", "latin-1"):
            try:
                return [raw_bytes.decode(encoding)]
            except UnicodeDecodeError:
                continue
        raise UserError(_("Could not decode the text file. Save it as UTF-8."))

    _OPTION_LINE_PATTERNS = (
        re.compile(r"^\s*(\d+)\s*\|\s*([^|]+?)\s*\|\s*(.+)\s*$"),
        re.compile(r"^\s*(\d+)\s*[-–]\s*([^-–]+?)\s*[-–]\s*(.+)\s*$"),
        re.compile(r"^\s*(\d+)[.)]\s*([^:–-]+?)\s*[:–-]\s*(.+)\s*$"),
        re.compile(r"^\s*([a-zA-Z][\w\s-]{0,40})\s*\|\s*(.+)\s*$"),
    )

    def _parse_options_text(self, text):
        """Parse options menu lines into {key, label, answer} dicts."""
        options = []
        for raw_line in (text or "").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            matched = False
            for pattern in self._OPTION_LINE_PATTERNS:
                match = pattern.match(line)
                if not match:
                    continue
                groups = match.groups()
                if len(groups) == 3:
                    key, label, answer = groups
                else:
                    key, answer = groups
                    label = key
                key = (key or "").strip()
                label = (label or key).strip()
                answer = (answer or "").strip()
                if key and answer:
                    options.append({"key": key, "label": label, "answer": answer})
                    matched = True
                break
            if not matched and "|" in line:
                parts = [p.strip() for p in line.split("|")]
                if len(parts) >= 3 and parts[0] and parts[-1]:
                    options.append({
                        "key": parts[0],
                        "label": parts[1] or parts[0],
                        "answer": "|".join(parts[2:]).strip(),
                    })
        return options

    def _build_chunks_from_options(self, text, markdown_text=None):
        """Each parsed option becomes one chunk with its direct answer."""
        self.ensure_one()
        options = self._parse_options_markdown(markdown_text or "")
        if not options:
            options = self._parse_options_text(text)
        chunks = []
        for index, option in enumerate(options, start=1):
            label = option["label"]
            chunks.append({
                "document_id": self.id,
                "sequence": index * 10,
                "name": f"{self.name} — {label}",
                "content": option["answer"],
                "chunk_type": "option",
                "option_key": option["key"],
                "option_label": label,
            })
        return chunks

    _MCQ_OPTION_LINE = re.compile(
        r"^\s*(?:[-*•]\s*)?(?:\(([A-Da-d])\)|([A-Da-d])\s*[\).:\-])\s*(.+?)\s*$",
        re.IGNORECASE,
    )
    _MCQ_ANSWER_LINE = re.compile(
        r"^\s*(?:Correct\s+)?(?:Answer|Ans)\s*[:.)-]\s*(?:\(([A-Da-d])\)|([A-Da-d]))\s*$",
        re.IGNORECASE,
    )
    _MCQ_BLOCK_START = re.compile(
        r"^(?:(?:Q(?:uestion)?\s*)?\d+[\).:]|Question\s+\d+|\d+[\).]\s+\S)",
        re.IGNORECASE,
    )
    _MCQ_ANSWER_KEY_SECTION = re.compile(
        r"^(?:answer\s+(?:key|sheet)|answers|solutions?|key)\s*[:.)-]?\s*(.*)$",
        re.IGNORECASE,
    )
    _MCQ_ANSWER_KEY_ENTRY = re.compile(
        r"(?:^|[\s,;|])(?:q(?:uestion)?\s*)?(?P<num>\d+)\s*"
        r"(?:[\).:\-–—]\s*|\s+)(?:\(([A-Da-d])\)|([A-Da-d]))(?:\b|$)",
        re.IGNORECASE,
    )
    _MCQ_INLINE_OPTIONS = re.compile(
        r"(?:^|\s)(?:\(([A-Da-d])\)|([A-Da-d])[\).])\s*",
        re.IGNORECASE,
    )

    def _format_mcq_answer_text(self, correct_key, options):
        """Return the plain MCQ answer text shown to customers (no A/B/C/D label)."""
        key = (correct_key or "").upper()
        return (options or {}).get(key, "").strip()

    def _clean_mcq_question(self, question):
        return re.sub(r"\s+", " ", question or "").strip(" -:\t\n")

    def _split_mcq_blocks(self, text):
        lines = (text or "").split("\n")
        blocks = []
        current = []
        for line in lines:
            stripped = line.strip()
            if not stripped:
                continue
            if self._MCQ_BLOCK_START.match(stripped) and current:
                blocks.append("\n".join(current))
                current = [stripped]
            else:
                current.append(stripped)
        if current:
            blocks.append("\n".join(current))
        return blocks

    def _parse_inline_mcq_options(self, line):
        matches = list(self._MCQ_INLINE_OPTIONS.finditer(line or ""))
        if len(matches) < 2:
            return {}
        options = {}
        for index, match in enumerate(matches):
            key = (match.group(1) or match.group(2)).upper()
            start = match.end()
            end = matches[index + 1].start() if index + 1 < len(matches) else len(line)
            options[key] = self._clean_qa_answer(line[start:end])
        return options

    def _parse_mcq_answer_keys_inline(self, text):
        """Extract {question_number: answer_letter} from compact answer-key lines."""
        keys = {}
        for match in self._MCQ_ANSWER_KEY_ENTRY.finditer(text or ""):
            num = match.group("num")
            letter = (match.group(2) or match.group(3) or "").upper()
            if num and letter:
                keys[num] = letter
        return keys

    def _parse_mcq_answer_keys(self, text):
        """Parse answer keys from a page or answer-key section."""
        keys = {}
        if not text:
            return keys

        in_key_section = False
        for line in (text or "").split("\n"):
            stripped = line.strip()
            if not stripped:
                continue

            if self._MCQ_ANSWER_LINE.match(stripped):
                continue

            section_match = self._MCQ_ANSWER_KEY_SECTION.match(stripped)
            if section_match:
                in_key_section = True
                tail = (section_match.group(1) or "").strip()
                if tail:
                    keys.update(self._parse_mcq_answer_keys_inline(tail))
                continue

            if in_key_section or self._looks_like_answer_key_line(stripped):
                keys.update(self._parse_mcq_answer_keys_inline(stripped))
            else:
                inline = self._parse_mcq_answer_keys_inline(stripped)
                if inline and (in_key_section or len(inline) >= 2 or self._looks_like_answer_key_line(stripped)):
                    keys.update(inline)
        return keys

    def _looks_like_answer_key_line(self, line):
        line = (line or "").strip()
        if not line:
            return False
        entries = list(self._MCQ_ANSWER_KEY_ENTRY.finditer(line))
        if len(entries) >= 2:
            return True
        if len(entries) == 1 and len(line) <= 40 and "?" not in line:
            return True
        return False

    def _is_answer_key_only_page(self, text):
        text = (text or "").strip()
        if not text:
            return False
        if self._MCQ_ANSWER_KEY_SECTION.match(text.split("\n")[0].strip()):
            return True
        key_count = len(self._parse_mcq_answer_keys(text))
        question_marks = text.count("?")
        option_lines = len(re.findall(
            r"(?:^|\n)\s*(?:\([A-Da-d]\)|[A-Da-d][\).])\s+\w",
            text,
            re.MULTILINE,
        ))
        return key_count >= 2 and question_marks == 0 and option_lines < 2

    def _parse_mcq_block(self, block, default_number=None):
        """Parse one MCQ block; answer may be filled later from a page answer key."""
        lines = [line for line in (block or "").split("\n") if line.strip()]
        if not lines:
            return None

        number = default_number
        question_lines = []
        options = {}
        correct_key = None

        for line in lines:
            answer_match = self._MCQ_ANSWER_LINE.match(line)
            if answer_match:
                correct_key = (answer_match.group(1) or answer_match.group(2)).upper()
                continue

            if self._MCQ_ANSWER_KEY_SECTION.match(line):
                continue
            if self._looks_like_answer_key_line(line):
                continue

            option_match = self._MCQ_OPTION_LINE.match(line)
            if option_match:
                key = (option_match.group(1) or option_match.group(2)).upper()
                options[key] = self._clean_qa_answer(option_match.group(3))
                continue

            inline_options = self._parse_inline_mcq_options(line)
            if inline_options:
                options.update(inline_options)
                continue

            header_match = re.match(
                r"^(?:(?:Q(?:uestion)?\s*)?(?P<num>\d+)[\).:]\s*|"
                r"Question\s+(?P<num2>\d+)\s*[:.)-]?\s*)(?P<rest>.+)$",
                line,
                re.IGNORECASE,
            )
            if header_match:
                number = header_match.group("num") or header_match.group("num2") or number
                question_lines.append(header_match.group("rest"))
            else:
                question_lines.append(line)

        question = self._clean_mcq_question(" ".join(question_lines))
        if not question:
            return None
        if len(options) < 2 and not correct_key:
            return None

        result = {
            "question": question,
            "number": number,
            "options": options,
            "correct_key": correct_key,
            "answer": "",
        }
        if correct_key:
            result["answer"] = self._format_mcq_answer_text(correct_key, options)
        return result

    def _finalize_mcq_pair(self, pair):
        if not pair or not pair.get("correct_key"):
            return None
        if not pair.get("answer"):
            pair["answer"] = self._format_mcq_answer_text(
                pair["correct_key"], pair.get("options")
            )
        return pair

    def _apply_mcq_answer_keys(self, questions, answer_keys):
        """Attach answer-key letters to parsed questions by question number."""
        finalized = []
        for index, pair in enumerate(questions, start=1):
            num = str(pair.get("number") or index)
            pair["number"] = num
            if not pair.get("correct_key"):
                pair["correct_key"] = answer_keys.get(num)
            finalized_pair = self._finalize_mcq_pair(pair)
            if finalized_pair:
                finalized.append(finalized_pair)
        return finalized

    def _parse_mcq_text_from_pages(self, pages):
        """Parse MCQs page-by-page; answer keys may be at the bottom of a page or on later pages."""
        pages = [p for p in (pages or []) if (p or "").strip()]
        if not pages:
            return []

        all_questions = []
        global_answer_keys = {}
        auto_number = 1

        for page_text in pages:
            page_text = (page_text or "").strip()
            page_keys = self._parse_mcq_answer_keys(page_text)
            global_answer_keys.update(page_keys)

            if self._is_answer_key_only_page(page_text):
                continue

            for block in self._split_mcq_blocks(page_text):
                parsed = self._parse_mcq_block(block)
                if not parsed:
                    continue
                if not parsed.get("number"):
                    parsed["number"] = str(auto_number)
                if not parsed.get("correct_key"):
                    parsed["correct_key"] = page_keys.get(str(parsed["number"]))
                finalized = self._finalize_mcq_pair(parsed)
                if finalized:
                    all_questions.append(finalized)
                else:
                    all_questions.append(parsed)
                auto_number += 1

        if not all_questions:
            return []

        unresolved = [q for q in all_questions if not q.get("correct_key")]
        if unresolved and global_answer_keys:
            for q in unresolved:
                num = str(q.get("number"))
                if num in global_answer_keys:
                    q["correct_key"] = global_answer_keys[num]
                    self._finalize_mcq_pair(q)

        return [q for q in all_questions if q.get("answer")]

    def _parse_mcq_text(self, text, pages=None):
        """Parse MCQs with flexible layout; answer keys may be separate per page."""
        if pages and any((p or "").strip() for p in pages):
            pairs = self._parse_mcq_text_from_pages(pages)
            if pairs:
                return pairs

        text = (text or "").strip()
        if not text:
            return []

        answer_keys = self._parse_mcq_answer_keys(text)
        questions = []
        auto_number = 1
        for block in self._split_mcq_blocks(text):
            parsed = self._parse_mcq_block(block)
            if parsed:
                if not parsed.get("number"):
                    parsed["number"] = str(auto_number)
                questions.append(parsed)
                auto_number += 1
        return self._apply_mcq_answer_keys(questions, answer_keys)

    def _parse_qa_from_markdown_lines(self, text):
        """Parse Q1. / Question 1. blocks produced from Markdown uploads."""
        pairs = []
        blocks = re.split(r"\n(?=(?:Q\d+\.|Question\s+\d+))", text or "", flags=re.I)
        for block in blocks:
            block = block.strip()
            if not block:
                continue
            lines = block.split("\n", 1)
            header_match = re.match(
                r"^(?:Q(?P<num>\d+)|Question\s+(?P<num2>\d+))\.\s*(?P<question>.+)$",
                lines[0].strip(),
                re.I,
            )
            if not header_match:
                continue
            body = lines[1].strip() if len(lines) > 1 else ""
            if not body:
                continue
            if self._MCQ_OPTION_LINE.search(body) or re.search(
                r"(?:^|\n)\s*(?:Correct\s+)?(?:Answer|Ans)\s*[:.)-]",
                body,
                re.I,
            ):
                continue
            pairs.append({
                "question": self._clean_qa_question(header_match.group("question")),
                "answer": self._clean_qa_answer(body),
                "number": header_match.group("num") or header_match.group("num2"),
            })
        return pairs

    def _get_qa_pairs(self, text, pages=None):
        """Return MCQ pairs when detected, otherwise standard Q/A pairs."""
        self.ensure_one()
        if self.content_type == "mcq":
            return self._parse_mcq_text(text, pages=pages)
        markdown_qa = self._parse_qa_from_markdown_lines(text)
        if markdown_qa:
            return markdown_qa
        if self._looks_like_mcq_document(text):
            mcq_pairs = self._parse_mcq_text(text, pages=pages)
            if mcq_pairs:
                return mcq_pairs
        return self._parse_qa_text(text)

    _QA_BLOCK_PATTERN = re.compile(
        r"(?:^|\n)\s*(?:Q(?:uestion)?\s*[:.)-]\s*)(?P<question>.+?)"
        r"\s+(?:A(?:nswer)?\s*[:.)-]\s*)(?P<answer>.*?)(?=\n\s*Q(?:uestion)?\s*[:.)-]|\Z)",
        re.IGNORECASE | re.DOTALL,
    )

    def _clean_qa_question(self, question):
        question = re.sub(r"\s+", " ", question or "").strip(" -:\t\n")
        if not question:
            return ""
        return question if question.endswith("?") else f"{question}?"

    def _clean_qa_answer(self, answer):
        return re.sub(r"\s+", " ", answer or "").strip()

    def _question_from_heading(self, heading):
        heading = re.sub(r"^[#*\-\d.)\s]+", "", heading or "").strip(" :.-")
        if not heading:
            return ""
        return _("What does %(document)s say about %(topic)s?", document=self.name, topic=heading)

    def _question_from_answer(self, answer, index):
        words = re.findall(r"\w+", answer or "")[:8]
        if words:
            topic = " ".join(words)
            return _("What does %(document)s say about %(topic)s?", document=self.name, topic=topic)
        return _("What is answer %(number)s from %(document)s?", number=index, document=self.name)

    def _parse_qa_text(self, text):
        """Parse explicit Q/A blocks or convert readable document sections into Q/A pairs."""
        text = (text or "").strip()
        if not text:
            return []

        pairs = []
        for match in self._QA_BLOCK_PATTERN.finditer(f"\n{text}"):
            question = self._clean_qa_question(match.group("question"))
            answer = self._clean_qa_answer(match.group("answer"))
            if question and answer:
                pairs.append({"question": question, "answer": answer})
        if pairs:
            return pairs

        paragraphs = [p.strip() for p in re.split(r"\n\s*\n+", text) if p.strip()]
        idx = 0
        while idx < len(paragraphs):
            current = paragraphs[idx]
            if current.endswith("?") and idx + 1 < len(paragraphs):
                answer = self._clean_qa_answer(paragraphs[idx + 1])
                if answer:
                    pairs.append({
                        "question": self._clean_qa_question(current),
                        "answer": answer,
                    })
                    idx += 2
                    continue

            is_heading = (
                len(current) <= 90
                and idx + 1 < len(paragraphs)
                and not current.endswith((".", "!", "?"))
            )
            if is_heading:
                answer = self._clean_qa_answer(paragraphs[idx + 1])
                question = self._question_from_heading(current)
                if question and answer:
                    pairs.append({"question": question, "answer": answer})
                    idx += 2
                    continue

            answer = self._clean_qa_answer(current)
            if len(answer) >= 40:
                pairs.append({
                    "question": self._question_from_answer(answer, len(pairs) + 1),
                    "answer": answer,
                })
            idx += 1
        return pairs

    def _build_chunks_from_qa(self, text, pages=None):
        """Each Q/A pair becomes a direct-answer searchable chunk."""
        self.ensure_one()
        chunks = []
        for index, qa in enumerate(self._get_qa_pairs(text, pages=pages), start=1):
            question = qa["question"]
            answer = (qa.get("answer") or "").strip()
            options = qa.get("options") or {}
            correct_key = qa.get("correct_key")
            if not answer and correct_key:
                answer = self._format_mcq_answer_text(correct_key, options)
            qnum = qa.get("number") or index
            content_lines = [f"Question: {question}"]
            for key in sorted(options.keys()):
                content_lines.append(f"{key}) {options[key]}")
            content_lines.append(f"Answer: {answer}")
            chunks.append({
                "document_id": self.id,
                "sequence": index * 10,
                "name": f"{self.name} — Q{qnum}",
                "content": "\n".join(content_lines),
                "chunk_type": "qa",
                "question_text": question,
                "answer_text": answer,
                "option_key": str(qnum),
            })
        return chunks

    def _char_window_split(self, text, max_len=None):
        """Split text into overlapping <= max_len pieces (default CHUNK_SIZE/CHUNK_OVERLAP),
        dropping any trailing scrap under 40 chars. Shared by both chunk builders below."""
        max_len = max_len or CHUNK_SIZE
        pieces = []
        start = 0
        while start < len(text):
            end = min(start + max_len, len(text))
            piece = text[start:end].strip()
            if len(piece) >= 40:
                pieces.append(piece)
            if end >= len(text):
                break
            start = max(end - CHUNK_OVERLAP, start + 1)
        return pieces

    def _build_chunks_from_pages(self, pages):
        """Heading-blind fallback: split page text into overlapping chunks for keyword
        search. Used only when the document has no '## ' section headings at all — see
        _build_chunks_from_headings, which is preferred whenever headings are present."""
        self.ensure_one()
        combined = ""
        for page_idx, page_text in enumerate(pages, start=1):
            normalized = re.sub(r"\s+", " ", page_text or "").strip()
            if not normalized:
                continue
            marker = f"[Page {page_idx}]"
            combined = f"{combined}\n\n{marker}\n{normalized}" if combined else f"{marker}\n{normalized}"

        combined = combined.strip()
        if not combined:
            return []

        chunks = []
        sequence = 10
        for piece in self._char_window_split(combined):
            page_nums = [int(n) for n in re.findall(r"\[Page (\d+)\]", piece)]
            page_from = min(page_nums) if page_nums else 0
            page_to = max(page_nums) if page_nums else page_from
            if page_from and page_from == page_to:
                section = _("Page %(page)s", page=page_from)
            elif page_from:
                section = _("Pages %(start)s-%(end)s", start=page_from, end=page_to)
            else:
                section = _("Section %(num)s", num=len(chunks) + 1)
            chunks.append({
                "document_id": self.id,
                "sequence": sequence,
                "name": f"{self.name} ({section})",
                "content": piece,
                "page_from": page_from or False,
                "page_to": page_to or False,
                "chunk_type": "text",
            })
            sequence += 10

        return chunks

    @api.model
    def _split_by_h2(self, markdown_text):
        """Return [(heading, raw_body), ...] split at top-level '## ' lines (not '### ').
        Empty list when the document has no '## ' headings at all. Tracks fenced code
        blocks (```) so a comment line inside a code sample that happens to start with
        '## ' is never mistaken for a real heading."""
        lines = (markdown_text or "").splitlines()
        sections = []
        heading = None
        body = []
        found = False
        in_fence = False
        for line in lines:
            if line.strip().startswith("```"):
                in_fence = not in_fence
            if not in_fence and line.startswith("## "):
                found = True
                if heading is not None or body:
                    sections.append((heading or "", "\n".join(body)))
                heading = line[3:].strip()
                body = []
            else:
                body.append(line)
        if heading is not None or body:
            sections.append((heading or "", "\n".join(body)))
        return sections if found else []

    def _build_chunks_from_headings(self, raw_md, pages_plain):
        """One chunk per '## Heading' section, matching what the on-screen format help
        promises ("one topic per heading works best") — instead of blind character-window
        slicing that mixes unrelated topics into a single chunk. Falls back to
        _build_chunks_from_pages when the document has no '## ' headings."""
        self.ensure_one()
        sections = self._split_by_h2(raw_md)
        if not sections:
            return self._build_chunks_from_pages(pages_plain)

        chunks = []
        sequence = 10
        for heading, body_raw in sections:
            body_text = re.sub(r"\s+", " ", self._strip_markdown_for_parsing(body_raw)).strip()
            if not body_text:
                continue
            # A deliberate "## Heading" section is real structure, not a char-window's
            # trailing scrap — unlike _char_window_split's 40-char floor, don't drop a
            # short-but-complete section (e.g. "## Hours" -> "9am-5pm Mon-Fri").
            if len(body_text) <= CHUNK_SIZE:
                pieces = [body_text]
            else:
                pieces = self._char_window_split(body_text)
            for part_idx, piece in enumerate(pieces, start=1):
                label = heading if len(pieces) == 1 else f"{heading} (part {part_idx})"
                chunks.append({
                    "document_id": self.id,
                    "sequence": sequence,
                    "name": f"{self.name} — {label}" if label else self.name,
                    "content": piece,
                    "chunk_type": "text",
                })
                sequence += 10

        return chunks or self._build_chunks_from_pages(pages_plain)

from odoo.addons.pways_ai_callcenter.models.log_utils import apply_method_logging

apply_method_logging(AICallcenterKnowledgeDocument)

