# Kashyap AI Call Center — User & Configuration Guide

**Module:** `kashyap_ai_callcenter`  
**Odoo version:** 19.0 (Community-compatible)  
**Purpose:** AI-powered customer agent for **Live Chat** and **WhatsApp** that answers questions and can automatically create **sales quotations**, **support tickets**, and **CRM leads**.

---

## Table of Contents

1. [What this module does](#1-what-this-module-does)
2. [Requirements](#2-requirements)
3. [Installation & demo data](#3-installation--demo-data)
4. [User roles & access](#4-user-roles--access)
5. [Initial configuration](#5-initial-configuration)
6. [Support teams & ticket pipeline](#6-support-teams--ticket-pipeline)
7. [How the AI processes a message](#7-how-the-ai-processes-a-message)
8. [Live Chat setup](#8-live-chat-setup)
9. [WhatsApp setup (Meta Cloud API)](#9-whatsapp-setup-meta-cloud-api)
10. [Using the backend menus](#10-using-the-backend-menus)
11. [Testing before going live](#11-testing-before-going-live)
12. [Automated jobs (cron)](#12-automated-jobs-cron)
13. [Demo data walkthrough](#13-demo-data-walkthrough)
14. [Troubleshooting](#14-troubleshooting)

---

## 1. What this module does

When a customer sends a message via **Live Chat** or **WhatsApp**, the module:

1. Queues the message (so the web request is not blocked by the LLM API call).
2. Sends context to your configured AI provider (product catalog, open tickets, conversation history).
3. Receives a structured JSON response with:
   - A natural-language **reply**
   - **Intent** (sales, support, complaint, etc.)
   - **Confidence** score
   - Recommended **action** (none, create quote, create ticket, escalate)
4. Optionally creates:
   - A **draft sales quotation** (`sale.order`)
   - A **support ticket** (`ai.callcenter.support.ticket`)
5. Delivers the reply back to the customer on the same channel.
6. Logs everything in **AI Conversations** for staff review.

```
Customer message (Live Chat / WhatsApp)
        │
        ▼
  Message Queue  ──►  AI Engine (LLM API)
        │                    │
        │                    ├── Reply to customer
        │                    ├── Create quotation
        │                    └── Create support ticket
        ▼
  AI Conversation log (full transcript)
```

---

## 2. Requirements

### Odoo apps (installed automatically as dependencies)

| App | Why |
|-----|-----|
| **Live Chat** (`im_livechat`) | Web chat channel integration |
| **CRM** (`crm`) | Optional AI-generated leads |
| **Sales** (`sale_management`) | AI-generated quotations |

### External services

| Service | Required for |
|---------|----------------|
| **LLM API key** | Anthropic, OpenAI, Google Gemini, Azure OpenAI, OpenRouter, or a self-hosted OpenAI-compatible endpoint |
| **Meta WhatsApp Business Cloud API** | WhatsApp channel only |
| **Outbound HTTPS** | Odoo server must reach your LLM and Meta API endpoints |

> This module uses a **built-in support ticket system** — no Enterprise Helpdesk app is required.

---

## 3. Installation & demo data

### Install the module

```bash
/home/odoo/claude_dev/odoo19/odoo-bin -d YOUR_DB \
  --addons-path=/path/to/odoo19/addons,/path/to/custom \
  -i kashyap_ai_callcenter --stop-after-init
```

Or from Odoo: **Apps → search "Kashyap AI Call Center" → Install**.

### Load demo data (recommended for learning)

Install **with demo data enabled**, or load demo from Apps after install.

Demo includes:
- 4 sample customers
- 4 conversations (active, escalated, resolved)
- Message transcripts
- 1 AI quotation, 1 AI ticket, 1 CRM lead
- 3 queue jobs (pending, done, failed)

Demo keeps **AI disabled** so you can explore lists and records without calling external APIs.

---

## 4. User roles & access

Configure under **Settings → Users → [User] → AI Call Center**.

| Group | Can do |
|-------|--------|
| **User: view conversations** | View conversations, queue, tickets, quotations; use operational menus |
| **Manager: configure AI agent** | Everything above + Settings, support teams, API keys |

Managers also get access to **Configuration → Support Teams**.

---

## 5. Initial configuration

Go to **Settings → AI Call Center** (or **AI Call Center → Configuration → Settings**).

### Step 1 — Enable the agent

| Setting | What to do |
|---------|------------|
| **Enable AI Call Center** | Turn ON when ready for live processing |

Leave OFF while testing with demo data or the test wizard only.

### Step 2 — Choose AI provider

| Setting | Description |
|---------|-------------|
| **AI Provider** | Anthropic, OpenAI, Google, Azure OpenAI, OpenRouter, or Custom |
| **API Key** | Your provider API key |
| **Model** | e.g. `claude-sonnet-4-5`, `gpt-4.1`, `gemini-2.5-flash` |

**Provider-specific fields:**

| Provider | Extra fields |
|----------|--------------|
| Azure OpenAI | Resource Endpoint, Deployment Name, API Version |
| OpenRouter | Optional Site URL and App Name |
| Custom / Self-hosted | Endpoint URL (e.g. `http://localhost:11434/v1/chat/completions`) |

### Step 3 — Business knowledge (system prompt)

Write your **Business Knowledge / System Prompt**:

- Company name and what you sell
- Opening hours, shipping policy, return policy
- Tone of voice (friendly, formal, etc.)
- Rules the AI must follow

Example:

```
You are the customer service agent for Acme Pet Supplies.
We sell pet food, grooming products, and accessories.
Opening hours: Mon–Sat 9 AM – 6 PM.
Always be friendly and concise. Never promise discounts unless listed in the catalog.
```

### Step 4 — Escalation & automation

| Setting | Default | Purpose |
|---------|---------|---------|
| **Escalation Confidence Threshold** | 0.55 | Below this, conversation is escalated to a human |
| **Allow AI to auto-create Quotations** | ON | AI can draft `sale.order` records |
| **Allow AI to auto-create Support Tickets** | ON | AI can create support tickets |
| **Require human approval above amount** | 0 | Quotes above this untaxed total stay in draft for review |
| **Default Support Team** | Customer Support | Team assigned to AI-created tickets |
| **Force-Escalation Keywords** | cancel my account, lawyer, fraud… | Always hand off to human, regardless of confidence |

### Step 5 — WhatsApp (optional)

See [Section 9](#9-whatsapp-setup-meta-cloud-api).

---

## 6. Support teams & ticket pipeline

Go to **AI Call Center → Configuration → Support Teams**.

On install, a default team **Customer Support** is created with stages:

| Stage | Meaning |
|-------|---------|
| New | Just created |
| In Progress | Agent working on it |
| Waiting on Customer | Folded in kanban when idle |
| Solved | Closed — resolved |
| Cancelled | Closed — cancelled |

You can:
- Add more teams (e.g. Billing, Technical)
- Assign **team members**
- Customize **stages** per team

AI-created tickets appear under **Support Tickets** and **AI Tickets**, with an **AI Created** ribbon.

---

## 7. How the AI processes a message

### Message flow

```
1. Customer sends message (Live Chat or WhatsApp webhook)
2. Message added to ai.callcenter.queue (state: Pending)
3. Cron runs (every 2 minutes, or triggered immediately)
4. AI engine builds context:
   - System prompt
   - Product catalog snippet (saleable products)
   - Customer's open support tickets
   - Recent conversation history (last 12 messages)
5. LLM returns JSON with reply, intent, confidence, action
6. Engine executes action:
   - create_quote  → draft sale.order
   - create_ticket → ai.callcenter.support.ticket
   - escalate      → state = Escalated, notify customer
7. Reply sent back on same channel
8. Queue job marked Done
```

### Conversation states

| State | Meaning |
|-------|---------|
| **AI Handling** | Bot is actively managing the conversation |
| **Escalated to Human** | Low confidence, keyword match, or API failure |
| **Resolved** | Conversation closed (manually or after successful handling) |

### AI actions on quotations

- AI matches products from your **saleable product catalog** by name.
- Creates a **draft quotation** linked to the conversation.
- If total exceeds **approval limit**, quote stays in draft for human review.
- View under **AI Call Center → AI Quotations**.

### AI actions on tickets

- Creates ticket with subject, category, priority, and HTML description.
- Links to the originating conversation.
- View under **AI Call Center → AI Tickets** or **Support Tickets**.

---

## 8. Live Chat setup

### Prerequisites

1. Install and configure **Live Chat** (`im_livechat`) in Odoo.
2. Create at least one **Live Chat Channel** with operators.
3. Embed the chat widget on your website.

### How this module hooks in

The module extends `discuss.channel`. When a customer posts a message on a **livechat** channel:

- Internal user messages are ignored (agents typing).
- Customer and anonymous guest messages are queued for the AI.
- The AI reply is posted back into the same chat channel.

### No extra configuration needed

Once **Enable AI Call Center** is ON and your API key is set, Live Chat messages are processed automatically.

### Manual escalation

Open **AI Call Center → Conversations**, select a conversation, click **Escalate to Human**. The customer receives a message that an agent will join shortly.

---

## 9. WhatsApp setup (Meta Cloud API)

### Settings fields

In **Settings → AI Call Center → WhatsApp**:

| Field | Description |
|-------|-------------|
| **Enable WhatsApp Channel** | Turn ON for WhatsApp processing |
| **WhatsApp API URL** | Default: `https://graph.facebook.com/v21.0` |
| **Phone Number ID** | From Meta Developer Console |
| **Access Token** | Permanent token from Meta |
| **Webhook Verify Token** | A secret string you choose — must match Meta app config |
| **Re-engagement Template Name** | Meta-approved template for messages after the 24-hour window |

### Webhook URL

Register this URL in your Meta WhatsApp app:

```
https://YOUR_ODOO_DOMAIN/kashyap/ai_callcenter/whatsapp/webhook
```

**Verify token:** must match **WhatsApp Webhook Verify Token** in Odoo settings.

### What happens on inbound WhatsApp

1. Meta sends POST to the webhook.
2. Module finds or creates `res.partner` by phone number.
3. Message queued with `channel_type = whatsapp`.
4. AI processes and replies via Meta Cloud API.

### 24-hour messaging window

WhatsApp allows free-form replies only within **24 hours** of the customer's last message.

- Inside window → normal text reply sent.
- Outside window → module uses your **re-engagement template** (must be pre-approved in Meta).
- If no template configured → conversation is escalated and reply is logged but not delivered.

Ensure customer partners have a **mobile** or **phone** number for delivery.

---

## 10. Using the backend menus

Open **AI Call Center** from the main app menu.

| Menu | Purpose |
|------|---------|
| **Conversations** | All AI-handled chats — filter by Active / Escalated / Resolved |
| **Message Queue** | Pending, processing, done, and failed inbound messages |
| **AI Quotations** | Sales orders with `Drafted by AI Agent` flag |
| **AI Tickets** | Support tickets created by the AI |
| **Support Tickets** | Full ticket kanban/list for your support team |
| **Test the AI Agent** | Safe sandbox to test prompts without creating records |
| **Configuration → Support Teams** | Manage teams and pipeline stages (managers only) |
| **Configuration → Settings** | API keys, prompts, thresholds |

### Conversation form

| Tab | Content |
|-----|---------|
| **Conversation Log** | Full transcript — customer, AI, and human messages |
| **Generated Records** | Linked quotations, tickets, CRM leads |
| **Summary** | AI-generated conversation summary |

**Header buttons:**
- **Mark Resolved** — close the conversation
- **Escalate to Human** — hand off to an agent

### Message queue

| State | Meaning |
|-------|---------|
| Pending | Waiting for AI processing |
| Processing | Currently being sent to LLM |
| Done | Successfully processed |
| Failed | API error after max retries — click **Retry** |

### Sale orders & CRM

AI-linked records show on:
- **Sale Order** form — "AI Drafted" ribbon + conversation link
- **CRM Lead** form — conversation link when AI-created

---

## 11. Testing before going live

### Option A — Demo data (no API key needed)

1. Install module with demo data.
2. Browse **Conversations**, **Message Queue**, **AI Quotations**, **AI Tickets**.
3. Review sample transcripts and understand the workflow.

### Option B — Test the AI Agent wizard

1. Go to **AI Call Center → Test the AI Agent**.
2. Optionally select a customer (includes their open tickets in context).
3. Type a sample message, e.g.:
   ```
   Hi, I'd like a quote for 2 wireless headsets please.
   ```
4. Click **Ask the AI**.
5. Review reply, detected intent, and confidence.

> The wizard does **not** create conversations or send real messages — it only calls the LLM.

### Option C — Live test with API key

1. Configure API key in Settings.
2. Enable AI Call Center.
3. Send a test message via Live Chat widget or WhatsApp.
4. Watch **Message Queue** → should move to Done.
5. Check **Conversations** for the transcript and any created records.

### Recommended test scenarios

| Scenario | Expected outcome |
|----------|------------------|
| "How much is [product name]?" | Sales intent, possible quotation |
| "My order hasn't arrived" | Support intent, possible ticket |
| "I want to speak to a manager" / keyword match | Escalation |
| Nonsense or off-topic question | Low confidence → escalation |

---

## 12. Automated jobs (cron)

| Cron | Interval | Action |
|------|----------|--------|
| **Process incoming message queue** | Every 2 minutes | Drains pending queue jobs; also triggered immediately on new messages |
| **Follow up on unconfirmed AI quotations** | Daily | Sends reminder on AI quotes still in draft/sent after 3 days |

Both run automatically. Ensure **Scheduled Actions** are active under **Settings → Technical → Automation → Scheduled Actions**.

---

## 13. Demo data walkthrough

After loading demo data, explore these records:

| Record | Where to find | What it demonstrates |
|--------|---------------|----------------------|
| Sarah Chen | Conversations → Active | WhatsApp sales inquiry → AI quote |
| Marcus Webb | Conversations → Escalated | Billing complaint → ticket + escalation |
| Elena Rossi | Conversations → Resolved | Simple FAQ answered |
| James Okonkwo | Conversations → Active | Order status inquiry |
| Failed queue job | Message Queue | Simulated API failure + Retry button |
| DEMO Wireless Bluetooth Headset | Products | Catalog item used in demo quote |

Demo customers use emails ending in `@demo-ai-cc.example`.

---

## 14. Troubleshooting

### AI not responding to messages

| Check | Fix |
|-------|-----|
| **Enable AI Call Center** is OFF | Turn ON in Settings |
| No API key | Add key in Settings |
| Queue stuck in Pending | Check cron is active; run manually or wait 2 min |
| Queue shows Failed | Open job, read error message; fix API key/network; click Retry |

### Live Chat not triggering AI

| Check | Fix |
|-------|-----|
| Message from agent, not customer | Only customer/guest messages are processed |
| Channel is not livechat type | Only `channel_type = livechat` channels are hooked |
| AI disabled | Enable in Settings |

### WhatsApp not working

| Check | Fix |
|-------|-----|
| Webhook not verified | Match verify token in Meta app and Odoo settings |
| WhatsApp channel disabled | Enable in Settings |
| Partner has no phone | Add mobile number on contact |
| 24h window expired | Configure re-engagement template in Meta + Odoo |

### Quotations not created

| Check | Fix |
|-------|-----|
| Auto-create quotations OFF | Enable in Settings |
| No matching products | Add saleable products to catalog |
| Customer didn't clearly ask for a quote | AI only quotes on clear sales intent |

### Escalation happening too often

- Lower **Escalation Confidence Threshold** (e.g. 0.40).
- Improve **system prompt** with more business context.
- Remove overly broad **force-escalation keywords**.

### Escalation happening too rarely

- Raise threshold (e.g. 0.70).
- Add more escalation keywords.

### Server cannot reach LLM API

- Ensure outbound HTTPS is allowed from Odoo server.
- For self-hosted: check endpoint URL and firewall.
- Check Odoo server logs for `AI Call Center: LLM call failed`.

---

## Quick start checklist

- [ ] Install `kashyap_ai_callcenter` (+ demo data optional)
- [ ] Assign user to **Manager: configure AI agent**
- [ ] Settings → enable AI, add API key and model
- [ ] Write system prompt with business rules
- [ ] Set default support team
- [ ] Add saleable products to catalog
- [ ] Configure Live Chat channel on website
- [ ] (Optional) Configure WhatsApp webhook in Meta
- [ ] Run **Test the AI Agent** wizard
- [ ] Send a real test message and verify Conversation + Queue

---

## Field tooltips

Hover any field in forms — every model field includes a `help` tooltip explaining its purpose. Settings fields also have inline help text under each option.

---

*Kashyap AI Call Center — Odoo 19 Community edition. No Enterprise Helpdesk or native WhatsApp app required.*
