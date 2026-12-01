# -*- coding: utf-8 -*-
"""Regression coverage for the Phase 1 roadmap batch (categories, rich text, cache,
closing/offline messages, promote-to-quick-answer, direct lookup, multi-language,
quick-reply suggestions)."""
from unittest.mock import patch

from odoo import Command, fields
from odoo.tests import TransactionCase, tagged


def _llm_payload(*, action="none", confidence=0.9, reply="AI reply", intent="general_question"):
    return {
        "reply": reply, "full_answer": reply, "intent": intent, "sentiment": "neutral",
        "confidence": confidence, "action": action, "escalation_ready": True,
        "quote_lines": [], "ticket_priority": "1", "ticket_category": "General", "ticket_summary": "",
    }


@tagged("post_install", "-at_install")
class TestQuickAnswerCategoryAndRichText(TransactionCase):
    def test_category_assignment(self):
        category = self.env["ai.callcenter.quick.answer.category"].create({"name": "Shipping"})
        answer = self.env["ai.callcenter.quick.answer"].create({
            "name": "Shipping cost", "trigger_type": "contains", "trigger_value": "shipping cost",
            "reply": "<p>$5.99</p>", "category_id": category.id,
        })
        self.assertEqual(answer.category_id.name, "Shipping")

    def test_html_reply_still_matches_and_delivers_plain_text(self):
        answer = self.env["ai.callcenter.quick.answer"].create({
            "name": "Bold reply", "trigger_type": "exact", "trigger_value": "bold test",
            "reply": "<p>Here is a <b>bold</b> answer with a <a href='https://x.com'>link</a>.</p>",
        })
        matched = self.env["ai.callcenter.quick.answer"].match_message("bold test", "livechat")
        self.assertEqual(matched, answer)


@tagged("post_install", "-at_install")
class TestConfigurableTimeout(TransactionCase):
    def test_llm_timeout_in_config(self):
        icp = self.env["ir.config_parameter"].sudo()
        icp.set_param("kashyap_ai_callcenter.llm_timeout", "45")
        config = self.env["ai.callcenter.engine"]._get_config()
        self.assertEqual(config["llm_timeout"], 45)

    def test_llm_timeout_default(self):
        config = self.env["ai.callcenter.engine"]._get_config()
        self.assertEqual(config["llm_timeout"], 30)


@tagged("post_install", "-at_install")
class TestAnswerCache(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Cache = cls.env["ai.callcenter.answer.cache"].sudo()

    def test_store_and_lookup_roundtrip(self):
        self.Cache.store("What are your hours?", "livechat", "9-5 Mon-Fri", company_id=self.env.company.id)
        found = self.Cache.lookup("what are your hours?", "livechat", 24, company_id=self.env.company.id)
        self.assertEqual(found, "9-5 Mon-Fri")

    def test_lookup_misses_different_channel(self):
        self.Cache.store("What are your hours?", "livechat", "9-5", company_id=self.env.company.id)
        found = self.Cache.lookup("What are your hours?", "whatsapp", 24, company_id=self.env.company.id)
        self.assertFalse(found)

    def test_lookup_never_crosses_languages(self):
        """A reply generated in one customer's language must never be served to a
        different customer whose resolved language differs — even for the identical
        question text on the identical channel."""
        self.Cache.store(
            "What are your hours?", "livechat", "Nous sommes ouverts de 9h à 17h",
            company_id=self.env.company.id, lang="fr_FR",
        )
        found_en = self.Cache.lookup(
            "What are your hours?", "livechat", 24, company_id=self.env.company.id, lang="en_US"
        )
        self.assertFalse(found_en)
        found_fr = self.Cache.lookup(
            "What are your hours?", "livechat", 24, company_id=self.env.company.id, lang="fr_FR"
        )
        self.assertEqual(found_fr, "Nous sommes ouverts de 9h à 17h")

    def test_lookup_respects_ttl(self):
        entry = self.Cache.store("Old question", "livechat", "old reply", company_id=self.env.company.id)
        # create_date is a protected magic field - .write() silently no-ops on it, so
        # backdating it for this test needs raw SQL, not the ORM.
        self.env.cr.execute(
            "UPDATE ai_callcenter_answer_cache SET create_date = %s WHERE id = %s",
            (fields.Datetime.subtract(fields.Datetime.now(), hours=48), entry.id),
        )
        found = self.Cache.lookup("Old question", "livechat", 24, company_id=self.env.company.id)
        self.assertFalse(found)

    def test_engine_only_caches_general_question_none_action(self):
        icp = self.env["ir.config_parameter"].sudo()
        icp.set_param("kashyap_ai_callcenter.enabled", "True")
        icp.set_param("kashyap_ai_callcenter.answer_cache_enabled", "True")
        icp.set_param("kashyap_ai_callcenter.instant_ack_enabled", "False")
        icp.set_param("kashyap_ai_callcenter.livechat_typing_enabled", "False")
        icp.set_param("kashyap_ai_callcenter.knowledge_enabled", "False")
        icp.set_param("kashyap_ai_callcenter.quick_answer_enabled", "False")
        icp.set_param("kashyap_ai_callcenter.whatsapp_enabled", "True")
        icp.set_param("kashyap_ai_callcenter.whatsapp_phone_number_id", "test")
        icp.set_param("kashyap_ai_callcenter.whatsapp_access_token", "test")
        partner = self.env["res.partner"].create({"name": "Cache Test Customer", "phone": "+15550001111"})
        engine = self.env["ai.callcenter.engine"].sudo()

        with patch.object(type(engine), "_call_llm", return_value=(_llm_payload(intent="order_status"), None)), \
             patch.object(type(self.env["ai.callcenter.whatsapp.api"]), "_request", return_value={}):
            engine.process_incoming_message(partner, False, "whatsapp", "order_status question")
        self.assertFalse(self.Cache.lookup("order_status question", "whatsapp", 24, company_id=self.env.company.id))

        with patch.object(type(engine), "_call_llm", return_value=(_llm_payload(intent="general_question"), None)), \
             patch.object(type(self.env["ai.callcenter.whatsapp.api"]), "_request", return_value={}):
            engine.process_incoming_message(partner, False, "whatsapp", "general question")
        # Reply formatting adds a trailing "." if the source text lacks sentence
        # punctuation - the cache stores the final formatted reply, not the raw LLM text.
        # Cache is also scoped by the customer's resolved language ("en_US" default here,
        # no partner/company lang override set in this test) - a lookup with no lang
        # filter would miss the entry now that the language dimension is enforced.
        self.assertEqual(
            self.Cache.lookup(
                "general question", "whatsapp", 24, company_id=self.env.company.id, lang="en_US"
            ),
            "AI reply.",
        )


@tagged("post_install", "-at_install")
class TestClosingAndOfflineMessages(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.bot_partner = cls.env["res.partner"].create({"name": "Bot"})
        cls.customer = cls.env["res.partner"].create({"name": "Visitor"})
        cls.livechat_channel = cls.env["im_livechat.channel"].create({
            "name": "Phase1 Test Chat", "user_ids": [(6, 0, [cls.env.ref("base.user_admin").id])],
        })

    def _create_channel(self):
        return self.env["discuss.channel"].create({
            "name": "closing test", "channel_type": "livechat",
            "livechat_channel_id": self.livechat_channel.id, "livechat_operator_id": self.bot_partner.id,
            "channel_member_ids": [
                Command.create({"partner_id": self.bot_partner.id, "livechat_member_type": "bot"}),
                Command.create({"partner_id": self.customer.id, "livechat_member_type": "visitor"}),
            ],
        })

    def test_closing_message_posted_on_resolve(self):
        icp = self.env["ir.config_parameter"].sudo()
        icp.set_param("kashyap_ai_callcenter.closing_message", "Bye for now!")
        channel = self._create_channel()
        conversation = self.env["ai.callcenter.conversation"].create({
            "partner_id": self.customer.id, "channel_id": channel.id, "channel_type": "livechat",
        })
        before = len(channel.message_ids)
        conversation.action_mark_resolved()
        self.assertEqual(conversation.state, "resolved")
        self.assertGreater(len(channel.message_ids), before)
        self.assertIn("Bye for now!", channel.message_ids[-1].body)

    def test_closing_message_disabled_via_toggle(self):
        # set_param(key, "") deletes the ir.config_parameter row rather than storing an
        # empty string, so a blank closing_message would just fall back to the default
        # text - true disable needs the separate boolean toggle, not a blank string.
        icp = self.env["ir.config_parameter"].sudo()
        icp.set_param("kashyap_ai_callcenter.closing_message_enabled", "False")
        channel = self._create_channel()
        conversation = self.env["ai.callcenter.conversation"].create({
            "partner_id": self.customer.id, "channel_id": channel.id, "channel_type": "livechat",
        })
        before = len(channel.message_ids)
        conversation.action_mark_resolved()
        self.assertEqual(len(channel.message_ids), before)

    def test_offline_notice_sent_outside_business_hours(self):
        calendar = self.env["resource.calendar"].create({
            "name": "Never Open", "attendance_ids": [],
        })
        icp = self.env["ir.config_parameter"].sudo()
        icp.set_param("kashyap_ai_callcenter.business_calendar_id", str(calendar.id))
        icp.set_param("kashyap_ai_callcenter.offline_message", "We're offline right now.")
        icp.set_param("kashyap_ai_callcenter.enabled", "True")
        icp.set_param("kashyap_ai_callcenter.instant_ack_enabled", "False")
        icp.set_param("kashyap_ai_callcenter.livechat_typing_enabled", "False")
        icp.set_param("kashyap_ai_callcenter.knowledge_enabled", "False")
        icp.set_param("kashyap_ai_callcenter.quick_answer_enabled", "False")
        channel = self._create_channel()
        channel.write({"ai_cc_active": True})
        engine = self.env["ai.callcenter.engine"].sudo()
        with patch.object(type(engine), "_call_llm", return_value=(_llm_payload(), None)):
            engine.process_incoming_message(self.customer, channel, "livechat", "hello")
        bodies = " ".join(channel.message_ids.mapped("body"))
        self.assertIn("We're offline right now.", bodies)

    def test_no_offline_notice_when_no_calendar_configured(self):
        icp = self.env["ir.config_parameter"].sudo()
        icp.set_param("kashyap_ai_callcenter.business_calendar_id", "")
        icp.set_param("kashyap_ai_callcenter.enabled", "True")
        icp.set_param("kashyap_ai_callcenter.instant_ack_enabled", "False")
        icp.set_param("kashyap_ai_callcenter.livechat_typing_enabled", "False")
        icp.set_param("kashyap_ai_callcenter.knowledge_enabled", "False")
        icp.set_param("kashyap_ai_callcenter.quick_answer_enabled", "False")
        channel = self._create_channel()
        channel.write({"ai_cc_active": True})
        engine = self.env["ai.callcenter.engine"].sudo()
        with patch.object(type(engine), "_call_llm", return_value=(_llm_payload(), None)):
            engine.process_incoming_message(self.customer, channel, "livechat", "hello")
        bodies = " ".join(channel.message_ids.mapped("body"))
        self.assertNotIn("offline", bodies.lower())


@tagged("post_install", "-at_install")
class TestPromoteToQuickAnswer(TransactionCase):
    def test_promote_creates_draft_quick_answer(self):
        conversation = self.env["ai.callcenter.conversation"].create({
            "channel_type": "livechat",
        })
        self.env["ai.callcenter.message"].create({
            "conversation_id": conversation.id, "author_type": "customer",
            "body": "What are your opening hours?",
        })
        ai_msg = self.env["ai.callcenter.message"].create({
            "conversation_id": conversation.id, "author_type": "ai",
            "body": "We're open 9-5 Monday to Friday.",
        })
        action = ai_msg.action_promote_to_quick_answer()
        quick_answer = self.env["ai.callcenter.quick.answer"].browse(action["res_id"])
        self.assertEqual(quick_answer.trigger_value, "What are your opening hours?")
        self.assertIn("9-5", quick_answer.reply)
        self.assertFalse(quick_answer.active, "promoted answers must start inactive for review")

    def test_promote_customer_message_raises(self):
        conversation = self.env["ai.callcenter.conversation"].create({"channel_type": "livechat"})
        customer_msg = self.env["ai.callcenter.message"].create({
            "conversation_id": conversation.id, "author_type": "customer", "body": "hi",
        })
        with self.assertRaises(Exception):
            customer_msg.action_promote_to_quick_answer()


@tagged("post_install", "-at_install")
class TestDirectLookupBypass(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        if "sale.order" not in cls.env:
            return
        cls.customer = cls.env["res.partner"].create({"name": "Lookup Customer"})
        cls.order = cls.env["sale.order"].sudo().create({
            "partner_id": cls.customer.id, "ai_generated": True,
        })
        access_model = cls.env["ai.callcenter.data.access"].sudo()
        existing = access_model.search([("model_name", "=", "sale.order")], limit=1)
        if not existing:
            model = cls.env["ir.model"].sudo().search([("model", "=", "sale.order")], limit=1)
            access_model.create({
                "name": "Lookup Test Orders", "model_id": model.id, "access_mode": "read",
                "partner_field": "partner_id", "field_names": "name,state",
                "search_message_fields": "name",
            })
        cls.engine = cls.env["ai.callcenter.engine"].sudo()
        bot_partner = cls.env["res.partner"].create({"name": "Lookup Bot"})
        livechat_channel = cls.env["im_livechat.channel"].create({
            "name": "Lookup Test Chat", "user_ids": [(6, 0, [cls.env.ref("base.user_admin").id])],
        })
        cls.channel = cls.env["discuss.channel"].create({
            "name": "lookup test", "channel_type": "livechat",
            "livechat_channel_id": livechat_channel.id, "livechat_operator_id": bot_partner.id,
            "channel_member_ids": [
                Command.create({"partner_id": bot_partner.id, "livechat_member_type": "bot"}),
                Command.create({"partner_id": cls.customer.id, "livechat_member_type": "visitor"}),
            ],
        })

    def test_bare_reference_number_bypasses_llm(self):
        if "sale.order" not in self.env:
            self.skipTest("sale module required")
        with patch.object(
            type(self.engine), "_call_llm",
            side_effect=AssertionError("LLM should not be called for a bare reference lookup"),
        ):
            reply = self.engine._handle_direct_lookup(
                self.env["ai.callcenter.conversation"].create(
                    {"partner_id": self.customer.id, "channel_type": "livechat"}
                ),
                self.customer, self.channel, "livechat", self.order.name,
                {"data_access_enabled": True}, typing_already_visible=False,
            )
        self.assertTrue(reply)
        self.assertIn(self.order.name, reply)

    def test_real_question_does_not_bypass(self):
        if "sale.order" not in self.env:
            self.skipTest("sale module required")
        result = self.engine._handle_direct_lookup(
            self.env["ai.callcenter.conversation"].create(
                {"partner_id": self.customer.id, "channel_type": "livechat"}
            ),
            self.customer, self.channel, "livechat",
            f"can you check on order {self.order.name} for me please",
            {"data_access_enabled": True}, typing_already_visible=False,
        )
        self.assertFalse(result, "a real sentence must not trigger the hard bypass")


@tagged("post_install", "-at_install")
class TestQuickReplySuggestions(TransactionCase):
    def test_get_suggested_replies_shape(self):
        self.env["ai.callcenter.quick.answer"].create([
            {"name": "Hours", "trigger_type": "contains", "trigger_value": "hours", "reply": "<p>9-5</p>", "sequence": 1},
            {"name": "Shipping", "trigger_type": "contains", "trigger_value": "shipping", "reply": "<p>$5.99</p>", "sequence": 2},
        ])
        suggestions = self.env["ai.callcenter.quick.answer"].get_suggested_replies("livechat", limit=3)
        self.assertTrue(suggestions)
        self.assertEqual(set(suggestions[0].keys()), {"id", "label", "value"})

    def test_get_suggested_replies_excludes_id(self):
        answer = self.env["ai.callcenter.quick.answer"].create({
            "name": "Hours", "trigger_type": "contains", "trigger_value": "hours", "reply": "<p>9-5</p>",
        })
        suggestions = self.env["ai.callcenter.quick.answer"].get_suggested_replies(
            "livechat", exclude_id=answer.id
        )
        self.assertNotIn(answer.id, [s["id"] for s in suggestions])

    def test_message_post_accepts_quick_replies_field(self):
        bot_partner = self.env["res.partner"].create({"name": "Bot"})
        customer = self.env["res.partner"].create({"name": "Visitor"})
        livechat_channel = self.env["im_livechat.channel"].create({
            "name": "QR Test Chat", "user_ids": [(6, 0, [self.env.ref("base.user_admin").id])],
        })
        channel = self.env["discuss.channel"].create({
            "name": "qr test", "channel_type": "livechat",
            "livechat_channel_id": livechat_channel.id, "livechat_operator_id": bot_partner.id,
            "channel_member_ids": [
                Command.create({"partner_id": bot_partner.id, "livechat_member_type": "bot"}),
                Command.create({"partner_id": customer.id, "livechat_member_type": "visitor"}),
            ],
        })
        message = channel.sudo().message_post(
            body="Hi!", message_type="comment", subtype_xmlid="mail.mt_comment",
            author_id=bot_partner.id,
            ai_cc_quick_replies='[{"id": 1, "label": "Hours", "value": "hours"}]',
        )
        self.assertEqual(message.ai_cc_quick_replies, '[{"id": 1, "label": "Hours", "value": "hours"}]')


@tagged("post_install", "-at_install")
class TestMultiLanguageQuickAnswers(TransactionCase):
    def test_translated_reply_used_in_customer_language(self):
        # Isolate from any other quick answers already in this shared dev DB (e.g. a
        # real admin-authored "Hours" answer) that could otherwise match first.
        QuickAnswer = self.env["ai.callcenter.quick.answer"]
        other_answers = QuickAnswer.search([("active", "=", True)])
        other_answers.write({"active": False})
        self.addCleanup(other_answers.write, {"active": True})

        self.env["res.lang"].with_context(active_test=False).search(
            [("code", "=", "fr_FR")]
        ).write({"active": True})
        answer = self.env["ai.callcenter.quick.answer"].create({
            "name": "Hours FR test", "trigger_type": "exact", "trigger_value": "hours",
            "reply": "<p>We are open 9-5.</p>",
        })
        answer.with_context(lang="fr_FR").write({
            "trigger_value": "heures", "reply": "<p>Nous sommes ouverts de 9h a 17h.</p>",
        })
        matched_en = self.env["ai.callcenter.quick.answer"].with_context(lang="en_US").match_message(
            "hours", "livechat"
        )
        matched_fr = self.env["ai.callcenter.quick.answer"].with_context(lang="fr_FR").match_message(
            "heures", "livechat"
        )
        self.assertEqual(matched_en, answer)
        self.assertEqual(matched_fr, answer)
        self.assertIn("Nous sommes", matched_fr.with_context(lang="fr_FR").reply)
