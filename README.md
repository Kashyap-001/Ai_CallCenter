# AI Call Center — Odoo 19

[![Checks](https://github.com/Kashyap-001/Ai_CallCenter/actions/workflows/checks.yml/badge.svg)](https://github.com/Kashyap-001/Ai_CallCenter/actions/workflows/checks.yml)
[![Release](https://img.shields.io/github/v/release/Kashyap-001/Ai_CallCenter)](https://github.com/Kashyap-001/Ai_CallCenter/releases)
![Odoo 19](https://img.shields.io/badge/Odoo-19-714B67)
[![License: LGPL-3](https://img.shields.io/badge/license-LGPL--3-blue)](LICENSE)

An AI customer-service/sales representative for **WhatsApp** and **Live Chat**
that answers customer questions and can automatically create **Sales
Quotations** or **Helpdesk Tickets**.

**Docs:** [Install guide](docs/INSTALL.md) · [User and configuration guide](docs/GUIDE.md) ·
[Roadmap](docs/IMPLEMENTATION_ROADMAP.md) · [Code audits](docs/audits/)

## What's inside

```
kashyap_ai_callcenter/
├── models/
│   ├── res_config_settings.py   Settings: provider, API key, model, prompt, thresholds
│   ├── ai_conversation.py       ai.callcenter.conversation / ai.callcenter.message logs
│   ├── ai_engine.py             Core brain: builds context, calls the LLM, executes actions
│   ├── discuss_channel.py       Hooks inbound Live Chat / WhatsApp messages into the engine
│   ├── crm_lead.py              ai_conversation_id / ai_generated fields on crm.lead
│   ├── sale_order.py            ai fields + daily follow-up cron on unconfirmed AI quotes
│   └── helpdesk_ticket.py       ai fields on helpdesk.ticket
├── wizards/ai_test_wizard.py    "Test the AI Agent" backend tool for admins
├── views/                       Settings, conversation, quote/ticket/lead, menu views
├── security/                    Groups + access rights
└── data/ir_cron_data.xml        Daily quote follow-up cron
```

## Supported LLM providers

| Provider | Settings needed | Notes |
|---|---|---|
| Anthropic (Claude) | API key, model (e.g. `claude-sonnet-4-5`) | Uses the native Messages API. |
| OpenAI (GPT) | API key, model (e.g. `gpt-4.1`) | Uses `/v1/chat/completions` with forced JSON output. |
| Google (Gemini) | API key, model (e.g. `gemini-2.5-flash`) | Uses `generateContent` with `responseMimeType: application/json`. |
| Azure OpenAI | API key, Resource Endpoint, Deployment Name, API Version | Model field is not sent — Azure routes by deployment name. |
| OpenRouter | API key, model slug (e.g. `anthropic/claude-sonnet-4.5`, `openai/gpt-4.1`, `meta-llama/llama-3.3-70b-instruct`) | One API key/endpoint for many providers/models. Site URL / App Name fields are optional attribution headers OpenRouter uses for its public rankings. |
| OpenCode Zen | API key from [opencode.ai/auth](https://opencode.ai/auth), model id (e.g. `claude-sonnet-4-5`, `glm-5.2`) | Curated OpenAI-compatible gateway at `opencode.ai/zen/v1`. |
| Custom / Self-hosted | Endpoint URL, optional API key, model | Any OpenAI-compatible `/chat/completions` server: Ollama, vLLM, LM Studio, LiteLLM proxy, etc. |

Switching providers only requires changing the Settings — no code changes.
Each provider is implemented as its own method in `ai_engine.py`
(`_call_anthropic`, `_call_openai`, `_call_google`, `_call_azure_openai`,
`_call_openrouter`, `_call_custom`) if you need to add another one later;
just register it in the `dispatch` dict inside `_call_llm`.

## Requirements

- Odoo 19 **Community** — no Enterprise apps required. WhatsApp is a direct
  integration with Meta's WhatsApp Cloud API (`models/whatsapp_api.py` +
  the `/kashyap/ai_callcenter/whatsapp/webhook` controller), not Odoo's
  native Enterprise `whatsapp` app. Support tickets use this module's own
  `ai.callcenter.support.ticket`/`.team`/`.stage` models, not Odoo Helpdesk.
- Apps: `base`, `mail`, `im_livechat`, `crm`, `sale_management`.
- An LLM API key for any supported provider (see table above).
- Meta WhatsApp Business Cloud API credentials, if using the WhatsApp channel.
- Outbound HTTPS access from the Odoo server to the provider's API.

## Installation

1. Copy the `kashyap_ai_callcenter` folder into your custom addons path.
2. Update the apps list and install **AI Customer Support**.
3. Go to **Settings > AI Call Center** (or the app's own **Configuration >
   Settings** menu) and set:
   - Enable AI Call Center
   - Provider: **Anthropic (Claude)**, **OpenAI (GPT)**, **Google (Gemini)**,
     **Azure OpenAI**, or **Custom / Self-hosted** (any OpenAI-compatible
     endpoint, e.g. Ollama, vLLM, LM Studio, LiteLLM proxy)
   - API key + model for the chosen provider (Azure additionally needs the
     resource endpoint, deployment name, and API version; Custom needs the
     endpoint URL and an optional key)
   - Business knowledge / system prompt (describe your company, tone,
     policies, refund rules, etc. — this is what keeps answers on-brand
     and accurate)
   - Escalation confidence threshold
   - Whether the AI may auto-create quotations / tickets, and any
     quote value above which a human must approve before sending
   - Default Helpdesk team
   - Force-escalation keywords (e.g. "legal action", "lawyer", "fraud")
4. Configure your Live Chat channel(s) and WhatsApp Business Account as
   usual in Odoo (Settings > Live Chat / Settings > WhatsApp).
5. Use **AI Call Center > Test the AI Agent** to sanity-check responses
   before going live.

## How it works

```mermaid
flowchart TD
    A["Customer message<br/>WhatsApp or Live Chat"] --> B[("AI queue")]
    B -->|"cron, off the web request thread"| C{"Escalation<br/>keyword?"}
    C -->|yes| H["Hand off to a human agent"]
    C -->|no| D["Build the prompt<br/>system prompt, product catalog,<br/>knowledge base search, open tickets, history"]
    D --> E["LLM<br/>Claude, GPT, Gemini, Azure or self-hosted"]
    E --> F{"Confidence above<br/>your threshold?"}
    F -->|no| H
    F -->|yes| G{"Action"}
    G -->|create_quote| Q["Draft quotation<br/>+ CRM lead"]
    G -->|create_ticket| T["Support ticket"]
    G -->|escalate| X["Ask for missing details,<br/>then hand off"]
    G -->|none| R["Answer only"]
    Q --> S["Reply sent<br/>respects WhatsApp's 24-hour window"]
    T --> S
    R --> S
    X --> H
```

Step by step:

1. A customer sends a message on WhatsApp or the website Live Chat
   widget. Odoo stores this as a `discuss.channel` message either way.
2. `discuss_channel.py` intercepts every new message on a `livechat` or
   `whatsapp` channel authored by an external contact (not an internal
   user) and **enqueues** it as an `ai.callcenter.queue` record, then
   triggers the processing cron immediately (`ir.cron._trigger()`) so it
   runs right away instead of waiting for its normal interval. This keeps
   the slow external LLM API call **off the web request thread** that's
   posting the chat message — see "Asynchronous processing" below.
3. The cron (`ai.callcenter.queue._cron_process_queue`) drains pending
   jobs one at a time and, for each one, calls
   `ai.callcenter.engine.process_incoming_message`, which:
   - Finds/creates an `ai.callcenter.conversation` for that customer/channel
     and stamps `last_customer_message_at` (used for the WhatsApp session
     window check below).
   - Logs the incoming message.
   - Checks hard-coded escalation keywords first.
   - Builds a prompt containing: your system prompt, a snippet of the
     product catalog, the customer's open helpdesk tickets, and recent
     conversation history.
   - Calls the configured LLM and expects a structured JSON reply
     (message text, intent, sentiment, confidence, and an action:
     `create_quote`, `create_ticket`, `escalate`, or `none`).
   - If confidence is below your threshold, the action is forced to
     `escalate` regardless of what the model chose.
   - Executes the action: drafts a `sale.order` from matched products,
     or creates a `helpdesk.ticket` with priority/category/summary, or
     hands the conversation to a human.
   - Delivers the reply (see "WhatsApp 24-hour window" below) and logs it.
4. A daily cron (`ir_cron_ai_followup_quotes`) nudges customers about
   AI-drafted quotations that are still unconfirmed after 3 days.

### Asynchronous processing

Inbound messages no longer call the LLM inline inside `message_post`.
Instead:

- `discuss_channel.py` writes a row to `ai.callcenter.queue` (a fast DB
  insert) and calls `_trigger()` on the `ir_cron_ai_process_queue` cron,
  which asks Odoo's scheduler to run that cron as soon as possible instead
  of waiting for its normal interval.
- `ir_cron_ai_process_queue` also runs on its own every 2 minutes as a
  safety net, so nothing gets stuck if a trigger is missed.
- `_cron_process_queue` processes jobs one at a time and commits after
  each (`env.cr.commit()`), so one failing job (e.g. a provider timeout)
  never blocks or rolls back the rest of the batch. By design,
  `max_retries` defaults to **1** — any failure immediately hands off to
  a human rather than silently retrying (the cron only runs every 2
  minutes, so a retry could add minutes of delay before the customer
  gets a reply). Failed jobs are marked `failed` and surfaced in
  **AI Call Center > Message Queue**, where you can inspect the error
  and hit **Retry** manually.
- This is a lightweight, dependency-free queue built for this module. For
  very high volume, or if you already use OCA's `queue_job`, you can swap
  `_cron_process_queue`'s body for a `with_delay()` call instead.

### WhatsApp's 24-hour free-form messaging window

Meta only allows free-form (non-template) WhatsApp messages within 24
hours of the customer's last message. Outside that window, only
pre-approved template messages can be sent. This module handles that:

- `ai.callcenter.conversation.last_customer_message_at` is stamped every
  time a customer message comes in.
- Before delivering a reply on a WhatsApp conversation, `_deliver_reply`
  checks whether that timestamp is less than 24 hours old:
  - **Inside the window** → the reply is posted as a normal free-form
    message, same as Live Chat.
  - **Outside the window** → the module falls back to the
    **WhatsApp Re-engagement Template** configured in Settings — just the
    plain template *name* you pre-approved with Meta (one body variable).
    The AI's reply text is inserted into that variable and sent as a
    `template`-type message directly through the WhatsApp Cloud API
    (`ai.callcenter.whatsapp.api.send_template`), not through any Odoo
    WhatsApp app UI.
  - **Outside the window with no template configured** → the reply is
    **not sent** (Meta would reject it anyway); the conversation is
    escalated to a human and the reason is logged on the conversation.

## Notes & things to adjust before production

- **Product matching** currently does a simple `ilike` search — for a
  large catalog you'll likely want a smarter matcher (e.g. embeddings
  search or a curated product shortlist per category).
- **Sending the actual WhatsApp quote PDF** as a document message needs
  a Meta-approved document template — this module creates the quotation
  and posts a text reply; extend `whatsapp_api.py` with a
  document-template call if you want the PDF pushed automatically.
- Review data-privacy implications of sending customer messages and
  product/pricing data to a third-party LLM API.

## License

[LGPL-3](LICENSE). Built by [Kashyap Patel](https://github.com/Kashyap-001).
