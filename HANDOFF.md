# HANDOFF — pways_ai_callcenter

**Updated:** 2026-07-20 — Phase 2 (Knowledge base) complete and committed. Working tree clean, on
`master` (no other branches). `/loop 30m` active, refreshes this file every 30 min or immediately once
real work starts.

## ⚠️ Standing gotcha — always check this before trusting a "tests passed" claim
This module's `tests/__init__.py` only registers test files it explicitly imports — Odoo's test loader
does NOT scan the `tests/` directory for `test_*.py` files. Guard:
`cd tests && for f in test_*.py; do grep -q "import ${f%.py}\$" __init__.py || echo "MISSING: $f"; done`.
(Got bitten by this for hours on 2026-07-16 — full detail in the ledger's top entry from that date.)

## Current branch/git state
Single branch: `master`. No remote configured (confirmed empty `git remote -v`); `gh` is authenticated
as `Kashyap-001` but the user explicitly chose local-merge-only, no GitHub repo, when asked on
2026-07-20. Latest commit: `1181fee` — Phase 2 batch. Task branches from the 2026-07-16 session were
merged in and deleted same day at user's request.

## Roadmap status
**51 DONE / 27 PARTIAL / 70 MISSING of 148 items.** Phase 0 (Stability), Phase 1 (Quick Answers), and
Phase 2 (Knowledge base, 6/8 — the other 2 skipped by deliberate design) are all fully resolved. Full
detail: `IMPLEMENTATION_ROADMAP.md`.

## This session's work (2026-07-20)
Continued straight from the 2026-07-16 session (Phase 0+1 already done/committed at start of this one).
1. Merged `task/20260716-escalation-confidence-fix` into `master` (local only), deleted both task
   branches at user's request.
2. **Phase 2 — Knowledge base**, 4 items built, 2 skipped:
   - **2.5 Per-team knowledge scoping**: `team_id` m2o on `knowledge.document`. New shared
     `_availability_domain()` helper in `knowledge_chunk.py` centralizes company+team+expiry filtering
     across all 5 ORM search entry points.
   - **2.6 Versioning & expiry**: `expiry_date`/`version` fields; expired docs auto-excluded everywhere.
   - **Real bug found while wiring 2.5/2.6**: `_fts_scores()` (the raw-SQL full-text-search path from
     2026-07-16) completely bypassed the ORM domain — it only filtered `company_id`, so a team-restricted
     or expired document's chunk could still surface via the FTS-only-match path. Fixed by adding the
     same conditions directly to the raw SQL. Same bug class as the 2026-07-16 anonymous-guest-data-leak
     fix (secondary/bypass path not covered by the primary check).
   - **2.7 Bulk CSV import**: new `wizards/knowledge_qa_import_wizard.py` — thin CSV→markdown translator
     that feeds the *existing* Q&A markdown pipeline, no new extraction logic. Export needs no code —
     Odoo's native list-view export already covers it.
   - **2.8 Prompt template picker**: 3 canned system-prompt presets (generic/retail/support) + "Apply
     Preset" button in Settings.
   - **2.3 (website/URL ingestion) and 2.4 (PDF/DOCX) deliberately skipped** — both conflict with the
     2026-07-14 standing decision that knowledge ingestion is markdown-only by design (HTML/PDF parsing
     was explicitly deleted, not deferred). Confirmed with user via AskUserQuestion before touching
     anything, rather than assuming either direction.
3. **14 new tests** across 3 new files (`test_knowledge_scoping.py`, `test_knowledge_qa_import.py`,
   `test_prompt_templates.py`), all registered in `tests/__init__.py` immediately (per the gotcha above).
   Full regression after every sub-step, final: `0 failed, 0 error(s) of 140 tests`.
4. Full ledger detail: `Development/Odoo/Mistakes/pways_ai_callcenter_ledger.md` (top entry).

## Dev server
Running on port 1900 (`-d pways_ai_callcenter`), separate from the unrelated systemd Odoo 19 instance on
port 8069/db `default`. This session's `-u`/`--test-enable` runs used a separate one-off process on port
8169 against the same `pways_ai_callcenter` DB rather than touching the running dev server — no restart
needed, no risk to the user's own session. The dev server's in-memory registry won't know about the new
`team_id`/`version`/`expiry_date` fields or the new wizard until it's restarted.

## Not yet done
- Phase 3+ of the roadmap (AI engine improvements, Live Chat experience, WhatsApp/omnichannel, Agent
  workspace, Ticketing/CRM, Automation, Analytics — 100% missing, Security/compliance — 100% missing).
- Agent-facing chat view improvements (Phase 6) — user flagged the human support team's web chat view as
  "not optimal" back on 2026-07-16, still deferred; ask for specifics before starting.
- LLM provider dispatch tests for Google Gemini specifically (no tool-calling, zero coverage).
- Real-API embeddings verification (blocked — active provider `opencode` is chat-only).

## Next
1. Restart the dev server (port 1900) if the user wants to see the new fields/wizard live in the UI —
   not done this session, ask first per standing practice.
2. Pick the next roadmap phase, or the agent-chat-view follow-up, or the deferred backlog above.
