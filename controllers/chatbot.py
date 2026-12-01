# -*- coding: utf-8 -*-
from odoo.addons.im_livechat.controllers.chatbot import LivechatChatbotScriptController
from odoo.addons.mail.tools.discuss import Store
from odoo.addons.kashyap_ai_callcenter.models.log_utils import log_controller_method
from odoo.http import route
from odoo.addons.mail.tools.discuss import add_guest_to_context
from odoo.http import request


class KashyapLivechatChatbotScriptController(LivechatChatbotScriptController):
    @route("/chatbot/step/trigger", type="jsonrpc", auth="public")
    @add_guest_to_context
    @log_controller_method
    def chatbot_trigger_step(self, channel_id, chatbot_script_id=None, data_id=None):
        """Stop scripted restart after forward_ai handoff (ai_cc_active)."""
        discuss_channel = request.env["discuss.channel"].sudo().browse(channel_id).exists()
        if discuss_channel and discuss_channel.ai_cc_active:
            partner, guest = request.env["res.partner"]._get_current_persona()
            store = Store(bus_channel=partner or guest)
            store.data_id = data_id
            store.resolve_data_request()
            store.bus_send()
            return None
        return super().chatbot_trigger_step(channel_id, chatbot_script_id, data_id)
