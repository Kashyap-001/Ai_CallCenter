# HANDOFF — pways_ai_callcenter

**Updated:** 2026-07-20 — Phase 5 (contained items) complete and committed. Working tree clean, on
`master` (no other branches). `/loop 30m` active, refreshes this file every 30 min or immediately once
real work starts.

## ⚠️ Standing gotcha — always check this before trusting a "tests passed" claim
This module's `tests/__init__.py` only registers test files it explicitly imports — Odoo's test loader
does NOT scan the `tests/` directory for `test_*.py` files. Guard:
`cd tests && for f in test_*.py; do grep -q "import ${f%.py}\$" __init__.py || echo "MISSING: $f"; done`.
(Got bitten by this for hours on 2026-07-16 — full detail in the ledger's top entry from that date.)

## Current branch/git state
Single branch: `master`. No remote configured; local-merge-only by user's choice (2026-07-20). Latest
commit: `563d387` — Phase 5 batch.

## Roadmap status
**68 DONE / 16 PARTIAL / 64 MISSING of 148 items.** Phase 0, 1, 2 (6/8), Phase 3 (9/10), Phase 4 (9/10),
Phase 5 (3/10 — only the contained items, 7 big new-channel items deliberately deferred). Full detail:
`IMPLEMENTATION_ROADMAP.md`.

## Recurring lesson this session: verify against code before trusting MISSING/PARTIAL tags
Caught 3 separate stale roadmap tags this session (3.4 pricelist, 4.2 business hours, 5.1 WhatsApp enable
guard) — all three were already fixed in earlier sessions but the roadmap doc was never updated after.
Default to a quick grep/live-check before starting any tagged item, not just for this project generally
but especially in this file specifically.

## This session's work (2026-07-20), in order
1. Merged the 2026-07-16 task branch into `master` (local only), deleted both task branches.
2. **Phase 2 — Knowledge base**: 6/8 items (per-team scoping, expiry/version, bulk CSV import, prompt
   templates). 2.3/2.4 skipped (markdown-only ingestion decision).
3. **Phase 3 — AI engine improvements**: 9/10 (3.6 calendar booking deferred).
4. **Phase 4 — Live Chat experience**: 9/10 (4.7 pre-chat form deferred — needs real frontend/OWL work).
5. **Phase 5 — WhatsApp & omnichannel**, 3/10 (the only 3 "contained" items — the other 7 are each a
   brand-new channel/subsystem, user explicitly chose to scope this phase down via AskUserQuestion):
   - **5.1** Doc fix only — already done since 2026-07-16.
   - **5.3** New `ai.callcenter.whatsapp.template` model (name, language, variable count, one
     reengagement-default flag) replaces the single hardcoded field. Caught a real Odoo 19 gotcha:
     old-style `_sql_constraints` tuple-list syntax is silently not enforced in this build — converted
     to the `models.Constraint` declarative style already used elsewhere in this codebase.
   - **5.5** New `whatsapp_window_hours_left` computed field on `ai.callcenter.conversation`, shown in
     list/form views. Deliberately display-only, not filterable (would need `store=True` + a recompute
     cron — cut as over-scope).
6. **75 new tests this session** across Phase 2/3/4/5 test files. Full regression after every single
   item, final: `0 failed, 0 error(s) of 187 tests`.
7. Restarted the dev server (port 1900) once, after Phase 2 AND after Phase 4 — **not restarted since
   Phase 5**, so Phase 5's new template model/window field aren't live in the running UI yet.
8. Three general Odoo gotchas logged to `Odoo-Mistakes.md` this session: (1) `res.config.settings` fields
   with `config_parameter=` must be a simple type, (2) `rating.rating.res_model` is a readonly related
   field — must set `res_model_id`, (3) old-style `_sql_constraints` silently not enforced in this Odoo
   19 build — use `models.Constraint` instead.
9. Full ledger detail: `Development/Odoo/Mistakes/pways_ai_callcenter_ledger.md` (top entries).

## Dev server
Running on port 1900 (`-d pways_ai_callcenter`), separate from the unrelated systemd Odoo 19 instance on
port 8069/db `default`. Test runs this session used a separate one-off process on port 8169 against the
same DB rather than touching the running dev server — restart needed before Phase 5's new WhatsApp
Templates menu/model and the window-hours-left field are visible in the live UI.

## Not yet done
- **3.6** Appointment/calendar booking — deferred, needs its own session.
- **4.7** Visitor pre-chat form — deferred, needs a live browser session.
- **Phase 5's 7 big items** (5.2 media messages, 5.4 outbound campaigns, 5.6 SMS, 5.7 Email, 5.8 social
  messaging, 5.9 unified inbox — invasive data-model change merging conversations across channels, 5.10
  blocked on 5.7) — each is genuinely its own project, deliberately not attempted this session.
- Phase 6+ of the roadmap (Agent workspace, Ticketing/CRM, Automation, Analytics — 100% missing,
  Security/compliance — 100% missing).
- Agent-facing chat view improvements — user flagged the human support team's web chat view as "not
  optimal" back on 2026-07-16, still deferred; ask for specifics before starting.
- LLM provider dispatch tests for Google Gemini specifically (no tool-calling, zero coverage).
- Real-API embeddings verification (blocked — active provider `opencode` is chat-only).

## Next
1. Restart the dev server if the user wants Phase 5's new template model/window field live — ask first.
2. Pick the next roadmap phase (6+), one of the deferred items (3.6, 4.7, or any of Phase 5's big 7 —
   each would need its own scoping conversation), the agent-chat-view follow-up, or the backlog above.
