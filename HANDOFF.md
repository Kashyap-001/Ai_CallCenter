# HANDOFF — pways_ai_callcenter

**Updated:** 2026-07-16, idle — Phase 0 and Phase 1 both fully complete, waiting on user for next
direction and a commit decision. `/loop 30m` active, refreshes this file every 30 min or immediately once
real work starts.

## ⚠️ Read this before trusting any "verified"/"tests passed" claim elsewhere in this project's history
5 new test files created earlier this session were never added to `tests/__init__.py`, so Odoo's test
loader silently never ran them for hours, across ~6 separate "fixed and verified" claims. Now fixed — see
"This session's work" below and the ledger's top entry for full detail. **Always confirm a new test file
appears in `tests/__init__.py` before trusting a "0 failed" result.**

## Current branch/git state
Repo: `git init`'d this session (2026-07-16) — module had zero git history before today. All work has
been on one branch: `task/20260716-escalation-confidence-fix`. Commits so far:
1. `cd15af8` — full-text search (on its own branch, `task/20260716-postgres-fulltext-knowledge-search`)
2. `199dc72` — escalation/confidence fix
3. `1bf63a4` — 3 real bugs: data leak, false-positive keyword match, chatbot handoff error handling
4. `712ca75` — broken icon + missing base_setup dependency
5. `4f21948` — Phase 0 completion (queue locking, WhatsApp enable check)
6. `37337c3` — roadmap/handoff doc updates
7. **Uncommitted right now**: the entire Phase 1 batch (10 items) + the test-registration fix + the
   full-text-search relevance bug fix + several other real bugs the fixed test registration surfaced.

## This session's work, roughly in order (all verified live, not just via tests)

1. **Native Postgres full-text search** — committed. (Later discovered to have a real relevance bug, see
   item 8 below — fixed same session, just not yet committed as part of this second fix.)
2. **Roadmap reconciliation** — `IMPLEMENTATION_ROADMAP.md` rewritten with real per-item status.
3. **Escalation/confidence bug fix** — committed.
4. **3 real bugs**: anonymous-guest data leak (SECURITY), false-positive knowledge match ("check my
   orders" hijacked by an unrelated Pricing chunk), chatbot handoff had no error handling. Committed.
5. **Icon + base_setup dependency fixes**. Committed.
6. **Phase 0 completion**: queue race condition (`FOR UPDATE SKIP LOCKED`), WhatsApp enable check.
   Committed.
7. **Phase 1 — all 10 items**, done at user's request ("1" → "fix all one by one"):
   categories, rich-text replies (Html field, safe since delivery already strips to plain text),
   configurable LLM timeout, answer cache (deliberately narrow — only `general_question`+`none`-action
   replies, never customer-specific data), closing message, offline/business-hours message
   (`resource.calendar`, added to manifest depends), promote-to-quick-answer, direct-lookup hard bypass
   (deliberately narrow — only bare reference numbers), quick-reply chip buttons (new frontend JS,
   `quick_reply_patch.js`/`.xml`), multi-language quick answers (`translate=True`).
8. **CRITICAL: found and fixed the test-registration gap** (see warning above) — this surfaced 9 real
   failures, most importantly a genuine full-text-search relevance bug live since commit #1: realistic
   multi-word queries were silently failing because `plainto_tsquery` ANDs every word using Postgres's
   own stopword list, not this module's custom one. Fixed by reusing `_tokenize_query` (OR-joined). Also
   fixed: raw-SQL-doesn't-see-uncommitted-ORM-writes (added `flush_all()` in two places), a real
   `set_param("", ...)` deletes-the-row footgun (added a proper enabled/disabled boolean instead of
   relying on blank text), plus several test-only bugs (Odoo 19 field renames, `ir.ui.menu.search()` not
   enforcing visibility, `TransactionCase` forbidding `cr.commit()`).
9. **Deferred at user's request**: agent-facing chat view improvements (Phase 6 territory) — user flagged
   the human support team's web chat view as "not optimal," confirmed this is a separate follow-up, not
   part of Phase 1.

Full technical detail on everything: `Development/Odoo/Mistakes/pways_ai_callcenter_ledger.md` (read the
TOP entry first — the test-registration one — before any earlier entry).

**Test suite progression**: 83 → 85 → 89 → 92 → 94 (all these counts were under-reporting due to the
registration bug) → **126 real tests, 0 failed, 0 error(s)**, confirmed via a loop checking every
`tests/*.py` file has a matching `__init__.py` import.

## Roadmap status
**47 DONE / 28 PARTIAL / 73 MISSING of 148 items.** Phase 0 (Stability) and Phase 1 (Quick Answers) are
both 100% complete. Full detail: `IMPLEMENTATION_ROADMAP.md`, vault memory
`project_roadmap_reconciliation.md`.

## Not yet done (unrelated, deferred from prior sessions — still open)
- LLM provider dispatch tests for Google Gemini specifically (no tool-calling, zero test coverage).
- Mocking the real LLM API calls in the pre-existing test suite (some classes are slow/costly).
- Real-API embeddings verification (blocked — this dev DB's only provider, `opencode`, is chat-only).
- Agent-facing chat view improvements (Phase 6, explicitly deferred this session — ask user for specifics
  on what feels "not optimal" before starting).

## Dev server
Running on port 1900, confirmed 200 on `/web/login`. Restarted many times this session — always ask
before killing it; the user sometimes restarts it manually too. Watch out: one live-verification shell
script this session briefly left `pways_ai_callcenter.enabled = False` in the DB before being caught and
reset — always double check config state left behind by verification scripts before handing back control.

## Next
1. **Commit the huge uncommitted batch** — Phase 1 (10 items) + the test-registration fix + the
   full-text-search relevance fix + the closing-message boolean fix, all verified live and via the full
   (now-actually-running) test suite. Probably worth 2-3 separate commits given the size (e.g. one for
   the test-registration + bug-fixes-it-surfaced, one for the Phase 1 feature batch) rather than one
   giant commit — ask the user's preference.
2. **Agent chat view improvements** (Phase 6) — deferred, need to ask what specifically feels
   non-optimal about the current support team web chat view before starting.
3. After that: Phase 2+ of the roadmap, or the real deferred backlog above.
