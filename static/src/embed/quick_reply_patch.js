/** @odoo-module **/

import { Message } from "@mail/core/common/message";
import { Message as MessageRecord } from "@mail/core/common/message_model";
import { fields } from "@mail/core/common/record";

import { patch } from "@web/core/utils/patch";

patch(MessageRecord.prototype, {
    setup() {
        super.setup(...arguments);
        this.ai_cc_quick_replies = fields.Attr("");
    },
});

patch(Message.prototype, {
    get aiCcQuickReplies() {
        if (!this.message.ai_cc_quick_replies) {
            return [];
        }
        try {
            return JSON.parse(this.message.ai_cc_quick_replies);
        } catch {
            return [];
        }
    },

    async aiCcSendQuickReply(reply) {
        // The chips render only while this message is threadAsNewest (see the XML
        // template) - posting adds a new message to the thread, which flips that
        // reactive getter false and hides the whole chip list on its own, for both
        // this click path and the customer just typing a reply manually instead.
        return this.message.thread.post(reply.value, {}, {});
    },
});
