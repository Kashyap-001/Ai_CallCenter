# -*- coding: utf-8 -*-
from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestVerifiedLearning(TransactionCase):
    """Verified-solution feedback loop: mark conversations/tickets as good examples."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.customer = cls.env["res.partner"].create({"name": "Verified Learning Customer"})
        # odoobot (the env.user default in tests) is always inactive by design, so
        # partner.user_ids would read empty for it — post chatter as a real active
        # internal user instead, matching how a real support agent would.
        cls.agent_user = cls.env.ref("base.user_admin")

    def test_conversation_verified_creates_auto_learned_chunk(self):
        conversation = self.env["ai.callcenter.conversation"].create({
            "partner_id": self.customer.id,
            "channel_type": "livechat",
        })
        self.env["ai.callcenter.message"].create({
            "conversation_id": conversation.id,
            "author_type": "customer",
            "body": "Do you ship to Canada?",
        })
        self.env["ai.callcenter.message"].create({
            "conversation_id": conversation.id,
            "author_type": "ai",
            "body": "Yes, we ship to Canada within 5-7 business days.",
            "action_taken": "none",
        })

        conversation.action_mark_verified_solution()

        self.assertTrue(conversation.verified_solution)
        chunk = self.env["ai.callcenter.knowledge.chunk"].search([
            ("is_auto_learned", "=", True),
            ("source_conversation_id", "=", conversation.id),
        ])
        self.assertTrue(chunk)
        self.assertIn("Canada", chunk.answer_text)

        # Isolate from this shared dev DB's own other active knowledge documents (real
        # shipping/returns content can plausibly compete for the same query) - same
        # established pattern as test_response_priority.py/test_semantic_search.py.
        Document = self.env["ai.callcenter.knowledge.document"].sudo()
        other_docs = Document.search([("active", "=", True), ("id", "!=", chunk.document_id.id)])
        other_docs.write({"active": False})
        self.addCleanup(other_docs.write, {"active": True})

        found = self.env["ai.callcenter.knowledge.chunk"].find_qa_match(
            "Do you ship to Canada?"
        )
        self.assertEqual(found, chunk)

        # Idempotent: calling again on an already-verified conversation is a no-op.
        conversation.action_mark_verified_solution()
        self.assertEqual(
            self.env["ai.callcenter.knowledge.chunk"].search_count([
                ("source_conversation_id", "=", conversation.id),
            ]),
            1,
        )

    def test_ticket_without_conversation_learns_from_chatter(self):
        ticket = self.env["ai.callcenter.support.ticket"].create({
            "name": "Order not received",
            "description": "<p>My order #123 never arrived.</p>",
            "partner_id": self.customer.id,
        })
        ticket.with_user(self.agent_user).message_post(
            body="We reshipped order #123 via express delivery."
        )

        ticket.action_mark_verified_solution()

        self.assertTrue(ticket.verified_solution)
        chunk = self.env["ai.callcenter.knowledge.chunk"].search([
            ("is_auto_learned", "=", True),
        ], order="id desc", limit=1)
        self.assertTrue(chunk)
        self.assertIn("reshipped", chunk.answer_text)

        # Idempotent: calling again does not create a duplicate chunk.
        count_before = self.env["ai.callcenter.knowledge.chunk"].search_count([
            ("is_auto_learned", "=", True),
        ])
        ticket.action_mark_verified_solution()
        count_after = self.env["ai.callcenter.knowledge.chunk"].search_count([
            ("is_auto_learned", "=", True),
        ])
        self.assertEqual(count_before, count_after)

    def test_ticket_without_resolution_raises(self):
        ticket = self.env["ai.callcenter.support.ticket"].create({
            "name": "Unresolved issue",
            "description": "<p>Something is broken.</p>",
            "partner_id": self.customer.id,
        })
        with self.assertRaises(UserError):
            ticket.action_mark_verified_solution()
