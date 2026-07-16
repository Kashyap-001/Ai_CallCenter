# PWays AI Call Center — Universal Live Chat Implementation Roadmap

**Goal:** Build a complete, **industry-agnostic** live chat & messaging platform for Odoo 19 Community — suitable for retail, SaaS, healthcare, education, logistics, services, B2B, B2C, etc.  
**Not** tied to insurance, banking, or any single vertical.

**Current module version:** 19.0.2.2.0  
**Last updated:** 2026-07-09

---

## Quick Answer strategy (priority feature track)

**Goal:** Give customers a **fast first reply** (under 2 seconds when possible) for common questions — without waiting for the LLM on every message. Works for **any industry**; content is configured by the business, not hardcoded.

### Three-tier response model (recommended architecture)

```
Customer message
      │
      ▼
┌─────────────────────────────────────────────────────────────┐
│ TIER 1 — Instant (< 1 sec)     No LLM, no external API    │
│  • Predefined keyword / exact / regex match               │
│  • Menu / quick-reply button selection                    │
│  • Direct Odoo lookup (order #, tracking #, ticket #)     │
│  • Cached answer for repeated identical questions         │
└─────────────────────────────────────────────────────────────┘
      │ no match
      ▼
┌─────────────────────────────────────────────────────────────┐
│ TIER 2 — Fast ack (< 2 sec)    Optional holding message     │
│  • “Thanks — checking that for you…”                        │
│  • Typing indicator (Live Chat)                           │
│  • Knowledge article snippet (local search, no LLM)       │
└─────────────────────────────────────────────────────────────┘
      │ needs reasoning
      ▼
┌─────────────────────────────────────────────────────────────┐
│ TIER 3 — Full AI (2–15 sec)   LLM + Odoo context          │
│  • Complex questions, quotes, tickets, escalation         │
└─────────────────────────────────────────────────────────────┘
```

### Quick Answer features to implement

| # | Feature | Description | Speed target |
|---|---------|-------------|--------------|
| QA.1 | **Quick Answer library** | Backend model `ai.callcenter.quick.answer`: question triggers, reply text, channel, category, sequence, active | Tier 1 |
| QA.2 | **Match modes** | `exact`, `contains`, `starts_with`, `regex`, `any_word` — per answer row | Tier 1 |
| QA.3 | **Priority & first-match-wins** | Higher sequence = checked first; stop at first hit | Tier 1 |
| QA.4 | **Customer menu (quick options)** | Welcome message lists numbered options (“1 Pricing  2 Delivery  3 Support”); reply `1` → instant answer | Tier 1 |
| QA.5 | **Quick reply buttons (Live Chat)** | Clickable chips mapped to predefined answers (where Discuss/Live Chat UI allows) | Tier 1 |
| QA.6 | **Instant ack before LLM** | Settings toggle: send short holding message immediately, then replace/append full AI reply | Tier 2 |
| QA.7 | **Typing indicator** | Show bot typing while queue + LLM run (Live Chat) | Tier 2 |
| QA.8 | **Answer cache** | Hash(normalized question + channel) → cached reply TTL (e.g. 24h); skip LLM for duplicates | Tier 1–2 |
| QA.9 | **Knowledge quick search** | Fuzzy match customer text against knowledge articles **before** LLM; return article if score > threshold | Tier 1–2 |
| QA.10 | **Direct data shortcuts (no LLM)** | Regex detect patterns → Odoo lookup → template reply: | Tier 1 |
| | | • Order number → `sale.order` state + delivery | |
| | | • Invoice number → payment status | |
| | | • Ticket # → open ticket status | |
| | | • Product SKU / barcode → price + stock (if `stock` installed) | |
| QA.11 | **Short reply mode** | Setting: “Prefer brief answers (max N chars)” injected into LLM instructions | Tier 3 |
| QA.12 | **Fallback quick answer** | If LLM fails/timeout → send configurable default (“A team member will reply shortly”) instead of silence | Tier 1 |
| QA.13 | **LLM timeout** | Hard cap (e.g. 8s); on timeout → Tier 1 fallback or escalate | Tier 2 |
| QA.14 | **Bypass LLM for categories** | Mark quick-answer categories as “never call LLM if matched” (hours, address, parking) | Tier 1 |
| QA.15 | **Multi-language quick answers** | Translatable trigger + reply per language | All locales |
| QA.16 | **Variables in replies** | Placeholders: `{company_name}`, `{partner_name}`, `{today_hours}`, `{order_state}` | Tier 1 |
| QA.17 | **Per-channel quick answer sets** | Different FAQ packs for Live Chat vs WhatsApp vs website | Multi-channel |
| QA.18 | **Analytics: quick vs AI** | Track % answered by Tier 1 / 2 / 3, avg response time per tier | Reporting |
| QA.19 | **Import starter FAQ pack** | Generic templates: Hours, Contact, Shipping, Returns, Payment — business edits text | Onboarding |
| QA.20 | **Admin “promote to quick answer”** | From conversation log: one-click create quick answer from a good AI reply | Continuous improvement |

### Suggested `ai.callcenter.quick.answer` model (draft)

| Field | Type | Purpose |
|-------|------|---------|
| `name` | Char | Internal label (e.g. “Opening hours”) |
| `trigger_type` | Selection | exact / contains / regex / menu_option / data_lookup |
| `trigger_value` | Char | Keyword, regex, menu key (`1`), or lookup type (`sale_order`) |
| `reply` | Html or Text | Message sent to customer |
| `channel_ids` | Many2many or Selection | livechat / whatsapp / all |
| `category_id` | Many2one | Grouping (Hours, Shipping, …) |
| `sequence` | Integer | Match priority |
| `skip_llm` | Boolean | If matched, never call LLM for this message |
| `active` | Boolean | Enable/disable |
| `company_id` | Many2one | Multi-company |

### Settings to add (Quick Answer block)

| Setting | Purpose |
|---------|---------|
| Enable Quick Answers | Master switch for Tier 1 |
| Send instant ack before AI | Tier 2 holding message on/off |
| Instant ack text | Configurable holding message |
| LLM timeout (seconds) | Max wait before fallback |
| Enable answer cache | Toggle + TTL hours |
| Enable direct order/ticket lookup | Toggle data shortcuts (QA.10) |
| Default fallback message | When nothing matches and LLM fails |

### Processing order in `ai_engine` (to implement)

1. Check conversation state (escalated → stop).
2. Run **Quick Answer matcher** (Tier 1).
3. If `skip_llm` and match → deliver reply, log, **return** (no API cost).
4. Optionally send **instant ack** (Tier 2).
5. Run knowledge quick search; if high confidence → deliver, return.
6. Else enqueue / call **LLM** (Tier 3).
7. On LLM success → optionally **cache** answer; deliver.
8. On LLM failure/timeout → **fallback** quick answer or escalate.

### Example quick answers (generic — any industry)

| Trigger | Instant reply |
|---------|----------------|
| `hours`, `open`, `timing` | “We're open Mon–Fri 9:00–18:00. Sat 10:00–14:00. Closed Sun.” |
| `1` (menu) | “Our pricing depends on product/service. Browse {website_url} or tell us what you need.” |
| `track`, `delivery`, `where is my order` | Lookup last open SO for partner → “Order {name} is {state}.” |
| `contact`, `phone`, `email` | “Call us at {company_phone} or email {company_email}.” |
| `human`, `agent`, `person` | Escalate + “Connecting you to a team member.” |
| `thanks`, `thank you` | “You're welcome! Anything else we can help with?” |

### Link to existing phases

| Quick Answer item | Also listed in |
|-------------------|----------------|
| QA.1–QA.5, QA.14–QA.17 | Phase 1 (predefined messages) |
| QA.9 | Phase 2 (knowledge base) |
| QA.10, QA.11 | Phase 3 (AI engine / Odoo context) |
| QA.6–QA.7 | Phase 4 (Live Chat UX) |
| QA.18 | Phase 9 (analytics) |

**Recommended:** Implement **QA.1–QA.6 + QA.12–QA.14** immediately after Phase 0 — highest impact for “quick answer to customer” with lowest cost.

---

## Design principles (all industries)

| Principle | Meaning |
|-----------|---------|
| **Configurable, not hardcoded** | Business rules, messages, categories, and workflows live in settings/models — not in Python strings. |
| **Channel-agnostic core** | Same engine for Live Chat, WhatsApp, and future channels (email, SMS, social). |
| **Human + AI hybrid** | AI handles routine queries; humans take over seamlessly when needed. |
| **Odoo-native data** | Pull context from standard Odoo apps (Sales, CRM, Stock, Helpdesk-style tickets) — no duplicate master data. |
| **Opt-in features** | Each capability (quotes, tickets, leads, appointments) toggled per deployment. |
| **Multi-company ready** | Settings, teams, knowledge, and conversations scoped by company where applicable. |

---

## What exists today (baseline)

- Live Chat hook via `discuss.channel` (`im_livechat`)
- WhatsApp inbound via Meta Cloud API webhook
- LLM providers: Anthropic, OpenAI, Google, Azure, OpenRouter, custom endpoint
- System prompt (business knowledge) in Settings
- Product catalog snippet (15 saleable products per message)
- Open support tickets snippet per customer
- Conversation history (last 12 messages)
- Auto quotation (`sale.order`), support ticket, escalation
- Message queue + cron processing
- AI conversation log, test wizard, quote follow-up cron
- Built-in support teams / stages / tickets (no Enterprise Helpdesk)

---

## Phase 0 — Stability & bug fixes (do first)

| # | Item | Why |
|---|------|-----|
| 0.1 | Fix Live Chat `message_type` filter (use `message.message_type`, not `kwargs`) | Stops spurious AI triggers on system notifications |
| 0.2 | Stop AI replies when conversation is **escalated** | Human handoff must mean human-only |
| 0.3 | WhatsApp webhook HMAC signature verification | Security |
| 0.4 | WhatsApp message deduplication (`message.id`) | Prevent duplicate replies |
| 0.5 | Phone number normalization on partner match/create | Avoid duplicate contacts |
| 0.6 | Queue row locking (`FOR UPDATE SKIP LOCKED`) | Prevent duplicate processing |
| 0.7 | Fix product catalog search domain (AND logic, not overly broad OR) | Better AI answers |
| 0.8 | Check AI enabled before enqueueing (Live Chat + WhatsApp) | Avoid useless queue jobs |
| 0.9 | Restrict menus to AI Call Center security groups | Access control |
| 0.10 | Add missing app icon (`static/description/icon.png`) | UI polish |
| 0.11 | Add explicit `base_setup` dependency | Manifest correctness |
| 0.12 | Coordinate with native Live Chat chatbot (disable double replies) | Production safety |

---

## Phase 1 — Predefined messages & knowledge (universal FAQ)

> **See also:** [Quick Answer strategy](#quick-answer-strategy-priority-feature-track) (QA.1–QA.20) — the detailed spec for fast customer replies.

| # | Feature | Description | Applies to |
|---|---------|-------------|------------|
| 1.1 | **Predefined message library** | Model: `ai.callcenter.quick.answer` — trigger (keyword / exact / regex), reply text, channel, priority, active | All industries |
| 1.2 | **Welcome message** | Auto-send on new Live Chat / WhatsApp session start | All |
| 1.3 | **Offline / away message** | When no agents online or outside business hours | All |
| 1.4 | **Closing message** | On conversation resolved | All |
| 1.5 | **Keyword → instant reply** | Skip LLM when match found (faster, cheaper, deterministic) | All |
| 1.6 | **Keyword → escalate** | Extend current escalation keywords with UI management | All |
| 1.7 | **Multi-language messages** | Translatable predefined messages (`translate=True`) | Global businesses |
| 1.8 | **Message categories** | Group FAQs: Hours, Shipping, Pricing, Returns, Technical | All |
| 1.9 | **Rich text / links in replies** | Support URLs, phone numbers, formatted text | All |
| 1.10 | **Quick reply buttons** | Suggested replies in Live Chat (where Odoo supports) | All |
| 1.11 | **Instant ack while AI thinks** | Send holding message in &lt;2s, full reply when LLM returns | All |
| 1.12 | **Answer cache** | Cache frequent Q&A to skip repeat LLM calls | All |
| 1.13 | **Direct lookup replies** | Order / ticket / product number → instant status without LLM | All |
| 1.14 | **LLM timeout + fallback message** | Never leave customer waiting in silence | All |
| 1.15 | **Promote AI reply to quick answer** | One-click from conversation log | Admins |

---

## Phase 2 — Knowledge base (beyond system prompt)

| # | Feature | Description | Applies to |
|---|---------|-------------|------------|
| 2.1 | **Structured knowledge articles** | Model: title, body, tags, channel, company — managed in backend | All |
| 2.2 | **Knowledge search before LLM** | Match customer question → inject top articles into context | All |
| 2.3 | **Website / documentation URL ingestion** | Optional: sync from `website.page` or external URLs | SaaS, eCommerce |
| 2.4 | **Attachment knowledge** | PDF/text upload for admin reference (future RAG) | Legal, technical |
| 2.5 | **Per-team knowledge** | Sales team vs support team see different article sets | B2B, enterprise |
| 2.6 | **Knowledge versioning & expiry** | Mark articles outdated; audit trail | Regulated industries |
| 2.7 | **Import/export knowledge** | CSV/Excel bulk load of FAQs | Fast onboarding |
| 2.8 | **System prompt templates** | Preset prompt packs (eCommerce, support, booking) — user picks, customizes | All (optional shortcuts, not locked-in) |

---

## Phase 3 — AI engine improvements

| # | Feature | Description | Applies to |
|---|---------|-------------|------------|
| 3.1 | **Richer Odoo context** | Inject: open SOs, delivery status, invoices, stock, partner notes | Retail, logistics |
| 3.2 | **Configurable context modules** | Settings toggles: which data sources to include per deployment | All |
| 3.3 | **Smarter product matching** | Search by `default_code`, barcode, category, attributes | Retail |
| 3.4 | **Pricelist-aware quotes** | Use customer pricelist / fiscal position on AI quotes | B2B |
| 3.5 | **CRM lead creation** | Implement `create_lead` action (fields exist, logic missing) | Sales-heavy |
| 3.6 | **Appointment / calendar booking** | Optional `calendar` integration — book meeting slots | Services, clinics |
| 3.7 | **Intent-based routing** | Route sales vs support vs billing to different teams automatically | All |
| 3.8 | **Sentiment-based escalation** | Auto-escalate on sustained negative sentiment | Support |
| 3.9 | **Confidence + cost controls** | Daily API budget cap, max tokens, fallback message | All |
| 3.10 | **JSON mode for all providers** | Reduce parse failures on OpenRouter/custom | All |
| 3.11 | **Conversation summary for agents** | Auto-generate handoff summary on escalation | All |
| 3.12 | **Custom AI persona per channel** | Different tone/prompt for WhatsApp vs website chat | All |
| 3.13 | **Bot user identity** | Dedicated bot partner; skip bot messages in hook | All |

---

## Phase 4 — Live Chat experience (Odoo `im_livechat`)

| # | Feature | Description | Applies to |
|---|---------|-------------|------------|
| 4.1 | **Per Live Chat channel config** | Enable/disable AI per `im_livechat.channel` | Multi-brand |
| 4.2 | **Business hours integration** | AI only outside hours OR always-on with handoff rules | All |
| 4.3 | **Operator notification on escalate** | Bus notification / email / activity for assigned team | All |
| 4.4 | **Agent join detection** | Pause AI when human operator joins channel | All |
| 4.5 | **Typing indicator** | Show “AI is typing…” during LLM call | UX |
| 4.6 | **Chat rating follow-up** | Post-chat CSAT + log in conversation | All |
| 4.7 | **Visitor info pre-chat form** | Name, email, department — feed into partner + context | B2B |
| 4.8 | **Geo / language detection** | Default language from browser / partner | Global |
| 4.9 | **Canned response sync** | Optional bridge to Odoo canned responses for agents | Agent efficiency |
| 4.10 | **Chatbot vs AI mode** | Mutually exclusive per channel — clear admin setting | All |

---

## Phase 5 — WhatsApp & omnichannel

| # | Feature | Description | Applies to |
|---|---------|-------------|------------|
| 5.1 | **WhatsApp enable guard on webhook** | Respect master + WhatsApp switches | All |
| 5.2 | **Media messages** | Images, documents, voice notes — store + optional AI vision | All |
| 5.3 | **WhatsApp template library** | Manage templates in Odoo (name, language, variables) | Marketing, notifications |
| 5.4 | **Proactive outbound** | Campaign / follow-up messages (with consent) | Retail, reminders |
| 5.5 | **24h window dashboard** | Show time left for free-form reply per conversation | Support |
| 5.6 | **SMS channel** | Twilio / similar webhook + send | All |
| 5.7 | **Email channel** | `mail.alias` or helpdesk-style email → AI conversation | B2B support |
| 5.8 | **Social messaging** | Facebook Messenger, Instagram DM (Meta Graph) | eCommerce |
| 5.9 | **Unified inbox** | Single conversation view across channels per partner | Omnichannel |
| 5.10 | **Channel priority rules** | Prefer WhatsApp over email for reply delivery | All |

---

## Phase 6 — Human agent workspace

| # | Feature | Description | Applies to |
|---|---------|-------------|------------|
| 6.1 | **Agent dashboard** | Open conversations, escalated queue, SLA timers | All |
| 6.2 | **Take over conversation** | One-click: escalate + assign to me + pause AI | All |
| 6.3 | **Internal notes** | Agent-only notes on conversation (not sent to customer) | All |
| 6.4 | **Suggested replies** | AI suggests 3 replies; agent picks/edits | All |
| 6.5 | **Transfer to team / agent** | Reassign escalated chat | All |
| 6.6 | **Concurrent chat limits** | Max open chats per agent | Contact centers |
| 6.7 | **Agent availability status** | Online / busy / away — affects routing | All |
| 6.8 | **Collision detection** | Warn if two agents reply same conversation | All |
| 6.9 | **Full Odoo chatter sidebar** | Partner SOs, tickets, invoices visible while chatting | All |
| 6.10 | **Mobile-friendly agent view** | Responsive form for operators on tablet/phone | Field teams |

---

## Phase 7 — Ticketing & CRM (generic support/sales)

| # | Feature | Description | Applies to |
|---|---------|-------------|------------|
| 7.1 | **Ticket categories (configurable)** | Admin-defined list — not hardcoded labels | All |
| 7.2 | **SLA policies** | First response / resolution targets by priority | Support |
| 7.3 | **Ticket ↔ conversation link** | Bi-directional smart buttons | All |
| 7.4 | **Auto-close resolved tickets** | After N days no customer reply | All |
| 7.5 | **Lead scoring from chat** | AI assigns CRM score / tags | Sales |
| 7.6 | **Opportunity stages from intent** | Map intent → CRM stage | B2B |
| 7.7 | **Quote approval workflow** | Extend current amount threshold with multi-step approval | B2B |
| 7.8 | **Link to project tasks** | `project` integration for implementation teams | Services |
| 7.9 | **Subscription / contract context** | `sale_subscription` if installed — renewal questions | SaaS |
| 7.10 | **Partner 360 view** | All AI conversations on `res.partner` form | All |

---

## Phase 8 — Automation & workflows

| # | Feature | Description | Applies to |
|---|---------|-------------|------------|
| 8.1 | **Automation rules** | If intent=X and confidence>Y → action Z | All |
| 8.2 | **Scheduled follow-ups** | Extend quote reminder to tickets, leads, idle chats | All |
| 8.3 | **Abandoned chat recovery** | Message if visitor left mid-conversation | eCommerce |
| 8.4 | **Webhook outbound** | POST conversation events to external systems | Integrations |
| 8.5 | **Server actions on escalate** | Create activity, send Slack/Teams (via generic webhook) | Enterprise IT |
| 8.6 | **Queue priority** | VIP partners, high-value customers processed first | B2B |
| 8.7 | **Retry / dead-letter queue** | UI for failed jobs with bulk retry | Ops |
| 8.8 | **Rate limiting** | Per-partner message flood protection | Security |

---

## Phase 9 — Analytics & reporting

| # | Feature | Description | Applies to |
|---|---------|-------------|------------|
| 9.1 | **Dashboard KPIs** | Resolution rate, escalation rate, avg confidence, response time | All |
| 9.2 | **Channel breakdown** | Live Chat vs WhatsApp volume | All |
| 9.3 | **Intent distribution** | Pie chart: sales / support / complaint / other | All |
| 9.4 | **AI vs human resolution** | Who closed the conversation | All |
| 9.5 | **Quote conversion** | AI quotes → confirmed orders | Sales |
| 9.6 | **CSAT trends** | From post-chat ratings | All |
| 9.7 | **LLM cost tracking** | Tokens / calls per day (if provider returns usage) | Finance |
| 9.8 | **Agent performance** | Response time, take-over count | Contact centers |
| 9.9 | **Export reports** | CSV/PDF for management | All |
| 9.10 | **Scheduled email digest** | Daily summary to managers | All |

---

## Phase 10 — Configuration & multi-tenant

| # | Feature | Description | Applies to |
|---|---------|-------------|------------|
| 10.1 | **Per-company AI settings** | `company_id` on config or `ir.config_parameter` per company | Multi-company |
| 10.2 | **Per-website Live Chat** | Different prompt + FAQs per website | Multi-brand |
| 10.3 | **Environment profiles** | Dev/staging/prod API keys | Agencies |
| 10.4 | **Feature flags** | Enable quotes / tickets / leads / WhatsApp independently | All |
| 10.5 | **Import/export settings** | Backup configuration JSON | Deployment |
| 10.6 | **Audit log** | Who changed AI settings and when | Compliance |
| 10.7 | **Role-based field masking** | Hide API keys from non-managers | Security |
| 10.8 | **Test mode** | Log only, don't send customer replies | Go-live safety |

---

## Phase 11 — Security, privacy & compliance (all industries)

| # | Feature | Description | Applies to |
|---|---------|-------------|------------|
| 11.1 | **Record rules** | Users see only their company / team conversations | Multi-tenant |
| 11.2 | **PII redaction in logs** | Mask credit cards, IDs in stored messages | Finance, health |
| 11.3 | **Data retention policy** | Auto-delete messages after N days | GDPR |
| 11.4 | **Consent capture** | “By chatting you agree…” + log timestamp | GDPR, marketing |
| 11.5 | **Opt-out / do-not-contact** | Flag partner — AI refuses marketing replies | All |
| 11.6 | **Encrypted secrets** | API keys not plain text in DB (or restrict sudo access) | Security |
| 11.7 | **IP / geo blocklist** | Block abusive webhook sources | Security |
| 11.8 | **Anonymize guest data** | GDPR erasure on partner delete | EU |

---

## Phase 12 — Developer & integration API

| # | Feature | Description | Applies to |
|---|---------|-------------|------------|
| 12.1 | **REST API: send message** | External systems trigger outbound | Integrations |
| 12.2 | **REST API: conversation status** | Poll or webhook for CRM sync | Integrations |
| 12.3 | **MCP / tool calling** | LLM calls Odoo methods safely (products, orders) | Advanced AI |
| 12.4 | **Pluggable context providers** | Python abstract model — third-party modules add data | Ecosystem |
| 12.5 | **Pluggable actions** | Register new AI actions (e.g. create event, refund) | Vertical modules |
| 12.6 | **Webhook signatures outbound** | HMAC on event payloads | Security |

---

## Optional industry extensions (separate modules — not in core)

Keep the **core module generic**. Ship vertical packs as optional add-ons:

| Add-on module | Example use | Core depends on |
|---------------|-------------|-----------------|
| `pways_ai_callcenter_retail` | Stock, click & collect, returns RMA | `stock`, `website_sale` |
| `pways_ai_callcenter_healthcare` | Appointments, patient intake disclaimers | `calendar`, custom HIPAA notes |
| `pways_ai_callcenter_logistics` | Tracking, ETA, proof of delivery | `stock`, `delivery` |
| `pways_ai_callcenter_education` | Course enrollment, fee quotes | `sale`, custom courses |
| `pways_ai_callcenter_hospitality` | Booking, room availability | `calendar`, `sale` |

**Insurance-specific logic (policy numbers, claims, underwriting) should NOT be in core** — only in a dedicated optional module if ever needed.

---

## Suggested implementation order (summary)

```
Phase 0   → Bug fixes & production stability
Phase 1   → Quick Answer engine (QA.1–QA.6, QA.12–QA.14) + welcome/offline
Phase 1b  → Menu options, cache, direct lookups (QA.4, QA.8, QA.10)
Phase 2   → Knowledge base (scalable FAQ without huge system prompt)
Phase 3  → Richer Odoo context + CRM lead + bot identity
Phase 4  → Live Chat UX (per-channel config, agent join, hours)
Phase 5  → WhatsApp hardening + media + omnichannel foundation
Phase 6  → Agent workspace (takeover, notes, dashboard)
Phase 7–9 → Ticketing SLAs, automation, analytics
Phase 10–12 → Multi-company, compliance, APIs, vertical add-ons
```

---

## Quick reference: user question → where to implement

| User need | Implement in |
|-----------|--------------|
| **“Quick answer to customer” / fast reply** | **Quick Answer strategy QA.1–QA.20** |
| “Don't wait for AI every time” | QA.1 keyword library + QA.14 skip LLM |
| “Customer types 1, 2, 3 for options” | QA.4 customer menu |
| “Say something immediately while AI loads” | QA.6 instant ack + QA.7 typing indicator |
| “Where is my order?” without AI | QA.10 direct lookup |
| “Fixed answers for hours, shipping, returns” | Phase 1 / QA.1 OR Phase 2 knowledge |
| “Welcome message when chat opens” | Phase 1.2 |
| “AI should know order status” | Phase 3.1 Odoo context |
| “Human must take over after angry customer” | Phase 0.2 + Phase 3.8 + Phase 6.2 |
| “Different bot per website” | Phase 10.2 |
| “WhatsApp images” | Phase 5.2 |
| “Manager dashboard” | Phase 9.1 |
| “GDPR delete old chats” | Phase 11.3 |
| “Hospital appointments” | Optional healthcare add-on, not core |

---

## Document maintenance

- Update this file when a phase item is **implemented** (mark done + version).
- Link each item to a GitHub issue / task ID when development starts.
- Keep `GUIDE.md` for end-user how-to; keep this file for **product & dev backlog**.
