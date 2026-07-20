# HANDOFF — pways_ai_callcenter

**Updated:** 2026-07-20 — Phase 7 (contained items) complete and committed. Working tree clean, on
`master` (no other branches). `/loop 30m` active, refreshes this file every 30 min or immediately once
real work starts.

## ⚠️ Standing gotcha — always check this before trusting a "tests passed" claim
This module's `tests/__init__.py` only registers test files it explicitly imports — Odoo's test loader
does NOT scan the `tests/` directory for `test_*.py` files. Guard:
`cd tests && for f in test_*.py; do grep -q "import ${f%.py}\$" __init__.py || echo "MISSING: $f"; done`.
(Got bitten by this for hours on 2026-07-16 — full detail in the ledger's top entry from that date.)

## Current branch/git state
Single branch: `master`. No remote configured; local-merge-only by user's choice (2026-07-20). Latest
commit: `4a6baaa` — Phase 7 batch.

## Roadmap status
**77 DONE / 14 PARTIAL / 57 MISSING of 148 items.** Phase 0, 1, 2 (6/8), Phase 3 (9/10), Phase 4 (9/10),
Phase 5 (3/10), Phase 6 (5/10), Phase 7 (5/10). Full detail: `IMPLEMENTATION_ROADMAP.md`.

## Recurring lesson this session: verify against code before trusting MISSING/PARTIAL tags
Caught 3 separate stale roadmap tags (3.4, 4.2, 5.1) — already fixed in earlier sessions but never
updated in the doc. Default to a quick grep/live-check before starting any tagged item.

## This session's work (2026-07-20), in order
Merged the 2026-07-16 branch, then worked through Phase 2 → 3 → 4 → 5 (contained) → 6 (contained) → 7
(contained) of `IMPLEMENTATION_ROADMAP.md`. Each phase: verify against real code first, scope with the
user via AskUserQuestion when the phase mixes small wins with big/speculative items, implement, test,
commit, update the doc. Full narrative detail is in each phase's own ledger entry — summary of the latest:

**Phase 7 — Ticketing & CRM, 5/10 items** (7.2 SLA policies, 7.5 lead scoring, 7.7 multi-step approval,
7.8 project tasks deferred; 7.9 subscriptions genuinely can't be built — `sale_subscription` doesn't
exist anywhere in this Odoo 19 install):
- **7.1** New `ai.callcenter.support.category` model (admin-managed list), additive alongside — not
  replacing — the AI's own free-text `category` field (kept unconstrained so ticket creation never fails
  just because the AI's wording doesn't match a curated list).
- **7.4** New `_cron_auto_close_stale_tickets()`, uses `write_date` as the staleness signal (this module
  has no dedicated "customer replied to ticket" event to track).
- **7.6** New `crm.stage.ai_cc_intent_keys`, mirrors Phase 3.7's team-routing pattern exactly.
- **REAL BUG found and fixed**: while building 7.6, discovered `data_access.execute_create`'s `llm_vals`
  gets filtered through `create_field_names`, which was **silently dropping Phase 3.7's own `team_id`
  routing too** whenever tickets went through the generic data-access path (only ever worked via the
  hardcoded `_create_ticket` fallback — Phase 3.7's own test happened to use that path, never caught
  it). Fixed properly with a new `extra_vals` parameter that bypasses the LLM-facing whitelist for
  trusted server-computed values — fixes both 3.7 and 7.6 together, not just papered over for 7.6.
- **7.10** Smart button on `res.partner` showing all AI conversations for that customer.
- **7.3** re-verified as genuinely already done (bi-directional link confirmed).

**Also this session**: Phase 2 (6/8), Phase 3 (9/10, incl. verifying 3.4 needed zero code), Phase 4
(9/10, incl. correcting the stale 4.2 tag), Phase 5 (3/10, incl. correcting the stale 5.1 tag), Phase 6
(5/10, incl. catching a `mail.thread` field-shadowing near-miss on 6.3). 4 general Odoo gotchas logged to
`Odoo-Mistakes.md` this session: `res.config.settings` `config_parameter=` type restriction,
`rating.rating.res_model` readonly-related trap, old-style `_sql_constraints` silently unenforced in
this Odoo 19 build, `mail.thread` field-name shadowing.

**Test count progression this session**: 132 → 137 → 140 → 142 → 145 → 149 → 152 → 155 → 158 → 162 → 166
→ 170 → 172 → 174 → 176 → 182 → 187 → 190 → 194 → 197 → 200 → 204 → 208(1 fail, fixed) → **213**, all
passing, full regression after every single item across all 6 phases worked this session.

## Dev server
Running on port 1900 (`-d pways_ai_callcenter`), separate from the unrelated systemd Odoo 19 instance on
port 8069/db `default`. Test runs used a separate one-off process on port 8169 rather than touching the
running dev server. **Not restarted since Phase 4** — Phase 5, 6, and 7's new models/fields/menus aren't
live in the running UI yet (WhatsApp Templates, 24h window field, Escalated Queue kanban, Take Over
button, smart buttons, ticket categories, auto-close cron, CRM stage intent routing, partner 360 view).

## Not yet done
- **3.6** Appointment/calendar booking, **4.7** visitor pre-chat form (needs live browser), Phase 5's 7
  big items, Phase 6's 4 deferred items, Phase 7's 4 deferred items (7.2 SLA, 7.5 lead scoring, 7.7
  multi-step approval, 7.8 project tasks) — all deliberately scoped out, each would need its own
  conversation. **7.9 (subscriptions) is not just deferred — genuinely can't be built in this
  environment**, `sale_subscription` doesn't exist in this Odoo 19 install at all.
- Phase 8+ of the roadmap (Automation, Analytics — 100% missing, Security/compliance — 100% missing).
- LLM provider dispatch tests for Google Gemini specifically (no tool-calling, zero coverage).
- Real-API embeddings verification (blocked — active provider `opencode` is chat-only).

## Next
1. Restart the dev server if the user wants Phase 5/6/7's new stuff live — ask first.
2. Pick the next roadmap phase (8+), one of the deferred items, or the backlog above.
