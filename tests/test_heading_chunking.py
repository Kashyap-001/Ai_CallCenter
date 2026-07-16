# -*- coding: utf-8 -*-
"""Text-type knowledge documents must chunk by '## Heading' section (one topic per
chunk, matching the on-screen format help), not by blind character-count windows that
mix unrelated topics together."""
import base64

from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestHeadingChunking(TransactionCase):

    def _md_file(self, content):
        return base64.b64encode(content.encode("utf-8"))

    def _create_md_doc(self, name, md_content):
        return self.env["ai.callcenter.knowledge.document"].create({
            "name": name,
            "content_type": "text",
            "filename": "document.md",
            "file_data": self._md_file(md_content),
        })

    def test_one_chunk_per_heading_no_topic_bleed(self):
        md = (
            "# Test Doc\n\n"
            "## Shipping\n\n"
            "Standard delivery takes 3-5 business days.\n\n"
            "## Returns\n\n"
            "Returns are accepted within 30 days.\n\n"
            "## Warranty\n\n"
            "All products carry a 1-year warranty."
        )
        doc = self._create_md_doc("Test Doc", md)
        self.assertEqual(doc.state, "ready")
        self.assertEqual(doc.chunk_count, 3)
        by_name = {c.name: c.content for c in doc.chunk_ids}
        self.assertIn("Test Doc — Shipping", by_name)
        self.assertIn("Test Doc — Returns", by_name)
        self.assertIn("Test Doc — Warranty", by_name)
        # No cross-contamination: the Shipping chunk shouldn't contain Returns/Warranty text.
        shipping_content = by_name["Test Doc — Shipping"]
        self.assertIn("3-5 business days", shipping_content)
        self.assertNotIn("30 days", shipping_content)
        self.assertNotIn("1-year warranty", shipping_content)

    def test_no_headings_falls_back_to_character_windows(self):
        md = "# Test Doc\n\n" + ("This is plain prose with no section headings at all. " * 5)
        doc = self._create_md_doc("Test Doc", md)
        self.assertEqual(doc.state, "ready")
        self.assertTrue(doc.chunk_count)
        # Fallback naming style (page/section), not heading-style " — <heading>".
        self.assertTrue(all(" — " not in c.name for c in doc.chunk_ids))

    def test_oversized_section_splits_into_parts(self):
        long_body = "Detailed policy text. " * 400  # well over CHUNK_SIZE (2000 chars)
        md = f"# Test Doc\n\n## Big Section\n\n{long_body}\n\n## Small Section\n\nShort text here."
        doc = self._create_md_doc("Test Doc", md)
        self.assertEqual(doc.state, "ready")
        part_names = [c.name for c in doc.chunk_ids if "Big Section" in c.name]
        self.assertGreater(len(part_names), 1)
        self.assertTrue(any("part 1" in n for n in part_names))
        small = doc.chunk_ids.filtered(lambda c: "Small Section" in c.name)
        self.assertEqual(len(small), 1)
