# HANDOFF — pways_ai_callcenter

**Updated:** 2026-07-20 — Phase 3 (AI engine improvements) complete and committed. Working tree clean,
on `master` (no other branches). `/loop 30m` active, refreshes this file every 30 min or immediately once
real work starts.

## ⚠️ Standing gotcha — always check this before trusting a "tests passed" claim
This module's `tests/__init__.py` only registers test files it explicitly imports — Odoo's test loader
does NOT scan the `tests/` directory for `test_*.py` files. Guard:
`cd tests && for f in test_*.py; do grep -q "import ${f%.py}\$" __init__.py || echo "MISSING: $f"; done`.
(Got bitten by this for hours on 2026-07-16 — full detail in the ledger's top entry from that date.)

## Current branch/git state
Single branch: `master`. No remote configured; local-merge-only by user's choice (2026-07-20). Latest
commit: `959fb60` — Phase 3 batch.

## Roadmap status
**60 DONE / 21 PARTIAL / 67 MISSING of 148 items.** Phase 0, 1, 2 (6/8), and Phase 3 (9/10) all fully
resolved. Full detail: `IMPLEMENTATION_ROADMAP.md`.

## This session's work (2026-07-20), in order
1. Merged the 2026-07-16 task branch into `master` (local only), deleted both task branches.
2. **Phase 2 — Knowledge base**: 2.5 per-team scoping, 2.6 expiry/version, 2.7 bulk CSV import wizard,
   2.8 prompt template picker. 2.3/2.4 skipped (conflict with the markdown-only ingestion decision).
   Found+fixed a real bug: the full-text-search raw SQL bypassed team/expiry scoping entirely.
3. **Phase 3 — AI engine improvements**, 9/10 items (3.6 appointment/calendar booking deferred — bigger,
   more vertical-specific, user chose a dedicated future session):
   - **3.3** Catalog matching now also checks `default_code`/`barcode`, not just `name`.
   - **3.4** Verified empirically (no code needed) that Odoo core's own computed fields already apply
     the customer's pricelist to AI-drafted quotes — the roadmap's "MISSING" tag was stale/unverified.
   - **3.5** New default `create_lead` data-access config (the action was already fully generic).
   - **3.7** Intent-based team routing via `support.team.intent_keys`, falls back to the single fixed
     team when unset.
   - **3.8** Sentiment now stored per AI turn (was conversation-level only); new setting force-escalates
     after N consecutive negative turns.
   - **3.9** Daily LLM call budget cap, atomic date-keyed counter, hands off to human once exceeded.
   - **3.11** Optional LLM-generated handoff summary for agents, reuses existing `_call_llm` plumbing.
   - **3.12** Optional livechat/whatsapp persona addendums to the system prompt.
   - **3.13** New `channel._pways_ai_author_partner()` helper replaces ~7 hardcoded
     `livechat_operator_id` call sites, opt-in via a new setting. Verified live (via `odoo-bin shell`)
     that no self-loop bug exists today before scoping this down — Odoo enforces `livechat_operator_id`
     NOT NULL at the DB level for livechat channels, so the blank-author scenario I initially worried
     about is actually unreachable.
4. **37 new tests** across `test_phase3_engine.py` (new) + `test_quote_pricelist.py` (new) + additions to
   `test_catalog_snippet.py`/`test_data_access.py`. Full regression after every single item, final:
   `0 failed, 0 error(s) of 166 tests`.
5. Restarted the dev server (port 1900) once after Phase 2, `-u pways_ai_callcenter` — not yet restarted
   again since Phase 3, so the running dev server doesn't have Phase 3's new fields/settings live yet.
6. Full ledger detail: `Development/Odoo/Mistakes/pways_ai_callcenter_ledger.md` (top entries).
7. One general Odoo gotcha logged to `Odoo-Mistakes.md`: `res.config.settings` fields with
   `config_parameter=` must be a simple type (boolean/integer/float/char/selection/many2one/datetime) —
   `Text` fields need the manual `get_values()`/`set_values()` pattern instead.

## Dev server
Running on port 1900 (`-d pways_ai_callcenter`), separate from the unrelated systemd Odoo 19 instance on
port 8069/db `default`. Test runs this session used a separate one-off process on port 8169 against the
same DB rather than touching the running dev server — restart needed before Phase 3's new
settings/fields (daily budget cap, personas, intent routing, bot partner, handoff summary) are visible
in the live UI.

## Not yet done
- **3.6** Appointment/calendar booking — deferred, needs its own session (availability logic, timezone
  handling, bigger scope than the rest of Phase 3).
- Phase 4+ of the roadmap (Live Chat experience, WhatsApp/omnichannel, Agent workspace, Ticketing/CRM,
  Automation, Analytics — 100% missing, Security/compliance — 100% missing).
- Agent-facing chat view improvements — user flagged the human support team's web chat view as "not
  optimal" back on 2026-07-16, still deferred; ask for specifics before starting.
- LLM provider dispatch tests for Google Gemini specifically (no tool-calling, zero coverage).
- Real-API embeddings verification (blocked — active provider `opencode` is chat-only).

## Next
1. Restart the dev server if the user wants Phase 3's new settings live (daily budget cap, personas,
   intent routing team field, bot partner identity, handoff summary) — ask first.
2. Pick the next roadmap phase (4+), the deferred 3.6, the agent-chat-view follow-up, or the backlog above.
