# Kashyap AI Call Center — Universal Live Chat Implementation Roadmap

**Goal:** Build a complete, **industry-agnostic** live chat & messaging platform for Odoo 19 Community — suitable for retail, SaaS, healthcare, education, logistics, services, B2B, B2C, etc.  
**Not** tied to insurance, banking, or any single vertical.

**Current module version:** 19.0.1.0.0 (reset 2026-07-22 for the first real release — was 19.0.2.31.0
after many incremental dev bumps)  
**Last updated:** 2026-07-20 (Phase 8 batch — see below)

---

## Reconciliation status (2026-07-16, Phase 2+3+4+5+6+7+8 items updated 2026-07-20)

Every item below was checked against the actual code, not assumed from this doc's prior (2026-07-09, never-updated) state. Legend: ✅ DONE · 🟡 PARTIAL · ⬜ MISSING.

**Totals: 85 DONE / 12 PARTIAL / 51 MISSING of 148 tracked items, updated 2026-07-20.
Phase 0 (12/12), Phase 1 (15/15), Phase 2 (6/8, 2 missing by deliberate design), Phase 3 (12/13, only 3.6
deferred), Phase 4 (9/10, only 4.7 deferred), Phase 5 (3/10 contained items), Phase 6 (5/10 contained
items), Phase 7 (5/10 contained items), and Phase 8 (8/8 — the full phase, no items needed deferring)
are now resolved to the extent this session covered.**

Biggest confirmed gaps: **Phase 9 (Analytics) is 100% missing** — zero graph/pivot views anywhere in the module. **Phase 11 (Security/compliance) is 100% missing** — no row-level `ir.rule` records, no PII redaction, no encrypted secrets, no data retention. **Phase 6 (Agent workspace)** is almost entirely missing — no dashboard, no takeover action, no SLA timers. Biggest pleasant surprise: **Phase 12.3 (MCP/tool-calling)** is done and *more* capable than the roadmap envisioned — real agentic tool-calling for 6 of 7 LLM providers, not a stub.

---

## V1 / V2 scope decision (2026-07-22)

**V1 (this shipped version) is considered feature-complete for core operation.** Confirmed live
(not just from this doc) on 2026-07-22: module installs cleanly, all 8 `AI Call Center:` crons active
with `failure_count=0`, message queue has zero stuck/failed jobs, zero entries in
`ai_callcenter_failure_log`, git tree clean. Everything in the core message→AI→action→delivery path
(Phases 0, 1, 3, 4, 8) is done. Remaining 51 MISSING / 12 PARTIAL items across Phases 5 (7 items),
6 (4 items), 7 (4 items), 9, 10, 11, 12 are **deliberately deferred to V2** — additional channels,
agent-workspace polish, analytics, multi-tenant config, security hardening, and a public API, not gaps
in the bot's core ability to answer customers, quote, ticket, and escalate correctly.

**Two items re-verified live 2026-07-22 and flagged as V2 priority** (found while answering "is this
module production-safe" — real, not theoretical):
- **11.6 Encrypted secrets** — confirmed the live `kashyap_ai_callcenter.api_key` value is stored as
  plaintext in `ir_config_parameter`, and `llm.provider.api_key` is a plain `Char` field. Anyone with
  DB/backup access gets the real LLM API key and WhatsApp access token in the clear.
- **11.1 Record rules** — confirmed zero `ir.rule` rows exist for any `ai.callcenter.*` model
  (`SELECT count(*) FROM ir_rule ... = 0`). Any user in `group_ai_callcenter_user`/`_manager` can see
  every team's conversations/tickets; the 2026-07-16 menu-security fix only gates which menus show, not
  which records are visible once inside them.

Both were already tracked in Phase 11 below before this date — this note just confirms they're real
(not stale) and marks them as the two items to tackle FIRST when V2 work starts, ahead of the rest of
Phase 11/9/10/12, since they're cheap relative to their exposure (a `ir.rule` record + moving the API
key to env-var/`ir.config_parameter` encryption rather than a plain field).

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
│  • "Thanks — checking that for you…"                        │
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

| # | Status | Feature | Description | Speed target |
|---|---|---------|-------------|--------------|
| QA.1 | ✅ DONE — `models/quick_answer.py` full model | **Quick Answer library** | Backend model `ai.callcenter.quick.answer`: question triggers, reply text, channel, category, sequence, active | Tier 1 |
| QA.2 | ✅ DONE — `quick_answer.py:_matches()` | **Match modes** | `exact`, `contains`, `starts_with`, `regex`, `any_word` — per answer row | Tier 1 |
| QA.3 | ✅ DONE — `match_message()`, `order="sequence asc, id asc"` | **Priority & first-match-wins** | Higher sequence = checked first; stop at first hit | Tier 1 |
| QA.4 | ✅ DONE — `trigger_type="menu_option"` + `find_option_match` | **Customer menu (quick options)** | Welcome message lists numbered options; reply `1` → instant answer | Tier 1 |
| QA.5 | ✅ DONE (2026-07-16) — `quick_reply_patch.js`/`.xml`, chips shown after AI/quick-answer replies | **Quick reply buttons (Live Chat)** | Clickable chips mapped to predefined answers | Tier 1 |
| QA.6 | ✅ DONE — `instant_ack_enabled`/`_text`, `ai_engine.py:147` | **Instant ack before LLM** | Settings toggle: send short holding message immediately | Tier 2 |
| QA.7 | ✅ DONE — `livechat_typing_enabled`, `_set_livechat_typing()` | **Typing indicator** | Show bot typing while queue + LLM run | Tier 2 |
| QA.8 | ✅ DONE (2026-07-16) — `ai.callcenter.answer.cache`, hash+channel+TTL, general-question-only | **Answer cache** | Hash(question+channel) → cached reply TTL | Tier 1–2 |
| QA.9 | ✅ DONE — `_handle_knowledge_direct_answer`, pre-LLM | **Knowledge quick search** | Fuzzy match against knowledge articles before LLM | Tier 1–2 |
| QA.10 | ✅ DONE (2026-07-16) — narrow hard bypass for bare reference numbers, `_handle_direct_lookup` | **Direct data shortcuts (no LLM)** | Order/invoice/ticket/SKU number → instant status | Tier 1 |
| QA.11 | ✅ DONE — `reply_max_chars` setting | **Short reply mode** | Cap max reply length | Tier 3 |
| QA.12 | ✅ DONE — `failure_handoff_message` + `_handle_processing_failure` | **Fallback quick answer** | LLM fails/timeout → configurable default | Tier 1 |
| QA.13 | ✅ DONE (2026-07-16) — `ai_cc_llm_timeout` setting, wired into all 7 provider call sites | **LLM timeout** | Hard cap; on timeout → fallback/escalate | Tier 2 |
| QA.14 | ⬜ MISSING — no category concept exists at all (only per-answer `skip_llm` bool) | **Bypass LLM for categories** | Mark categories "never call LLM if matched" | Tier 1 |
| QA.15 | ✅ DONE (2026-07-16) — `translate=True` on `trigger_value`/`reply` | **Multi-language quick answers** | Translatable trigger + reply per language | All locales |
| QA.16 | ⬜ MISSING — no placeholder substitution found | **Variables in replies** | `{company_name}`, `{partner_name}`, etc. | Tier 1 |
| QA.17 | ✅ DONE — `channel_scope` field (all/livechat/whatsapp) | **Per-channel quick answer sets** | Different FAQ packs per channel | Multi-channel |
| QA.18 | 🟡 PARTIAL — `action_taken` logged per message, no dashboard aggregating it | **Analytics: quick vs AI** | Track % answered per tier | Reporting |
| QA.19 | ✅ DONE (adjacent) — `templates/knowledge_base_template.md` + FAQ template exist, but feed the knowledge base, not `quick_answer` directly | **Import starter FAQ pack** | Generic templates: Hours, Contact, Shipping, Returns | Onboarding |
| QA.20 | ✅ DONE (2026-07-16) — `action_promote_to_quick_answer()`, creates an inactive draft for review | **Admin "promote to quick answer"** | One-click from conversation log | Continuous improvement |

### Suggested `ai.callcenter.quick.answer` model (draft — for reference, largely matches what's built)

| Field | Type | Purpose |
|-------|------|---------|
| `name` | Char | Internal label (e.g. "Opening hours") |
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
| `hours`, `open`, `timing` | "We're open Mon–Fri 9:00–18:00. Sat 10:00–14:00. Closed Sun." |
| `1` (menu) | "Our pricing depends on product/service. Browse {website_url} or tell us what you need." |
| `track`, `delivery`, `where is my order` | Lookup last open SO for partner → "Order {name} is {state}." |
| `contact`, `phone`, `email` | "Call us at {company_phone} or email {company_email}." |
| `human`, `agent`, `person` | Escalate + "Connecting you to a team member." |
| `thanks`, `thank you` | "You're welcome! Anything else we can help with?" |

### Link to existing phases

| Quick Answer item | Also listed in |
|-------------------|----------------|
| QA.1–QA.5, QA.14–QA.17 | Phase 1 (predefined messages) |
| QA.9 | Phase 2 (knowledge base) |
| QA.10, QA.11 | Phase 3 (AI engine / Odoo context) |
| QA.6–QA.7 | Phase 4 (Live Chat UX) |
| QA.18 | Phase 9 (analytics) |

**Recommended next real target:** the still-missing QA.8 (answer cache), QA.14 (category-level LLM bypass), and QA.16 (reply variables) are the cheapest remaining wins in this track — QA.1–QA.7/9/11/12/17 are already shipped.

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

## What exists today (baseline — verified 2026-07-16)

- Live Chat hook via `discuss.channel` (`im_livechat`)
- WhatsApp inbound via Meta Cloud API webhook (no HMAC verification, no dedup — see 0.3/0.4)
- LLM providers: Anthropic, OpenAI, Google, Azure, OpenRouter, OpenCode, custom endpoint — 6 of 7 have agentic tool-calling (Gemini doesn't)
- System prompt (business knowledge) in Settings, plus downloadable prompt/knowledge templates
- Knowledge base: keyword scoring + native Postgres full-text search (added 2026-07-16) + optional embeddings (off by default, needs separate API key) + optional LLM-as-judge reranking (off by default) — markdown-only ingestion, PDF/DOCX support deliberately removed
- Generic data-access bridge (`ai.callcenter.data.access`) letting the LLM read/create through any whitelisted Odoo model, plus a `search_customer_data` tool for on-demand lookups
- Product catalog snippet (token-matched, not just first 15 products)
- Open support tickets snippet per customer
- Conversation history (last 12 messages)
- Auto quotation (`sale.order`), this module's own support ticket/team/stage system (not Enterprise Helpdesk), escalation
- Message queue + cron processing (`max_retries=1` by design — fail-fast, immediate human handoff, not a bug)
- AI conversation log, test wizard (real LLM calls, no record creation), quote follow-up cron
- Zero REST API beyond the WhatsApp inbound webhook; zero analytics/dashboard views; zero row-level security rules (`ir.rule`)

---

## Phase 0 — Stability & bug fixes (do first)

| # | Status | Item | Why |
|---|---|------|-----|
| 0.1 | ✅ DONE — `discuss_channel.py:275-278` | Fix Live Chat `message_type` filter | Stops spurious AI triggers on system notifications |
| 0.2 | ✅ DONE — `ai_engine.py:50-59` | Stop AI replies when conversation is **escalated** | Human handoff must mean human-only |
| 0.3 | ✅ DONE (2026-07-16) — `X-Hub-Signature-256` verified via HMAC-SHA256, new `ai_cc_whatsapp_app_secret` setting | WhatsApp webhook HMAC signature verification | Security |
| 0.4 | ✅ DONE (2026-07-16) — `ai.callcenter.queue.whatsapp_message_id` dedups by wamid | WhatsApp message deduplication | Prevent duplicate replies |
| 0.5 | ✅ DONE — `_find_or_create_partner` uses `_api_phone()` | Phone number normalization | Avoid duplicate contacts |
| 0.6 | ✅ DONE (2026-07-16) — new `_claim_pending_jobs` uses `SELECT ... FOR UPDATE SKIP LOCKED`, verified live with a real second DB connection | Queue row locking (`FOR UPDATE SKIP LOCKED`) | Prevent duplicate processing |
| 0.7 | ✅ DONE — AND-logic fix confirmed still correct | Fix product catalog search domain | Better AI answers |
| 0.8 | ✅ DONE (2026-07-16) — WhatsApp webhook now checks `enabled`+`whatsapp_enabled` before enqueueing, matching the Live Chat path | Check AI enabled before enqueueing | Avoid useless queue jobs |
| 0.9 | ✅ DONE (2026-07-16) — functional menus gated to `group_ai_callcenter_user`, Test Wizard/Configuration to `group_ai_callcenter_manager` | Restrict menus to AI Call Center security groups | Access control |
| 0.10 | ✅ DONE (2026-07-16) — `static/description/icon.png` added (PIL-generated chat-bubble + AI spark), confirmed served over HTTP | Add missing app icon | UI polish |
| 0.11 | ✅ DONE (2026-07-16) — `base_setup` added to `__manifest__.py depends`, confirmed registered in `ir_module_module_dependency` | Add explicit `base_setup` dependency | Manifest correctness |
| 0.12 | ✅ DONE — `_kashyap_ai_should_handle_livechat` checks `chatbot_current_step_id`/`step_type` | Coordinate with native Live Chat chatbot | Production safety |

---

## Phase 1 — Predefined messages & knowledge (universal FAQ)

> **See also:** [Quick Answer strategy](#quick-answer-strategy-priority-feature-track) (QA.1–QA.20) — the detailed spec for fast customer replies.

| # | Status | Feature | Description | Applies to |
|---|---|---------|-------------|------------|
| 1.1 | ✅ DONE (=QA.1) | **Predefined message library** | `ai.callcenter.quick.answer` | All industries |
| 1.2 | ✅ DONE — `data/ai_callcenter_chatbot.xml`, `livechat_mode` setting | **Welcome message** | Auto-send on new session start | All |
| 1.3 | ✅ DONE (2026-07-16) — `resource.calendar`-based business hours, one-time offline notice on new conversations | **Offline / away message** | When no agents online or outside hours | All |
| 1.4 | ✅ DONE (2026-07-16) — sent on `action_mark_resolved()`, toggle + text, WhatsApp 24h-window aware | **Closing message** | On conversation resolved | All |
| 1.5 | ✅ DONE (=QA.1/2) | **Keyword → instant reply** | Skip LLM when match found | All |
| 1.6 | ✅ DONE — `escalation_keywords` + `frustration_keywords`, `ai_engine.py:71,84` | **Keyword → escalate** | Extend escalation keywords with UI mgmt | All |
| 1.7 | ✅ DONE (2026-07-16) — `translate=True` on trigger/reply, matched with the resolved customer language context | **Multi-language messages** | Translatable predefined messages | Global businesses |
| 1.8 | ✅ DONE (2026-07-16) — new `ai.callcenter.quick.answer.category` model + `category_id` field | **Message categories** | Group FAQs: Hours, Shipping, Pricing, Returns | All |
| 1.9 | ✅ DONE (2026-07-16) — `reply` is now `Html`, admin gets rich-text editor; customer still gets plain text (existing `html2plaintext` pipeline) | **Rich text / links in replies** | Support URLs, phone numbers, formatting | All |
| 1.10 | ✅ DONE (2026-07-16) — new `ai_cc_quick_replies` field + OWL patch renders clickable chips after a reply, posts `trigger_value` on click | **Quick reply buttons** | Suggested replies in Live Chat | All |
| 1.11 | ✅ DONE (=QA.6) | **Instant ack while AI thinks** | Holding message in <2s | All |
| 1.12 | ✅ DONE (2026-07-16) — new `ai.callcenter.answer.cache` model, only caches `intent=general_question`+`action=none` replies (never customer-specific data) | **Answer cache** | Cache frequent Q&A | All |
| 1.13 | ✅ DONE (2026-07-16) — narrow hard bypass: only fires when the ENTIRE message is a bare reference number, real sentences still go through the LLM | **Direct lookup replies** | Order/ticket/product number → instant status | All |
| 1.14 | ✅ DONE (2026-07-16) — new `ai_cc_llm_timeout` setting, wired into all 7 provider call sites | **LLM timeout + fallback message** | Never leave customer waiting in silence | All |
| 1.15 | ✅ DONE (2026-07-16) — `action_promote_to_quick_answer()` button on the message log, creates an inactive draft for review | **Promote AI reply to quick answer** | One-click from conversation log | Admins |

---

## Phase 2 — Knowledge base (beyond system prompt)

| # | Status | Feature | Description | Applies to |
|---|---|---------|-------------|------------|
| 2.1 | ✅ DONE — `knowledge_document.py` + `knowledge_tag.py` + `tag_ids` m2m | **Structured knowledge articles** | Title, body, tags, channel, company | All |
| 2.2 | ✅ DONE — `ai_engine_prompt.py:_build_knowledge_snippet` calls `search_relevant` pre-LLM | **Knowledge search before LLM** | Match question → inject top articles | All |
| 2.3 | ⬜ MISSING (by design, 2026-07-20) — conflicts with the markdown-only ingestion decision (HTML parsing deliberately deleted 2026-07-14); user confirmed skip over reversing that decision | **Website / documentation URL ingestion** | Sync from `website.page` or external URLs | SaaS, eCommerce |
| 2.4 | ⬜ MISSING (by design, 2026-07-14) — PDF/DOCX/HTML/RTF extraction deliberately deleted, markdown-only | **Attachment knowledge** | PDF/text upload (future RAG) | Legal, technical |
| 2.5 | ✅ DONE (2026-07-20) — `team_id` m2o on `knowledge.document`, filtered in `_availability_domain` across every search entry point incl. the raw-SQL FTS path | **Per-team knowledge** | Sales vs support see different article sets | B2B, enterprise |
| 2.6 | ✅ DONE (2026-07-20) — `expiry_date`/`version` fields on `knowledge.document`, expired docs auto-excluded from every search path | **Knowledge versioning & expiry** | Mark articles outdated; audit trail | Regulated industries |
| 2.7 | ✅ DONE (2026-07-20) — `wizards/knowledge_qa_import_wizard.py`: paste/upload CSV → generates the existing Q&A markdown format → existing pipeline processes it. Export already covered by Odoo's native list-view export, no code needed | **Import/export knowledge** | CSV/Excel bulk load of FAQs | Fast onboarding |
| 2.8 | ✅ DONE (2026-07-20) — `ai_cc_prompt_template_choice` Selection + "Apply Preset" button in Settings, 3 canned prompts (generic/retail/support) | **System prompt templates** | Preset prompt packs — user picks, customizes | All |

---

## Phase 3 — AI engine improvements

| # | Status | Feature | Description | Applies to |
|---|---|---------|-------------|------------|
| 3.1 | ✅ DONE — `data_access.py` generic bridge + catalog/ticket snippets | **Richer Odoo context** | Open SOs, delivery, invoices, stock, partner notes | Retail, logistics |
| 3.2 | ✅ DONE — per-`data.access` config toggles + `ai_cc_*_enabled` settings | **Configurable context modules** | Which data sources per deployment | All |
| 3.3 | ✅ DONE (2026-07-20) — `_build_catalog_snippet` now also matches `default_code`/`barcode` per token, not just `name`. Attribute matching (variant attributes) not done — narrower scope, no reported need | **Smarter product matching** | Search by code, barcode, category, attributes | Retail |
| 3.4 | ✅ DONE (2026-07-20) — verified empirically, no code needed: `sale.order.pricelist_id`/`fiscal_position_id`/`order_line.price_unit` are all Odoo-core computed fields keyed off `partner_id`, so `_create_quote` already applies the customer's pricelist/fiscal position for free. Prior "MISSING" tag was stale/unverified. Locked in with a regression test | **Pricelist-aware quotes** | Use customer pricelist / fiscal position | B2B |
| 3.5 | ✅ DONE (2026-07-20) — new `data_access_create_lead` default config (`data/data_access_data.xml`), mirrors the existing ticket one. `create_lead` is fully generic already — zero engine code needed, the action dispatch was already generic | **CRM lead creation** | Implement `create_lead` action | Sales-heavy |
| 3.6 | ⬜ MISSING (deferred 2026-07-20) — bigger, more vertical-specific than the rest of Phase 3 (availability/timezone logic); user chose to defer to a dedicated future session rather than build alongside the rest of this phase | **Appointment / calendar booking** | Optional `calendar` integration | Services, clinics |
| 3.7 | ✅ DONE (2026-07-20) — `ai.callcenter.support.team.intent_keys` (comma-separated), `resolve_team_for_intent()` routes by the LLM's detected intent when a team opts in, else falls back to the single fixed `support_team_id` (backward compatible) | **Intent-based routing** | Route sales/support/billing automatically | All |
| 3.8 | ✅ DONE (2026-07-20) — `ai.callcenter.message.sentiment` now stored per AI turn (was conversation-level only); `ai_cc_sustained_negative_turns` setting force-escalates after N consecutive negative turns, separate from the existing single-message keyword check | **Sentiment-based escalation** | Auto-escalate on sustained negative sentiment | Support |
| 3.9 | ✅ DONE (2026-07-20) — `ai_cc_daily_api_call_limit` setting, atomic per-day counter (`ir_config_parameter` `INSERT ... ON CONFLICT`, self-resets via date-keyed key), skips the LLM call and hands off to a human once exceeded | **Confidence + cost controls** | Budget cap, max tokens, fallback | All |
| 3.10 | ✅ DONE (for OpenAI-compatible providers) — `response_format: json_object` in the shared helper covering OpenAI/Azure/OpenRouter/OpenCode/custom | **JSON mode for all providers** | Reduce parse failures | All |
| 3.11 | ✅ DONE (2026-07-20) — `ai_cc_handoff_summary_enabled` setting (default off — costs one extra LLM call per escalation), `conversation.handoff_summary` populated via the existing structured-JSON `_call_llm` plumbing, shown to agents on the conversation form | **Conversation summary for agents** | Auto-generate handoff summary | All |
| 3.12 | ✅ DONE (2026-07-20) — `ai_cc_livechat_persona`/`ai_cc_whatsapp_persona` optional Settings fields, appended to the system prompt based on `channel_type` | **Custom AI persona per channel** | Different tone for WhatsApp vs website | All |
| 3.13 | ✅ DONE (2026-07-20) — `ai_cc_bot_partner_id` optional setting; new `channel._kashyap_ai_author_partner()` helper used at every message-posting call site (was hardcoded to `livechat_operator_id` in ~7 places), falls back to today's behavior when unset. Verified no self-loop bug exists today (Odoo enforces `livechat_operator_id` NOT NULL at the DB level for livechat channels) before scoping this down from a full identity-system rebuild | **Bot user identity** | Dedicated bot partner; skip bot messages | All |

---

## Phase 4 — Live Chat experience (Odoo `im_livechat`)

| # | Status | Feature | Description | Applies to |
|---|---|---------|-------------|------------|
| 4.1 | ✅ DONE (2026-07-20) — new `im_livechat.channel.ai_cc_enabled` boolean (default True), checked in `_kashyap_ai_should_handle_livechat()` alongside the global toggle — lets a specific widget opt out while AI stays on globally | **Per Live Chat channel config** | Enable/disable AI per channel | Multi-brand |
| 4.2 | ✅ DONE — `resource.calendar` integration existed since Phase 1 (2026-07-16, offline-message feature), roadmap tag was stale/never verified. 2026-07-20 added the other real half: `ai_cc_business_hours_ai_disabled` fully disables the AI outside hours (hands off to a human) instead of just showing a notice | **Business hours integration** | AI outside hours OR always-on with handoff | All |
| 4.3 | ✅ DONE — `_kashyap_handoff_to_human_agent` → native `_forward_human_operator()` | **Operator notification on escalate** | Bus notification for assigned team | All |
| 4.4 | ✅ DONE — `_kashyap_has_human_operator()` | **Agent join detection** | Pause AI when human operator joins | All |
| 4.5 | ✅ DONE — `_kashyap_ai_set_typing` | **Typing indicator** | Show "AI is typing…" during LLM call | UX |
| 4.6 | ✅ DONE (2026-07-20) — new `rating.rating` create override (`models/rating_rating.py`) bridges Odoo's native post-chat CSAT widget to `ai.callcenter.conversation.csat_rating` | **Chat rating follow-up** | Post-chat CSAT + log | All |
| 4.7 | ⬜ MISSING (deferred 2026-07-20) — needs real frontend/OWL work on the pre-chat form widget, can't be visually verified without a browser; user chose to defer to a session where the dev server can be clicked through live | **Visitor info pre-chat form** | Name, email, department → context | B2B |
| 4.8 | ✅ DONE (2026-07-20) — `_resolve_company_language` now prefers the customer's own `res.partner.lang` when known (WhatsApp customers, identified portal customers), falls back to company/user default unchanged. Anonymous Live Chat guest browser-language detection (`mail.guest.lang`) not wired in — would need threading `channel` through `_get_config()` too, cut as a deliberate scope narrowing | **Geo / language detection** | Default language from browser/partner | Global |
| 4.9 | ✅ DONE (2026-07-20) — `ai.callcenter.quick.answer.action_sync_canned_responses()` bridges `mail.canned.response` (Discuss's native canned responses) into quick answers, idempotent re-sync via a `canned_response_id` link field, triggered from Configuration menu | **Canned response sync** | Bridge to Odoo canned responses | Agent efficiency |
| 4.10 | ✅ DONE — `livechat_mode` + `ai_cc_active` | **Chatbot vs AI mode** | Mutually exclusive per channel | All |

---

## Phase 5 — WhatsApp & omnichannel

| # | Status | Feature | Description | Applies to |
|---|---|---------|-------------|------------|
| 5.1 | ✅ DONE — fixed 2026-07-16 (Phase 0 item 0.8, `controllers/whatsapp_webhook.py:_ai_whatsapp_enabled()` checks both `enabled` and `whatsapp_enabled` before any webhook work happens). Roadmap tag was stale/never updated after that fix — third stale tag caught this session (see 3.4, 4.2) | **WhatsApp enable guard on webhook** | Respect master + WhatsApp switches | All |
| 5.2 | ⬜ MISSING (deferred 2026-07-20) — webhook explicitly skips any non-text message. Real scope: download+store media, decide how the AI handles non-text; user scoped Phase 5 to the 3 contained items only | **Media messages** | Images, documents, voice notes | All |
| 5.3 | ✅ DONE (2026-07-20) — new `ai.callcenter.whatsapp.template` model (name, language, variable count, one reengagement-default flag), the old single field kept as a one-time migration source only (`data/whatsapp_template_migrate.xml`) | **WhatsApp template library** | Manage templates (name, language, variables) | Marketing |
| 5.4 | ⬜ MISSING (deferred 2026-07-20) — full campaign/consent subsystem, its own project; user chose to scope Phase 5 down to the 3 contained items only | **Proactive outbound** | Campaign / follow-up messages | Retail, reminders |
| 5.5 | ✅ DONE (2026-07-20) — new `ai.callcenter.conversation.whatsapp_window_hours_left` computed field (non-stored, always fresh), shown in list/form views. Filtering by exact hour thresholds would need `store=True` + a recompute cron — cut as over-scope for what was asked (display, not filtering) | **24h window dashboard** | Show time left per conversation | Support |
| 5.6 | ⬜ MISSING (deferred 2026-07-20) — brand-new channel/subsystem, its own project | **SMS channel** | Twilio / similar | All |
| 5.7 | ⬜ MISSING (deferred 2026-07-20) — brand-new channel/subsystem, its own project | **Email channel** | `mail.alias` or helpdesk-style → AI conversation | B2B support |
| 5.8 | ⬜ MISSING (deferred 2026-07-20) — brand-new channel/subsystem, its own project | **Social messaging** | Facebook Messenger, Instagram DM | eCommerce |
| 5.9 | 🟡 PARTIAL (deferred 2026-07-20) — `channel_type` exists on `ai.callcenter.conversation`, but livechat and WhatsApp get **separate** conversation records per partner, not one merged thread. Real fix is an invasive data-model change (merging conversation history across channels), scoped out of this pass | **Unified inbox** | Single conversation view across channels | Omnichannel |
| 5.10 | ⬜ MISSING (blocked) — not independently actionable until 5.7 (Email) exists, since there's no second channel to prioritize against yet | **Channel priority rules** | Prefer WhatsApp over email for delivery | All |

---

## Phase 6 — Human agent workspace

| # | Status | Feature | Description | Applies to |
|---|---|---------|-------------|------------|
| 6.1 | ✅ DONE (2026-07-20) — new `escalated_at`/`escalated_hours_ago` SLA-timer fields (stamped on first escalation via a `write()` override, cleared on return to active so re-escalation gets a fresh clock, never reset by redundant re-escalate calls) + a kanban "Escalated Queue" dashboard grouped by agent | **Agent dashboard** | Open conversations, escalated queue, SLA timers | All |
| 6.2 | ✅ DONE (2026-07-20) — new `action_take_over()`: escalates (if not already) + assigns `user_id` to the current user in one click. AI pausing was already inherent to `state == 'escalated'`, no extra code needed there | **Take over conversation** | Escalate + assign to me + pause AI | All |
| 6.3 | ✅ DONE (2026-07-20) — new `internal_notes` Text field. Full `mail.thread` chatter was attempted but reverted: `ai.callcenter.conversation` already has its own `message_ids` (the AI log, `ai.callcenter.message`) which silently shadows `mail.thread`'s own `message_ids` with no load error — confirmed via `odoo-bin shell` field inspection before it could break the `<chatter/>` widget. A plain field is what was actually needed anyway | **Internal notes** | Agent-only notes, not sent to customer | All |
| 6.4 | ⬜ MISSING (deferred 2026-07-20) — user chose the 4 contained items only for this pass | **Suggested replies** | AI suggests 3 replies; agent picks/edits | All |
| 6.5 | 🟡 PARTIAL (deferred 2026-07-20) — unchanged; plain field editing already works, a dedicated wizard adds little over what's there | **Transfer to team / agent** | Reassign escalated chat | All |
| 6.6 | ⬜ MISSING (deferred 2026-07-20) — no stated urgent need, speculative without a concrete capacity-planning ask | **Concurrent chat limits** | Max open chats per agent | Contact centers |
| 6.7 | ✅ DONE — verified 2026-07-20: `res.users.im_status`/`manual_im_status` (online/away/busy/offline) already exists natively in Odoo core (used throughout Discuss). Zero new backend code needed — just swapped `support.team.member_ids`'s widget from `many2many_tags` to `many2many_avatar_user` so the existing presence dots are actually visible where this module's admins look | **Agent availability status** | Online / busy / away | All |
| 6.8 | ⬜ MISSING (deferred 2026-07-20) — needs real-time bus/frontend work, can't verify without a browser | **Collision detection** | Warn if two agents reply same conversation | All |
| 6.9 | ✅ DONE (2026-07-20) — new smart buttons on the ticket form (Sales Orders / Invoices / Other Open Tickets for the same partner), standard `oe_stat_button` pattern, no new frontend JS | **Full Odoo chatter sidebar** | Partner SOs, tickets, invoices visible | All |
| 6.10 | 🟡 PARTIAL (unchanged) — responsive by default (standard Odoo web views), nothing custom built. Not revisited this pass | **Mobile-friendly agent view** | Responsive form for operators | Field teams |

---

## Phase 7 — Ticketing & CRM (generic support/sales)

| # | Status | Feature | Description | Applies to |
|---|---|---------|-------------|------------|
| 7.1 | ✅ DONE (2026-07-20) — new `ai.callcenter.support.category` model (admin-managed list). The AI's own free-text `category` field is kept unchanged and unconstrained (renamed "Category (AI text)") — the AI's wording never has to match a curated list for ticket creation to succeed; `category_id` is a separate, optional, manually-set field for real reporting/classification | **Ticket categories (configurable)** | Admin-defined list | All |
| 7.2 | ⬜ MISSING (deferred 2026-07-20) — a real subsystem (policy model + first-response/resolution timestamp tracking + breach detection), user chose the 4 contained items only for this pass | **SLA policies** | First response / resolution targets | Support |
| 7.3 | ✅ DONE — `support_ticket.py:ai_conversation_id` + `ai_generated` flag + ribbon. Re-verified 2026-07-20: genuinely bi-directional (`conversation.ticket_ids` reverse o2m confirmed) | **Ticket ↔ conversation link** | Bi-directional smart buttons | All |
| 7.4 | ✅ DONE (2026-07-20) — new `_cron_auto_close_stale_tickets()`, `ai_cc_ticket_auto_close_days` setting (0=disabled). Uses `write_date` as the staleness signal — this module doesn't model a dedicated "customer replied to ticket" event (customers interact with the AI conversation, not the ticket record) | **Auto-close resolved tickets** | After N days no customer reply | All |
| 7.5 | ⬜ MISSING (deferred 2026-07-20) — would require changing the AI's core structured-JSON response schema (a new field the LLM must always populate), a bigger design decision than the other 3 contained items | **Lead scoring from chat** | AI assigns CRM score / tags | Sales |
| 7.6 | ✅ DONE (2026-07-20) — new `crm.stage.ai_cc_intent_keys` (mirrors the Phase 3.7 `support.team.intent_keys` pattern exactly), `resolve_stage_for_intent()`. **Found and fixed a real bug while building this**: `data_access.execute_create`'s `llm_vals` gets filtered through `create_field_names`, which was silently dropping Phase 3.7's own `team_id` routing too when going through the generic data-access path (only worked via the hardcoded `_create_ticket` fallback) — added a proper `extra_vals` parameter that bypasses the LLM-facing whitelist for trusted server-computed values, fixed both 3.7 and 7.6 together | **Opportunity stages from intent** | Map intent → CRM stage | B2B |
| 7.7 | 🟡 PARTIAL (deferred 2026-07-20) — speculative, no stated need for multi-step approval beyond the existing single threshold | **Quote approval workflow** | Extend with multi-step approval | B2B |
| 7.8 | ⬜ MISSING (deferred 2026-07-20) — `project` module IS available in this install (verified), buildable as an optional integration, but user chose the 4 contained items only for this pass | **Link to project tasks** | `project` integration | Services |
| 7.9 | ⬜ MISSING (not installable here) — `sale_subscription` doesn't exist anywhere in this Odoo 19 build (checked `addons/`, no such module) — can't be built or tested in this environment at all, not just deferred | **Subscription / contract context** | `sale_subscription` renewal questions | SaaS |
| 7.10 | ✅ DONE (2026-07-20) — new smart button on the `res.partner` form (`ai_cc_conversation_count` + `action_view_ai_cc_conversations`), standard `oe_stat_button` pattern inheriting `base.view_partner_form` | **Partner 360 view** | All AI conversations on partner form | All |

---

## Phase 8 — Automation & workflows

| # | Status | Feature | Description | Applies to |
|---|---|---------|-------------|------------|
| 8.1 | ✅ DONE (2026-07-20) — new `ai.callcenter.automation.rule` model (intent + confidence-below/above conditions, first-match-wins by sequence), actions: escalate (deferred to the existing action-dispatch flow, never called directly, so it can't double-fire the hand-off) or run a custom `ir.actions.server` | **Automation rules** | If intent=X and confidence>Y → action Z | All |
| 8.2 | ✅ DONE (2026-07-20) — new `_cron_ai_followup_stale_tickets()`/`_cron_ai_followup_stale_leads()`, extends the existing `sale.order` quote-reminder pattern via a new shared `_send_followup_reminder()` delivery helper (idle chats handled separately by 8.3) | **Scheduled follow-ups** | Extend quote reminder to tickets, leads | All |
| 8.3 | ✅ DONE (2026-07-20) — new `_cron_recover_abandoned_conversations()`, one nudge when the AI's own last message got no customer reply within N minutes, reuses the same `_send_followup_reminder()` helper | **Abandoned chat recovery** | Message if visitor left mid-conversation | eCommerce |
| 8.4 | ✅ DONE (2026-07-20) — new `ai.callcenter.webhook` model (escalate/resolve/ticket_created/lead_created events, optional HMAC-SHA256 signature header). Deliberately narrow: fixed event set, no retry queue, best-effort delivery that never blocks the caller's own flow | **Webhook outbound** | POST conversation events externally | Integrations |
| 8.5 | ✅ DONE (2026-07-20) — new `ai_cc_escalation_server_action_id` setting, runs an admin-configured `ir.actions.server` once per real escalation (reuses Odoo's own server-action infrastructure — Create Activity, custom code, etc. all already supported natively) | **Server actions on escalate** | Create activity, send Slack/Teams | Enterprise IT |
| 8.6 | ✅ DONE (2026-07-20) — new `res.partner.ai_cc_vip` flag, denormalized onto `ai.callcenter.queue.is_vip` (stored related field, avoids a join in the claim query's hot path), claim SQL now orders `is_vip DESC, create_date ASC` | **Queue priority** | VIP partners processed first | B2B |
| 8.7 | ✅ DONE (2026-07-20) — bulk retry via a `ir.actions.server` bound to the list view's selection toolbar (`records.action_retry()`, zero new Python — the method already supported acting on a whole recordset), plus a dedicated "Failed Jobs" menu/view | **Retry / dead-letter queue** | UI for failed jobs with bulk retry | Ops |
| 8.8 | ✅ DONE (2026-07-20) — new `ai_cc_rate_limit_per_minute` setting, same atomic per-minute-bucket counter pattern as the Phase 3.9 daily budget cap, scoped per-partner. Anonymous messages with no partner are not rate-limited by this check | **Rate limiting** | Per-partner message flood protection | Security |

---

## Phase 9 — Analytics & reporting

**Entirely greenfield — zero graph/pivot views anywhere in the module, confirmed by grep.**

| # | Status | Feature | Description | Applies to |
|---|---|---------|-------------|------------|
| 9.1 | ⬜ MISSING | **Dashboard KPIs** | Resolution rate, escalation rate, avg confidence | All |
| 9.2 | ⬜ MISSING | **Channel breakdown** | Live Chat vs WhatsApp volume | All |
| 9.3 | ⬜ MISSING | **Intent distribution** | Pie chart: sales / support / complaint / other | All |
| 9.4 | ⬜ MISSING | **AI vs human resolution** | Who closed the conversation | All |
| 9.5 | ⬜ MISSING | **Quote conversion** | AI quotes → confirmed orders | Sales |
| 9.6 | ⬜ MISSING | **CSAT trends** | From post-chat ratings | All |
| 9.7 | ⬜ MISSING | **LLM cost tracking** | Tokens / calls per day | Finance |
| 9.8 | ⬜ MISSING | **Agent performance** | Response time, take-over count | Contact centers |
| 9.9 | ⬜ MISSING | **Export reports** | CSV/PDF for management | All |
| 9.10 | ⬜ MISSING | **Scheduled email digest** | Daily summary to managers | All |

---

## Phase 10 — Configuration & multi-tenant

| # | Status | Feature | Description | Applies to |
|---|---|---------|-------------|------------|
| 10.1 | 🟡 PARTIAL — `llm_provider.py` is genuinely multi-company (`company_id` + `get_active_provider(company_id)`), but most other settings live in **global** `ir.config_parameter` via `res_config_settings.py` — a real half-done state | **Per-company AI settings** | `company_id` scoping | Multi-company |
| 10.2 | ⬜ MISSING | **Per-website Live Chat** | Different prompt + FAQs per website | Multi-brand |
| 10.3 | ⬜ MISSING | **Environment profiles** | Dev/staging/prod API keys | Agencies |
| 10.4 | 🟡 PARTIAL — individual `ai_cc_*_enabled` booleans exist throughout, scattered rather than a unified flag registry | **Feature flags** | Enable quotes/tickets/leads/WhatsApp independently | All |
| 10.5 | ⬜ MISSING | **Import/export settings** | Backup configuration JSON | Deployment |
| 10.6 | 🟡 PARTIAL — `mail.thread` field tracking on ticket fields only, no dedicated "who changed AI settings" log | **Audit log** | Who changed AI settings and when | Compliance |
| 10.7 | ⬜ MISSING — no `groups=` restriction found on API key fields | **Role-based field masking** | Hide API keys from non-managers | Security |
| 10.8 | ⬜ MISSING — no `test_mode`/`dry_run` concept anywhere | **Test mode** | Log only, don't send customer replies | Go-live safety |

---

## Phase 11 — Security, privacy & compliance (all industries)

**Entirely missing — confirmed zero `<record model="ir.rule">` in `security/ai_security.xml`; only 2 groups + standard ACLs, no row-level scoping beyond group membership.**

| # | Status | Feature | Description | Applies to |
|---|---|---------|-------------|------------|
| 11.1 | ⬜ MISSING | **Record rules** | Users see only their company/team conversations | Multi-tenant |
| 11.2 | ⬜ MISSING | **PII redaction in logs** | Mask credit cards, IDs in stored messages | Finance, health |
| 11.3 | ⬜ MISSING | **Data retention policy** | Auto-delete messages after N days | GDPR |
| 11.4 | ⬜ MISSING | **Consent capture** | "By chatting you agree…" + log timestamp | GDPR, marketing |
| 11.5 | ⬜ MISSING | **Opt-out / do-not-contact** | AI refuses marketing replies | All |
| 11.6 | ⬜ MISSING — API keys stored as plain `Char`/`Text`, sudo-gated only | **Encrypted secrets** | API keys not plain text in DB | Security |
| 11.7 | ⬜ MISSING — HMAC exists for inbound (partially, see 0.3), no IP blocklist | **IP / geo blocklist** | Block abusive webhook sources | Security |
| 11.8 | ⬜ MISSING | **Anonymize guest data** | GDPR erasure on partner delete | EU |

---

## Phase 12 — Developer & integration API

| # | Status | Feature | Description | Applies to |
|---|---|---------|-------------|------------|
| 12.1 | ⬜ MISSING | **REST API: send message** | External systems trigger outbound | Integrations |
| 12.2 | ⬜ MISSING | **REST API: conversation status** | Poll or webhook for CRM sync | Integrations |
| 12.3 | ✅ DONE (bigger than originally scoped) — `data_access.py` + `ai_engine_llm.py`, real agentic tool-calling for 6/7 LLM providers (Gemini excluded) | **MCP / tool calling** | LLM calls Odoo methods safely | Advanced AI |
| 12.4 | 🟡 PARTIAL — `ai.callcenter.data.access` is a generic admin-configurable data source registry, functionally close but not a formal "abstract model third-party modules extend" pattern | **Pluggable context providers** | Third-party modules add data | Ecosystem |
| 12.5 | ⬜ MISSING as a formal registry — the `create_action_key` pattern on `data.access` is a partial analog | **Pluggable actions** | Register new AI actions | Vertical modules |
| 12.6 | ⬜ MISSING — only inbound WhatsApp HMAC exists (and even that only partially, see 0.3) | **Webhook signatures outbound** | HMAC on event payloads | Security |

---

## Optional industry extensions (separate modules — not in core)

Keep the **core module generic**. Ship vertical packs as optional add-ons:

| Add-on module | Example use | Core depends on |
|---------------|-------------|-----------------|
| `kashyap_ai_callcenter_retail` | Stock, click & collect, returns RMA | `stock`, `website_sale` |
| `kashyap_ai_callcenter_healthcare` | Appointments, patient intake disclaimers | `calendar`, custom HIPAA notes |
| `kashyap_ai_callcenter_logistics` | Tracking, ETA, proof of delivery | `stock`, `delivery` |
| `kashyap_ai_callcenter_education` | Course enrollment, fee quotes | `sale`, custom courses |
| `kashyap_ai_callcenter_hospitality` | Booking, room availability | `calendar`, `sale` |

**Insurance-specific logic (policy numbers, claims, underwriting) should NOT be in core** — only in a dedicated optional module if ever needed.

---

## Suggested implementation order (summary)

```
Phase 0   → Bug fixes & production stability        [12 done / 0 partial / 0 missing] — COMPLETE
Phase 1   → Quick Answer engine + welcome/offline    [15 done / 0 partial / 0 missing] — COMPLETE
Phase 2   → Knowledge base                           [2 done / 1 partial / 5 missing]
Phase 3   → Richer Odoo context + CRM lead            [3 done / 6 partial / 4 missing]
Phase 4   → Live Chat UX                              [4 done / 2 partial / 4 missing]
Phase 5   → WhatsApp hardening + omnichannel          [0 done / 4 partial / 6 missing]
Phase 6   → Agent workspace                           [0 done / 3 partial / 7 missing]
Phase 7–9 → Ticketing SLAs, automation, analytics     [1 done / 4 partial / 23 missing]
Phase 10–12 → Multi-company, compliance, APIs         [1 done / 4 partial / 17 missing]
```

**Realistic next-up candidates** (Phase 0 is now fully complete as of 2026-07-16): QA.8 (answer cache),
7.4 (auto-close resolved tickets), or a bigger swing at Phase 11's security gaps (row-level access rules)
given four real security/correctness issues have already been fixed this session.

---

## Quick reference: user question → where to implement

| User need | Implement in |
|-----------|--------------|
| **"Quick answer to customer" / fast reply** | **Quick Answer strategy QA.1–QA.20** |
| "Don't wait for AI every time" | QA.1 keyword library + QA.14 skip LLM |
| "Customer types 1, 2, 3 for options" | QA.4 customer menu |
| "Say something immediately while AI loads" | QA.6 instant ack + QA.7 typing indicator |
| "Where is my order?" without AI | QA.10 direct lookup |
| "Fixed answers for hours, shipping, returns" | Phase 1 / QA.1 OR Phase 2 knowledge |
| "Welcome message when chat opens" | Phase 1.2 |
| "AI should know order status" | Phase 3.1 Odoo context |
| "Human must take over after angry customer" | Phase 0.2 + Phase 3.8 + Phase 6.2 |
| "Different bot per website" | Phase 10.2 |
| "WhatsApp images" | Phase 5.2 |
| "Manager dashboard" | Phase 9.1 |
| "GDPR delete old chats" | Phase 11.3 |
| "Hospital appointments" | Optional healthcare add-on, not core |

---

## Document maintenance

- Update this file when a phase item is **implemented** (mark done + version).
- Link each item to a GitHub issue / task ID when development starts.
- Keep `GUIDE.md` for end-user how-to; keep this file for **product & dev backlog**.
- **2026-07-16 reconciliation**: this pass was a one-time full read-through against actual code (3 parallel research agents, verified via grep/read not memory). Keep it honest going forward — don't let it drift stale again like the 2026-07-09→2026-07-16 gap did.
