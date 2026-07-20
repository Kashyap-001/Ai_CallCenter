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
        if (this.message.disableAiCcQuickReplies) {
            return;
        }
        this.message.disableAiCcQuickReplies = true;
        return this.message.thread.post(reply.value, {}, {});
    },
});
