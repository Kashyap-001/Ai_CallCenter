# HANDOFF — pways_ai_callcenter

**Updated:** 2026-07-20 — Phase 8 (full phase, all 8 items) complete and committed. Working tree clean,
on `master` (no other branches). `/loop 30m` active, refreshes this file every 30 min or immediately once
real work starts.

## ⚠️ Standing gotcha — always check this before trusting a "tests passed" claim
This module's `tests/__init__.py` only registers test files it explicitly imports — Odoo's test loader
does NOT scan the `tests/` directory for `test_*.py` files. Guard:
`cd tests && for f in test_*.py; do grep -q "import ${f%.py}\$" __init__.py || echo "MISSING: $f"; done`.
(Got bitten by this for hours on 2026-07-16 — full detail in the ledger's top entry from that date.)

## Current branch/git state
Single branch: `master`. No remote configured; local-merge-only by user's choice (2026-07-20). Latest
commit: `057fdf8` — Phase 8 batch.

## Roadmap status
**85 DONE / 12 PARTIAL / 51 MISSING of 148 items.** Phase 0, 1, 2 (6/8), Phase 3 (9/10), Phase 4 (9/10),
Phase 5 (3/10), Phase 6 (5/10), Phase 7 (5/10), Phase 8 (8/8 — full phase). Full detail:
`IMPLEMENTATION_ROADMAP.md`.

## Recurring lesson this session: verify against code before trusting MISSING/PARTIAL tags
Caught 3 separate stale roadmap tags (3.4, 4.2, 5.1) — already fixed in earlier sessions but never
updated in the doc. Default to a quick grep/live-check before starting any tagged item.

## This session's work (2026-07-20), in order
Merged the 2026-07-16 branch, then worked through Phase 2 → 3 → 4 → 5 (contained) → 6 (contained) → 7
(contained) → 8 (full phase) of `IMPLEMENTATION_ROADMAP.md`. Each phase: verify against real code first,
scope with the user via AskUserQuestion when the phase mixes small wins with big/speculative items,
implement, test, commit, update the doc. Phase 8 was the first phase where the user chose "do everything"
— unlike 5/6/7, none of its 8 items needed brand-new subsystems or frontend/browser work, confirmed
upfront before starting. Full narrative detail is in each phase's own ledger entry — summary of the latest:

**Phase 8 — Automation & workflows, 8/8 items (the full phase)**:
- **8.5** Admin-configured `ir.actions.server` runs once per real escalation — reuses Odoo's own
  server-action infrastructure rather than building a new automation engine.
- **8.8** Per-partner rate limiting, same atomic per-minute-bucket counter pattern as the Phase 3.9
  daily budget cap.
- **8.6** VIP queue priority — new `res.partner.ai_cc_vip`, denormalized onto the queue via a stored
  related field (avoids a join in the claim query's hot path).
- **8.7** Bulk retry via an `ir.actions.server` bound to the list view's selection toolbar — zero new
  Python, `action_retry()` already supported whole recordsets. Plus a dedicated Failed Jobs menu.
- **8.2 + 8.3** New shared `_send_followup_reminder()` delivery helper, used by new cron methods for
  stale tickets, stale leads, and idle AI-handled conversations (abandoned chat recovery).
- **8.1** New `ai.callcenter.automation.rule` model (intent + confidence conditions). The escalate
  action is deferred to the existing action-dispatch flow rather than called directly, so it can't
  double-fire the hand-off alongside the normal reply flow — matches the exact pattern the
  confidence-threshold and sustained-sentiment checks already used.
- **8.4** New `ai.callcenter.webhook` model, fixed event set, optional HMAC-SHA256 signature,
  deliberately no retry queue — best-effort delivery that never blocks the caller's own flow.

**Also this session**: Phase 2 (6/8), Phase 3 (9/10, incl. verifying 3.4 needed zero code), Phase 4
(9/10, incl. correcting the stale 4.2 tag), Phase 5 (3/10, incl. correcting the stale 5.1 tag), Phase 6
(5/10, incl. catching a `mail.thread` field-shadowing near-miss on 6.3), Phase 7 (5/10, incl. finding
and fixing a real bug where Phase 3.7's own team-routing was silently broken via the generic data-access
path). 4 general Odoo gotchas logged to `Odoo-Mistakes.md` this session.

**Test count progression this session**: 132 → 137 → 140 → 142 → 145 → 149 → 152 → 155 → 158 → 162 → 166
→ 170 → 172 → 174 → 176 → 182 → 187 → 190 → 194 → 197 → 200 → 204 → 208(1 fail, fixed) → 213 → 216 → 221
→ 223 → 224 → 229 → 233 → 241 → **249**, all passing, full regression after every single item across
all 7 phases worked this session.

## Dev server
Running on port 1900 (`-d pways_ai_callcenter`), separate from the unrelated systemd Odoo 19 instance on
port 8069/db `default`. Test runs used a separate one-off process on port 8169 rather than touching the
running dev server. **Not restarted since Phase 4** — Phase 5, 6, 7, and 8's new models/fields/menus
aren't live in the running UI yet (WhatsApp Templates, 24h window field, Escalated Queue kanban, Take
Over button, smart buttons, ticket categories, auto-close cron, CRM stage intent routing, partner 360
view, server-actions-on-escalate, rate limiting, VIP queue priority, bulk retry, follow-up crons,
abandoned-chat recovery, automation rules, outbound webhooks).

## Not yet done
- **3.6** Appointment/calendar booking, **4.7** visitor pre-chat form (needs live browser), Phase 5's 7
  big items, Phase 6's 4 deferred items, Phase 7's 4 deferred items (7.2 SLA, 7.5 lead scoring, 7.7
  multi-step approval, 7.8 project tasks) — all deliberately scoped out, each would need its own
  conversation. **7.9 (subscriptions) can't be built here at all**, `sale_subscription` doesn't exist in
  this Odoo 19 install.
- Phase 9+ of the roadmap (Analytics — 100% missing, Configuration/multi-tenant, Security/compliance —
  100% missing, Developer/integration API).
- LLM provider dispatch tests for Google Gemini specifically (no tool-calling, zero coverage).
- Real-API embeddings verification (blocked — active provider `opencode` is chat-only).

## Next
1. Restart the dev server if the user wants Phase 5/6/7/8's new stuff live — ask first.
2. Pick the next roadmap phase (9+), one of the deferred items, or the backlog above.
