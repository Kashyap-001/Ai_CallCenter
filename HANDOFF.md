# HANDOFF — pways_ai_callcenter

**Updated:** 2026-07-20 — Phase 6 (contained items) complete and committed. Working tree clean, on
`master` (no other branches). `/loop 30m` active, refreshes this file every 30 min or immediately once
real work starts.

## ⚠️ Standing gotcha — always check this before trusting a "tests passed" claim
This module's `tests/__init__.py` only registers test files it explicitly imports — Odoo's test loader
does NOT scan the `tests/` directory for `test_*.py` files. Guard:
`cd tests && for f in test_*.py; do grep -q "import ${f%.py}\$" __init__.py || echo "MISSING: $f"; done`.
(Got bitten by this for hours on 2026-07-16 — full detail in the ledger's top entry from that date.)

## Current branch/git state
Single branch: `master`. No remote configured; local-merge-only by user's choice (2026-07-20). Latest
commit: `a0f2652` — Phase 6 batch.

## Roadmap status
**73 DONE / 15 PARTIAL / 60 MISSING of 148 items.** Phase 0, 1, 2 (6/8), Phase 3 (9/10), Phase 4 (9/10),
Phase 5 (3/10), Phase 6 (5/10). Full detail: `IMPLEMENTATION_ROADMAP.md`.

## Recurring lesson this session: verify against code before trusting MISSING/PARTIAL tags
Caught 3 separate stale roadmap tags (3.4, 4.2, 5.1) — already fixed in earlier sessions but never
updated in the doc. Default to a quick grep/live-check before starting any tagged item.

## This session's work (2026-07-20), in order
Merged the 2026-07-16 branch, then worked through Phase 2 → 3 → 4 → 5 (contained items) → 6 (contained
items) of `IMPLEMENTATION_ROADMAP.md`. Each phase: verify against real code first, scope with the user
via AskUserQuestion when the phase mixes small wins with big/speculative items, implement, test, commit,
update the doc. Full narrative detail is in each phase's own ledger entry — summary of the latest:

**Phase 6 — Human agent workspace, 5/10 items** (6.4 suggested replies, 6.5 transfer wizard, 6.6
concurrent chat limits, 6.8 collision detection deferred; 6.10 mobile unchanged, already adequate):
- **6.1** SLA timer (`escalated_at`/`escalated_hours_ago`, stamped via a `write()` override that only
  fires on the actual active→escalated transition, cleared on return to active) + a kanban "Escalated
  Queue" dashboard.
- **6.2** One-click `action_take_over()` — escalate + assign to me. AI-pause was already inherent to
  `state == 'escalated'`.
- **6.3** Plain `internal_notes` field. **Real gotcha caught**: tried full `mail.thread` chatter first,
  but `ai.callcenter.conversation` already has its own `message_ids` (→ `ai.callcenter.message`, the AI
  log) which silently shadows `mail.thread`'s `message_ids` with zero load error — caught via direct
  field inspection (`env[model]._fields["message_ids"].comodel_name`) in `odoo-bin shell` before it
  could break the `<chatter/>` widget. Reverted to the simpler field, which was the right scope anyway.
- **6.7** Verified `res.users.im_status` already exists natively (Discuss presence) — zero backend code,
  just changed a widget so it's visible.
- **6.9** Smart buttons on the ticket form (partner's SOs/invoices/other open tickets).
- The "agent chat view not optimal" complaint from 2026-07-16 was finally followed up on — user no
  longer remembers what it was about, closed as a non-issue rather than carried forward again.

**Also this session**: Phase 2 (6/8), Phase 3 (9/10, incl. verifying 3.4 needed zero code), Phase 4
(9/10, incl. correcting the stale 4.2 tag), Phase 5 (3/10 contained items, incl. correcting the stale
5.1 tag). 3 general Odoo gotchas logged to `Odoo-Mistakes.md`: `res.config.settings` `config_parameter=`
type restriction, `rating.rating.res_model` readonly-related trap, old-style `_sql_constraints` silently
unenforced in this Odoo 19 build. One more added this Phase 6 pass: `mail.thread` field-name shadowing.

**Test count progression this session**: 132 → 137 → 140 → 142 → 145 → 149 → 152 → 155 → 158 → 162 → 166
→ 170 → 172 → 174 → 176 → 182 → 187 → **197**, all passing, full regression after every single item
across all 5 phases.

## Dev server
Running on port 1900 (`-d pways_ai_callcenter`), separate from the unrelated systemd Odoo 19 instance on
port 8069/db `default`. Test runs used a separate one-off process on port 8169 rather than touching the
running dev server. **Not restarted since Phase 4** — Phase 5 and Phase 6's new models/fields/menus
(WhatsApp Templates, Escalated Queue kanban, Take Over button, smart buttons, etc.) aren't live in the
running UI yet.

## Not yet done
- **3.6** Appointment/calendar booking, **4.7** visitor pre-chat form (needs live browser), Phase 5's 7
  big items (media, campaigns, SMS, Email, social, unified inbox, priority rules), Phase 6's 4 deferred
  items (suggested replies, transfer wizard, concurrent limits, collision detection) — all deliberately
  scoped out, each would need its own conversation.
- Phase 7+ of the roadmap (Ticketing/CRM, Automation, Analytics — 100% missing, Security/compliance —
  100% missing).
- LLM provider dispatch tests for Google Gemini specifically (no tool-calling, zero coverage).
- Real-API embeddings verification (blocked — active provider `opencode` is chat-only).

## Next
1. Restart the dev server if the user wants Phase 5/6's new stuff live — ask first.
2. Pick the next roadmap phase (7+), one of the deferred items, or the backlog above.
