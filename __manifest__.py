{
    "name": "AI Customer Support",
    "version": "19.0.1.0.0",
    "category": "Sales/CRM",
    "summary": "AI-powered customer representative for WhatsApp & Live Chat "
                "that answers queries and auto-generates Quotations or Support Tickets.",
    "description": """
AI Customer Support
=====================
Community edition AI agent for WhatsApp and Live Chat — no Enterprise apps required.

Features
--------
* Central AI configuration (multiple LLM providers, one active at a time; system prompt / knowledge base).
* Built-in support ticket management (teams, stages, priorities).
* Built-in WhatsApp Cloud API integration with Meta webhook.
* Every inbound customer message (WhatsApp or Live Chat) is logged into an
  AI Conversation record together with the AI's understanding of intent,
  sentiment and confidence.
* The AI can automatically:
    - Draft and send a Sales Quotation (sale.order) based on the products
      the customer is asking about.
    - Create a Support Ticket with category, priority and a written
      summary of the issue.
    - Escalate the conversation to a human agent when confidence is low,
      the customer is upset, or the request is out of scope.
* Full conversation history is kept on the partner, the quotation and the
  ticket for complete context.
* Dashboard / list views to monitor bot performance (resolution rate,
  escalation rate, generated quotes & tickets).
* Manual "Test the AI Agent" wizard for admins to try prompts before going live.
* Scheduled action to send AI-drafted follow-ups on quotations that have
  not been confirmed after N days.

Requirements
------------
* Live Chat app (im_livechat) for the Live Chat channel.
* CRM and Sales apps for quote generation.
* Meta WhatsApp Business Cloud API credentials for the WhatsApp channel.
* An API key from your LLM provider configured under AI Call Center → LLM Providers.

Data & Privacy
--------------
This module sends customer messages — and, if you enable the optional
Customer Profile Notes data source, internal partner notes — to the LLM
provider you configure, using your own API key. If you enable the WhatsApp
channel, customer messages are also sent to Meta's WhatsApp Cloud API using
your own Meta credentials. No data leaves your Odoo instance until you add
these credentials yourself under AI Call Center -> Configuration.

Note: this module talks to an external LLM API over HTTPS. Make sure
outgoing network access to your provider's API endpoint is allowed from
the Odoo server.
""",
    "author": "Kashyap Patel",
    "website": "https://github.com/Kashyap-001/Ai_CallCenter",
    "license": "LGPL-3",
    "depends": [
        "base",
        "base_setup",
        "mail",
        "im_livechat",
        "crm",
        "sale_management",
        "resource",
    ],
    "data": [
        "security/ai_security.xml",
        "security/ir.model.access.csv",
        "data/ai_callcenter_chatbot.xml",
        "data/quick_answer_data.xml",
        "data/quick_answer_migrate.xml",
        "data/data_access_data.xml",
        "data/data_access_migrate.xml",
        "data/support_data.xml",
        "data/ir_cron_data.xml",
        "data/llm_provider_migrate.xml",
        "data/whatsapp_template_migrate.xml",
        "views/failure_log_views.xml",
        "views/llm_provider_views.xml",
        "views/res_config_settings_views.xml",
        "views/ai_conversation_views.xml",
        "views/ai_queue_views.xml",
        "views/crm_lead_views.xml",
        "views/crm_stage_views.xml",
        "views/res_partner_views.xml",
        "views/automation_rule_views.xml",
        "views/webhook_views.xml",
        "views/sale_order_views.xml",
        "views/support_ticket_views.xml",
        "views/ai_test_wizard_views.xml",
        "views/im_livechat_channel_views.xml",
        "views/knowledge_document_views.xml",
        "views/knowledge_qa_import_wizard_views.xml",
        "views/data_access_views.xml",
        "views/quick_answer_views.xml",
        "views/whatsapp_template_views.xml",
        "views/menu_views.xml",
    ],
    "installable": True,
    "application": True,
    "auto_install": False,
    "post_init_hook": "post_init_hook",
    "external_dependencies": {
        "python": ["requests"],
    },
    "demo": [
        "data/ai_callcenter_demo_data.xml",
    ],
    "images": ["static/description/flow-banner.gif"],
    "assets": {
        "im_livechat.assets_embed_core": [
            "kashyap_ai_callcenter/static/src/**/*",
        ],
        "web.assets_backend": [
            "kashyap_ai_callcenter/static/src/**/*",
        ],
    },
}
