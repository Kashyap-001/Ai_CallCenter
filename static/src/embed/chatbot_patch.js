/** @odoo-module **/

import { Chatbot } from "@im_livechat/core/common/chatbot_model";
import { Thread } from "@mail/core/common/thread_model";
import { fields } from "@mail/core/common/record";

import { _t } from "@web/core/l10n/translation";
import { patch } from "@web/core/utils/patch";

function isAiAssistantActive(thread) {
    return Boolean(thread?.ai_cc_active && !thread?.livechat_end_dt);
}

patch(Chatbot.prototype, {
    get completed() {
        if (isAiAssistantActive(this.thread)) {
            return false;
        }
        if (this.currentStep?.step_type === "forward_ai") {
            return Boolean(this.thread?.livechat_end_dt);
        }
        if (this.thread?.livechat_status === "need_help") {
            return false;
        }
        return super.completed;
    },
    async processAnswer(message) {
        if (
            isAiAssistantActive(this.thread) ||
            this.forwarded ||
            this.thread?.notEq(message.thread) ||
            !this.currentStep?.expectAnswer
        ) {
            this.isProcessingAnswer = false;
            return;
        }
        return super.processAnswer(message);
    },
    async _goToNextStep() {
        await super._goToNextStep(...arguments);
        if (this.currentStep?.step_type === "forward_ai") {
            this.forwarded = true;
            this.currentStep.isLast = false;
            this.currentStep.operatorFound = false;
        }
    },
    async _runUntilUserInputStep() {
        if (
            isAiAssistantActive(this.thread) ||
            this.currentStep?.step_type === "forward_ai"
        ) {
            if (this.currentStep?.step_type === "forward_ai") {
                this.forwarded = true;
            }
            return;
        }
        return super._runUntilUserInputStep(...arguments);
    },
});

patch(Thread.prototype, {
    setup() {
        super.setup(...arguments);
        this.ai_cc_active = fields.Attr(false);
        this.ai_cc_typewriter_enabled = fields.Attr(true);
        this.ai_cc_typewriter_ms = fields.Attr(28);
    },
    get composerDisabled() {
        if (isAiAssistantActive(this)) {
            return this.chatbot?.isProcessingAnswer || super.composerDisabled;
        }
        if (this.livechat_status === "need_help" && !this.livechat_end_dt) {
            return this.chatbot?.isProcessingAnswer || super.composerDisabled;
        }
        if (this.chatbot?.currentStep?.step_type === "forward_ai" && !this.livechat_end_dt) {
            return this.chatbot?.isProcessingAnswer || super.composerDisabled;
        }
        return super.composerDisabled;
    },
    get composerDisabledText() {
        if (isAiAssistantActive(this)) {
            return _t("Say something");
        }
        if (
            this.chatbot?.currentStep?.step_type === "forward_ai" &&
            !this.livechat_end_dt
        ) {
            return _t("Say something");
        }
        if (this.livechat_status === "need_help" && !this.livechat_end_dt) {
            return _t("Say something");
        }
        return super.composerDisabledText;
    },
    async post(body, postData, extraData = {}) {
        if (this.chatbot && !this.livechat_end_dt) {
            if (
                isAiAssistantActive(this) ||
                this.chatbot.currentStep?.step_type === "forward_ai"
            ) {
                this.chatbot.forwarded = true;
                this.chatbot.isProcessingAnswer = false;
            }
        }
        return super.post(body, postData, extraData);
    },
});
