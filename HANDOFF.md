# HANDOFF — pways_ai_callcenter

**Updated:** 2026-07-16, idle — waiting on user for commit decisions (see "Next"). `/loop 30m` active,
refreshes this file every 30 min or immediately once real work starts.

## Current branch/git state
Repo: `git init`'d for the first time this session (2026-07-16) — module had zero git history before
today. Three feature branches exist off the `master` baseline commit:
- `task/20260716-postgres-fulltext-knowledge-search` — **committed** (`cd15af8`).
- `task/20260716-escalation-confidence-fix` — **committed** (`199dc72`).
- **Currently checked out, NOT yet committed**: 5 security/correctness fixes (data leak, keyword
  false-positive, chatbot handoff error handling, WhatsApp HMAC+dedup, menu permissions) — all on the
  `task/20260716-escalation-confidence-fix` branch (never made a new branch for these, they rode along).
  Plus `IMPLEMENTATION_ROADMAP.md`'s uncommitted reconciliation changes, also riding along.

## This session's work, in order (all verified live against the real dev DB, not just tests)

1. **Native Postgres full-text search** for knowledge base — committed. See ledger for detail.
2. **Roadmap reconciliation** — `IMPLEMENTATION_ROADMAP.md` rewritten with real per-item status against
   actual code (148 items). Updated again after item 6 below: **35 DONE / 31 PARTIAL / 82 MISSING**.
3. **Escalation/confidence bug fix** — committed. General questions no longer force-escalate to a human.
4. **SECURITY FIX — anonymous guest data leak**: every partner-scoped `ai.callcenter.data.access` config
   (orders, invoices, tickets, and worst — internal partner notes) had zero customer filter when no
   `res.partner` existed (any anonymous Live Chat guest). Fixed in `models/data_access.py` — verified live
   against all 5 active configs in this dev DB.
5. **Correctness fix — false-positive knowledge match**: "check my orders" got hijacked by an unrelated
   Pricing FAQ chunk because `find_best_match` used substring counting (`"check"` matched inside
   `"checkout"`). Fixed in `models/knowledge_chunk.py` with word-boundary regex matching. Verified live:
   same query score went from 4 (matched) to 2 (correctly falls through to the LLM).
6. **Three roadmap-flagged gaps, fixed at user's explicit request ("fix all one by one")**:
   - **0.3/0.4 WhatsApp security**: new `ai_cc_whatsapp_app_secret` setting, HMAC signature verification
     on inbound POSTs, message dedup via new `ai.callcenter.queue.whatsapp_message_id` field.
   - **0.9 menu permissions**: functional menus gated to `group_ai_callcenter_user`, Test Wizard/
     Configuration to `group_ai_callcenter_manager` (previously zero restriction — every internal user
     could see everything).
   - **Bonus, found while investigating an unrelated "chat stuck" report** (which turned out to just be a
     killed dev server, not a bug): the chatbot "Ask our AI assistant" handoff had no error handling at
     all, unlike the main AI-reply path. Fixed in `discuss_channel.py:_pways_forward_ai_assistant`.
   - Odoo 19 gotcha hit while verifying: `ir.ui.menu.groups_id` renamed to `group_ids` — logged to
     `Odoo-Mistakes.md`.

Full technical detail on all 6 items: `Development/Odoo/Mistakes/pways_ai_callcenter_ledger.md`.
Full detail on the roadmap reconciliation itself: vault memory `project_roadmap_reconciliation.md`.

**Test suite progression this session**: 83 → 85 → 89 → 92 tests, `0 failed, 0 error(s)` at every
checkpoint. Two real (not code) test-isolation bugs hit and fixed along the way — both were unscoped
searches in NEW tests colliding with real leftover data in this shared dev DB from live testing earlier
the same session, not from any actual code defect.

## Not yet done (unrelated, deferred from prior sessions — still open)
- LLM provider dispatch tests for Google Gemini specifically (no tool-calling, zero test coverage).
- Queue/cron retry-logic tests.
- Mocking the real LLM API calls in the pre-existing test suite (some classes are slow/costly).
- Real-API embeddings verification (blocked — this dev DB's only provider, `opencode`, is chat-only).
- Roadmap items 0.10/0.11 (broken app icon, missing `base_setup` manifest dependency) — small, cheap,
  flagged as next-up but not started.

## Dev server
Running on port 1900, confirmed 200 on `/web/login`. Restarted **many** times this session (once per
fix batch, plus the user asked to free the port standalone a couple of times mid-session) — always ask
before killing it, the user sometimes restarts it manually too.

## Next
1. **Commit the 5 pending fixes** (data leak, keyword match, chatbot handoff, WhatsApp security, menu
   permissions) — all verified live and via full test suite, ready to commit whenever asked.
2. **`IMPLEMENTATION_ROADMAP.md`'s uncommitted changes** — same open question as before: fold into the
   next commit, its own commit, or move to the full-text-search branch.
3. After that: roadmap items 0.10/0.11 (cheap manifest/icon fixes), QA.8 (answer cache), 7.4 (auto-close
   resolved tickets) are the next-cheapest real wins per the roadmap's own updated recommendation list.
