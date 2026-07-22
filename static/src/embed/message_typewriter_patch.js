/** @odoo-module **/

import { Message } from "@mail/core/common/message";
import { Message as MessageRecord } from "@mail/core/common/message_model";
import { fields } from "@mail/core/common/record";
import { htmlToTextContentInline } from "@mail/utils/common/format";

import { onMounted, onWillDestroy, useEffect, useState } from "@odoo/owl";
import { patch } from "@web/core/utils/patch";

const MAX_AGE_MS = 20000;
const DEFAULT_MS_PER_CHAR = 28;
const MAX_TRACKED_TYPEWRITERS = 500;
const completedTypewriters = new Set();

function markTypewriterCompleted(messageId) {
    completedTypewriters.add(messageId);
    if (completedTypewriters.size > MAX_TRACKED_TYPEWRITERS) {
        // Set preserves insertion order - evict the oldest entry so this can never
        // grow unbounded over a long-lived tab/session.
        completedTypewriters.delete(completedTypewriters.values().next().value);
    }
}

patch(MessageRecord.prototype, {
    setup() {
        super.setup(...arguments);
        this.ai_cc_typewriter = fields.Attr(false);
    },
});

function shouldTypewriterMessage(message, thread) {
    if (!thread?.ai_cc_active || thread.channel_type !== "livechat") {
        return false;
    }
    if (!message.ai_cc_typewriter) {
        return false;
    }
    if (message.chatbotStep) {
        return false;
    }
    if (!thread.livechat_operator_id || !message.author_id) {
        return false;
    }
    return message.author_id.eq(thread.livechat_operator_id);
}

function isFreshMessage(message) {
    if (!message.date) {
        return true;
    }
    return Date.now() - message.date.ts < MAX_AGE_MS;
}

patch(Message.prototype, {
    setup() {
        super.setup(...arguments);
        this.aiCcTypewriterState = useState({
            text: "",
            active: false,
            done: false,
        });
        this._aiCcTypewriterTimer = null;
        onMounted(() => this._aiCcStartTypewriterIfNeeded());
        useEffect(
            () => {
                this._aiCcStartTypewriterIfNeeded();
            },
            () => [this.message.ai_cc_typewriter, this.message.id]
        );
        onWillDestroy(() => this._aiCcClearTypewriterTimer());
    },

    _aiCcClearTypewriterTimer() {
        if (this._aiCcTypewriterTimer) {
            clearInterval(this._aiCcTypewriterTimer);
            this._aiCcTypewriterTimer = null;
        }
    },

    _aiCcTypewriterEnabled() {
        return this.props.thread?.ai_cc_typewriter_enabled !== false;
    },

    _aiCcMsPerChar() {
        return this.props.thread?.ai_cc_typewriter_ms || DEFAULT_MS_PER_CHAR;
    },

    _aiCcStartTypewriterIfNeeded() {
        const message = this.message;
        const thread = this.props.thread;
        if (this.props.isTypingMessage || !this._aiCcTypewriterEnabled()) {
            return;
        }
        if (this.aiCcTypewriterState.active) {
            return;
        }
        if (!shouldTypewriterMessage(message, thread)) {
            return;
        }
        if (completedTypewriters.has(message.id)) {
            this.aiCcTypewriterState.done = true;
            return;
        }
        if (!isFreshMessage(message)) {
            markTypewriterCompleted(message.id);
            this.aiCcTypewriterState.done = true;
            return;
        }
        const fullText = htmlToTextContentInline(message.body).trim();
        if (!fullText) {
            markTypewriterCompleted(message.id);
            this.aiCcTypewriterState.done = true;
            return;
        }
        this.aiCcTypewriterState.active = true;
        this.aiCcTypewriterState.done = false;
        this.aiCcTypewriterState.text = "";
        let index = 0;
        this._aiCcTypewriterTimer = setInterval(() => {
            // AI control may have been toggled off mid-animation (human takeover) -
            // stop ticking immediately instead of only checking at start time.
            if (!shouldTypewriterMessage(message, this.props.thread)) {
                this._aiCcClearTypewriterTimer();
                this.aiCcTypewriterState.active = false;
                return;
            }
            index += 1;
            this.aiCcTypewriterState.text = fullText.slice(0, index);
            if (index >= fullText.length) {
                this._aiCcClearTypewriterTimer();
                this.aiCcTypewriterState.active = false;
                this.aiCcTypewriterState.done = true;
                markTypewriterCompleted(message.id);
            }
        }, this._aiCcMsPerChar());
    },

    get aiCcShowTypewriterText() {
        if (this.props.isTypingMessage || !this._aiCcTypewriterEnabled()) {
            return false;
        }
        if (!shouldTypewriterMessage(this.message, this.props.thread)) {
            return false;
        }
        return this.aiCcTypewriterState.active && !this.aiCcTypewriterState.done;
    },

    get aiCcTypewriterText() {
        return this.aiCcTypewriterState.text || "";
    },
});
