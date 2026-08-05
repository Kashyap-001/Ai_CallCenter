# -*- coding: utf-8 -*-
"""Auto-structure with AI: optional LLM pass that inserts '## Heading' lines into
unheaded Text content before chunking, so a pasted story/notes with no manual
formatting still chunks by topic instead of a blind 2000-char window."""
import base64
from unittest.mock import patch

from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestAutoStructure(TransactionCase):

    def _md_file(self, content):
        return base64.b64encode(content.encode("utf-8"))

    def _create_md_doc(self, name, md_content, auto_structure=True):
        return self.env["ai.callcenter.knowledge.document"].create({
            "name": name,
            "content_type": "text",
            "auto_structure": auto_structure,
            "filename": "document.md",
            "file_data": self._md_file(md_content),
        })

    def test_unheaded_text_gets_structured_and_chunked_by_section(self):
        raw = (
            "Once upon a time in a small village, a fox lived near the river and watched "
            "the boats pass every morning. Years later, the fox left the village and "
            "traveled to the mountains, where it built a new den among the pines."
        )
        # Realistic restructuring: headings inserted, original sentences preserved verbatim
        # (must stay near-100% of raw's length or the lossy-content safety net kicks in).
        structured = (
            "## The Village\n\nOnce upon a time in a small village, a fox lived near the "
            "river and watched the boats pass every morning.\n\n"
            "## The Mountains\n\nYears later, the fox left the village and traveled to the "
            "mountains, where it built a new den among the pines."
        )
        with patch.object(
            type(self.env["ai.callcenter.engine"]), "_call_llm",
            return_value=({"structured_markdown": structured}, None),
        ):
            doc = self._create_md_doc("Story", raw)
        self.assertEqual(doc.state, "ready")
        self.assertEqual(doc.chunk_count, 2)
        names = doc.chunk_ids.mapped("name")
        self.assertTrue(any("The Village" in n for n in names))
        self.assertTrue(any("The Mountains" in n for n in names))

    def test_already_headed_text_skips_the_llm_call(self):
        md = "## Existing Section\n\nSome content here that is long enough."
        with patch.object(
            type(self.env["ai.callcenter.engine"]), "_call_llm",
            side_effect=AssertionError("must not call the LLM when headings already exist"),
        ):
            doc = self._create_md_doc("Already Headed", md)
        self.assertEqual(doc.state, "ready")

    def test_toggle_off_skips_the_llm_call(self):
        raw = "Plain unheaded text with no sections at all, just one long paragraph."
        with patch.object(
            type(self.env["ai.callcenter.engine"]), "_call_llm",
            side_effect=AssertionError("must not call the LLM when auto_structure is off"),
        ):
            doc = self._create_md_doc("No Auto Structure", raw, auto_structure=False)
        self.assertEqual(doc.state, "ready")

    def test_falls_back_to_original_text_on_llm_error(self):
        raw = "Plain unheaded text with no sections at all, just one long paragraph."
        with patch.object(
            type(self.env["ai.callcenter.engine"]), "_call_llm",
            return_value=(None, "provider timeout"),
        ):
            doc = self._create_md_doc("LLM Error", raw)
        # No crash, still processes via the blind-window fallback. converted_text is the
        # pipeline's stripped/normalized copy, not a byte-for-byte copy of the upload.
        self.assertEqual(doc.state, "ready")
        self.assertEqual(doc.converted_text, raw.strip())

    def test_falls_back_when_llm_appears_to_drop_content(self):
        raw = "A very long story paragraph about a fox and a river. " * 5
        with patch.object(
            type(self.env["ai.callcenter.engine"]), "_call_llm",
            return_value=({"structured_markdown": "## Summary\n\nA fox story."}, None),
        ):
            doc = self._create_md_doc("Lossy Result", raw)
        self.assertEqual(doc.state, "ready")
        self.assertEqual(doc.converted_text, raw.strip())
