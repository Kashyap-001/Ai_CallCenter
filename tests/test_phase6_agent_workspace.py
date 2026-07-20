# -*- coding: utf-8 -*-
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestInternalNotes(TransactionCase):
    """6.3 Internal notes — agent-only, never sent to the customer."""

    def test_internal_notes_field_is_independent_of_message_log(self):
        partner = self.env["res.partner"].create({"name": "Notes Test Customer"})
        conversation = self.env["ai.callcenter.conversation"].sudo().create({
            "partner_id": partner.id, "channel_type": "livechat",
        })
        conversation.internal_notes = "Customer mentioned they're a VIP account."
        self.assertEqual(
            conversation.internal_notes, "Customer mentioned they're a VIP account."
        )
        # message_ids must still point at the AI conversation log, not mail.message -
        # this field name collision is the reason internal_notes exists as a plain
        # field instead of a full mail.thread chatter.
        self.assertEqual(
            conversation._fields["message_ids"].comodel_name, "ai.callcenter.message"
        )


@tagged("post_install", "-at_install")
class TestTakeOverConversation(TransactionCase):
    """6.2 Take over conversation — escalate + assign to me in one click."""

    def test_take_over_escalates_and_assigns(self):
        partner = self.env["res.partner"].create({"name": "Take Over Customer"})
        conversation = self.env["ai.callcenter.conversation"].sudo().create({
            "partner_id": partner.id, "channel_type": "whatsapp",
        })
        conversation.action_take_over()
        self.assertEqual(conversation.state, "escalated")
        self.assertEqual(conversation.user_id, self.env.user)

    def test_take_over_on_already_escalated_just_assigns(self):
        partner = self.env["res.partner"].create({"name": "Already Escalated Customer"})
        conversation = self.env["ai.callcenter.conversation"].sudo().create({
            "partner_id": partner.id, "channel_type": "whatsapp", "state": "escalated",
        })
        conversation.action_take_over()
        self.assertEqual(conversation.user_id, self.env.user)


@tagged("post_install", "-at_install")
class TestEscalationSlaTimer(TransactionCase):
    """6.1 Agent dashboard — SLA timer stamped on first escalation, not reset on re-escalation."""

    def _conversation(self):
        partner = self.env["res.partner"].create({"name": "SLA Test Customer"})
        return self.env["ai.callcenter.conversation"].sudo().create({
            "partner_id": partner.id, "channel_type": "whatsapp",
        })

    def test_escalating_stamps_escalated_at(self):
        conversation = self._conversation()
        self.assertFalse(conversation.escalated_at)
        conversation.write({"state": "escalated"})
        self.assertTrue(conversation.escalated_at)
        self.assertAlmostEqual(conversation.escalated_hours_ago, 0.0, delta=0.05)

    def test_reescalating_does_not_reset_timer(self):
        conversation = self._conversation()
        conversation.write({"state": "escalated"})
        first_stamp = conversation.escalated_at
        conversation.write({"state": "escalated"})
        self.assertEqual(conversation.escalated_at, first_stamp)

    def test_returning_to_active_clears_timer(self):
        conversation = self._conversation()
        conversation.write({"state": "escalated"})
        conversation.write({"state": "active"})
        self.assertFalse(conversation.escalated_at)
        self.assertEqual(conversation.escalated_hours_ago, 0.0)

    def test_non_escalated_conversation_has_zero_hours(self):
        conversation = self._conversation()
        self.assertEqual(conversation.escalated_hours_ago, 0.0)


@tagged("post_install", "-at_install")
class TestTicketSmartButtons(TransactionCase):
    """6.9 Full Odoo chatter sidebar — smart buttons to partner SOs/invoices/other tickets."""

    def setUp(self):
        super().setUp()
        self.partner = self.env["res.partner"].create({"name": "Smart Button Customer"})
        self.stage_open = self.env["ai.callcenter.support.stage"].create({
            "name": "Open", "is_close": False,
        })

    def test_sale_order_count(self):
        if "sale.order" not in self.env:
            self.skipTest("sale module required")
        self.env["sale.order"].sudo().create({"partner_id": self.partner.id})
        ticket = self.env["ai.callcenter.support.ticket"].sudo().create({
            "name": "Test ticket", "partner_id": self.partner.id, "stage_id": self.stage_open.id,
        })
        self.assertEqual(ticket.partner_sale_order_count, 1)
        action = ticket.action_view_partner_sale_orders()
        self.assertEqual(action["domain"], [("partner_id", "=", self.partner.id)])

    def test_open_ticket_count_excludes_self_and_closed(self):
        stage_closed = self.env["ai.callcenter.support.stage"].create({
            "name": "Closed", "is_close": True,
        })
        ticket = self.env["ai.callcenter.support.ticket"].sudo().create({
            "name": "Main ticket", "partner_id": self.partner.id, "stage_id": self.stage_open.id,
        })
        self.env["ai.callcenter.support.ticket"].sudo().create({
            "name": "Other open ticket", "partner_id": self.partner.id, "stage_id": self.stage_open.id,
        })
        self.env["ai.callcenter.support.ticket"].sudo().create({
            "name": "Closed ticket", "partner_id": self.partner.id, "stage_id": stage_closed.id,
        })
        self.assertEqual(ticket.partner_open_ticket_count, 1)

    def test_no_partner_zero_counts(self):
        ticket = self.env["ai.callcenter.support.ticket"].sudo().create({
            "name": "No customer ticket", "stage_id": self.stage_open.id,
        })
        self.assertEqual(ticket.partner_sale_order_count, 0)
        self.assertEqual(ticket.partner_invoice_count, 0)
        self.assertEqual(ticket.partner_open_ticket_count, 0)
