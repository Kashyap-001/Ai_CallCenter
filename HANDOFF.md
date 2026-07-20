# HANDOFF — pways_ai_callcenter

**Updated:** 2026-07-20 — Phase 4 (Live Chat experience) complete and committed. Working tree clean, on
`master` (no other branches). `/loop 30m` active, refreshes this file every 30 min or immediately once
real work starts.

## ⚠️ Standing gotcha — always check this before trusting a "tests passed" claim
This module's `tests/__init__.py` only registers test files it explicitly imports — Odoo's test loader
does NOT scan the `tests/` directory for `test_*.py` files. Guard:
`cd tests && for f in test_*.py; do grep -q "import ${f%.py}\$" __init__.py || echo "MISSING: $f"; done`.
(Got bitten by this for hours on 2026-07-16 — full detail in the ledger's top entry from that date.)

## Current branch/git state
Single branch: `master`. No remote configured; local-merge-only by user's choice (2026-07-20). Latest
commit: `6943bee` — Phase 4 batch.

## Roadmap status
**65 DONE / 19 PARTIAL / 64 MISSING of 148 items.** Phase 0, 1, 2 (6/8), Phase 3 (9/10), and Phase 4
(9/10) all fully resolved. Full detail: `IMPLEMENTATION_ROADMAP.md`.

## This session's work (2026-07-20), in order
1. Merged the 2026-07-16 task branch into `master` (local only), deleted both task branches.
2. **Phase 2 — Knowledge base**: 2.5 per-team scoping, 2.6 expiry/version, 2.7 bulk CSV import wizard,
   2.8 prompt template picker. 2.3/2.4 skipped (markdown-only ingestion decision).
3. **Phase 3 — AI engine improvements**, 9/10 (3.6 calendar booking deferred): smarter product matching,
   pricelist-aware quotes (verified free via Odoo core, no code needed), CRM lead default config,
   intent-based team routing, sustained-sentiment escalation, daily LLM budget cap, handoff summaries,
   per-channel persona, dedicated bot partner identity.
4. **Phase 4 — Live Chat experience**, 9/10 (4.7 pre-chat form deferred — needs real frontend/OWL work,
   can't verify without a browser):
   - **4.1** Per-widget AI enable/disable via new `im_livechat.channel.ai_cc_enabled`.
   - **4.2** Business hours doc corrected (was already done from Phase 1, roadmap tag was stale) + added
     the real missing piece: `ai_cc_business_hours_ai_disabled` fully disables AI outside hours instead
     of just showing a notice.
   - **4.6** Chat rating (CSAT): new `rating.rating` create override bridges Odoo's native post-chat
     rating widget to `ai.callcenter.conversation.csat_rating`.
   - **4.8** Language detection: `_resolve_company_language` now prefers `res.partner.lang` when known.
   - **4.9** Canned response sync: `action_sync_canned_responses()` bridges `mail.canned.response` into
     quick answers, idempotent via a link field, triggered from a Configuration menu item.
5. **56 new tests this session** across Phase 2/3/4 test files. Full regression after every single item,
   final: `0 failed, 0 error(s) of 176 tests`.
6. Restarted the dev server (port 1900) once after Phase 2 — **not restarted since**, so Phase 3 and
   Phase 4's new fields/settings aren't live in the running UI yet.
7. Two general Odoo gotchas logged to `Odoo-Mistakes.md`: (1) `res.config.settings` fields with
   `config_parameter=` must be a simple type (Text needs manual `get_values()`/`set_values()`), (2)
   `rating.rating.res_model` is a readonly related field — must set `res_model_id` instead, or the write
   is silently dropped with no error.
8. Full ledger detail: `Development/Odoo/Mistakes/pways_ai_callcenter_ledger.md` (top entries).

## Dev server
Running on port 1900 (`-d pways_ai_callcenter`), separate from the unrelated systemd Odoo 19 instance on
port 8069/db `default`. Test runs this session used a separate one-off process on port 8169 against the
same DB rather than touching the running dev server — restart needed before Phase 3+4's new
settings/fields (budget cap, personas, intent routing, bot partner, handoff summary, per-widget AI
toggle, business-hours-off toggle, CSAT, canned-response sync) are visible in the live UI.

## Not yet done
- **3.6** Appointment/calendar booking — deferred, needs its own session.
- **4.7** Visitor pre-chat form (custom fields like department) — deferred, needs a session where the
  dev server can be clicked through live in a browser.
- Phase 5+ of the roadmap (WhatsApp/omnichannel, Agent workspace, Ticketing/CRM, Automation, Analytics —
  100% missing, Security/compliance — 100% missing).
- Agent-facing chat view improvements — user flagged the human support team's web chat view as "not
  optimal" back on 2026-07-16, still deferred; ask for specifics before starting.
- LLM provider dispatch tests for Google Gemini specifically (no tool-calling, zero coverage).
- Real-API embeddings verification (blocked — active provider `opencode` is chat-only).

## Next
1. Restart the dev server if the user wants Phase 3/4's new settings live — ask first.
2. Pick the next roadmap phase (5+), one of the two deferred items (3.6, 4.7 — the latter needs a live
   browser session), the agent-chat-view follow-up, or the backlog above.
