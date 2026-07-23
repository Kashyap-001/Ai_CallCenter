# HANDOFF — pways_ai_callcenter

**Updated:** 2026-07-23 (later still) — real bug-hunting session driven entirely by the user live-testing
the chat widget, not code review. Full detail in the ledger's new top entry
(`Development/Odoo/Mistakes/pways_ai_callcenter_ledger.md`). Summary:

1. **`INSTALL.md`** (new file) — full step-by-step install guide, 14 steps, prereqs through go-live.
2. **Escalation-on-low-confidence investigated** — confirmed working as designed (confidence 0.4 <
   threshold 0.55), not a bug. Real root cause underneath it: catalog had **0 saleable products** at the
   time, so the AI had nothing concrete to answer from. User asked me to add test products — added 5
   (`Wireless Keyboard - Standard/Pro`, `Gaming Mechanical Keyboard RGB`, `Wireless Mouse`,
   `USB Webcam 1080p`, all `sale_ok=True`), committed live to the `pways_ai_callcenter` DB.
3. **Real hallucination bug found**: with the catalog still empty, the AI invented specific product
   details ("home office and gaming, standard and Pro variants") not present in any data source. Fixed
   `engine_constants.py`'s `DATA GROUNDING` block with an explicit BAD/GOOD example (same technique that
   already worked for the earlier "skips facts" fix). Verified live: no longer invents specifics on a
   trap case (smart plugs), correctly uses real catalog data once it exists (keyboards, confidence 0.95).
4. **Real bug: quotes never created a CRM lead.** Added `_create_lead_for_quote` — fires once per
   conversation after a successful quote, reuses the existing generic `create_lead` data-access
   mechanism rather than adding a new one.
5. **Real bug: the standalone `create_lead` action almost never fired** for genuine buying interest
   ("I want to buy keyboard, what do you have?" → `action: none`). Tightened
   `data_access_create_lead`'s `prompt_description` to be directive rather than descriptive — updated
   both the XML (fresh installs) and the live DB record directly (it's inside a `noupdate="1"` block, so
   `-u` alone wouldn't have picked up the XML change).
6. **Real bug found immediately while re-verifying #5**: once the model started actually choosing
   `create_lead`, an incomplete `create_vals` (missing required `name`) crashed with
   `psycopg2.errors.NotNullViolation` — uncaught, would have taken down the whole message. Added the
   same `setdefault` safety-net pattern the `create_ticket` branch already had.
7. **New tests**: `tests/test_lead_generation.py` (3 tests, registered in `tests/__init__.py`). Full
   regression: `0 failed, 0 error(s) of 284 tests` (isolated `test_pways_grounding` DB, now dropped).
8. **Dead-file audit done** (user asked) — module is clean, every file wired in. Only find: 2 stale
   `__pycache__` `.pyc` files with no matching `.py` source (confirms `ai_engine_embedding.py` and
   `logging_mixin.py` were renamed/merged away in earlier sessions) — harmless, gitignored, now cleaned
   (`find . -name __pycache__ -exec rm -rf {} +`, ran, 0 remain).

**Also confirmed for V1-readiness (earlier same session)**: user will bring their own paid/good LLM
provider for real deployments, so the free-tier ~30% empty-response ceiling logged 2026-07-22 is not a
V1 blocker.

**Working tree has real uncommitted changes** — `engine_constants.py`, `ai_engine.py`,
`ai_engine_prompt.py`, `data/data_access_data.xml`, `tests/test_lead_generation.py` (new),
`tests/__init__.py`, `INSTALL.md` (new). `master` still at `52b3358`. **Next Claude / next turn: ask the
user if they want these committed** — nothing has been committed yet this session.

---

**Updated:** 2026-07-22 (later still) — empty-content-retry fix committed (`a256d0b`). User then asked to
stress-test the embedding feature with the same rigor. Found and fixed a real live-data gap (not a code
bug): all 15 real knowledge chunks had **zero embeddings generated**, despite the feature showing
"enabled" in Settings — they predate the local-embedding setup and nothing ever ran the regenerate
action. Fixed live (ran `action_regenerate_embeddings()` for real, committed to DB, not a test rollback).
Then ran an 18-query paraphrased stress test directly against `search_relevant()` — **18/18 correctly
surfaced the right chunk in the top 2 results**, including a deliberately unanswerable trap query that
correctly didn't force a false match. Minor nuance (not a bug): raw top-1 isn't always the single best
chunk, but the real pipeline uses an 8-chunk shortlist + LLM rerank, so this doesn't reach the customer.
**Follow-up, real root-cause fix (user correctly pushed back on the live-data-only patch)**:
`res_config_settings.py`'s `set_values()` now backfills embeddings for any pre-existing knowledge chunk
missing one (or embedded under a stale provider/model) whenever embeddings get enabled/saved — not just
pre-warming the model for content added afterward. 2 new tests (`test_local_embedding_provider.py`, now
12), full regression `0 failed, 0 error(s) of 281 tests`. Committed as one commit alongside this file.
Full detail in the ledger's new top entry.

---

**Previous update, 2026-07-22:** **🔧 IN PROGRESS, not yet committed** (now committed as `a256d0b`): real production bug
found live by user — "what can you help me with?" got hard-escalated to a human with the generic
"Sorry, I couldn't process that" fallback. Root cause confirmed via raw HTTP diagnostics against the
live provider (NOT a code/prompt bug): the active LLM provider (`opencode`/`deepseek-v4-flash-free`, a
FREE reasoning model) returns a genuinely empty `content` field a large fraction of the time
(`finish_reason: "stop"`, real token usage, `reasoning_content` populated, `content` empty) —
`_parse_json_reply` can't parse `None`/empty text, falls back to the hardcoded escalate message. Ruled
out: JSON malformation (raw text is always either fully empty or valid JSON, never almost-valid),
token-budget exhaustion (diagnosed the exact 3 failing messages from a stress run with `max_tokens` at
both 4096 and 8192 — all 6 calls succeeded with `reasoning_tokens` well under budget, e.g. 899/4096 max
seen — so it is NOT a budget problem). This is genuine, non-deterministic, bursty provider-side flakiness
on the free tier.
**Fixes applied so far** (`models/ai_engine_llm.py`, uncommitted):
1. Explicit `max_tokens=4096` (OpenAI-compatible path) / `maxOutputTokens=4096` (Gemini) — necessary
   but NOT sufficient alone (confirmed empirically).
2. Retry-on-empty-content: `EMPTY_CONTENT_RETRIES=4` class attr + `_call_until_nonempty()` wrapper in
   `_openai_compatible_chat`, same pattern inline in `_call_google`. 30-message stress test went from
   9/30 → 15/30 with retries=2 (still only 50%, reported to user as "not good enough").
3. **Latest addition**: short growing backoff (`time.sleep(0.5 * (retry+1))`) between retries — the
   failures cluster in bursts (multiple consecutive identical calls all empty), so firing again instantly
   likely lands in the same bad window; backoff gives the gateway a chance to clear. **Not yet verified**
   — a 10-message stress test with backoff is running as of this checkpoint
   (`scratchpad/backoff_result.log`), first background run was killed early by too-short a timeout (130s),
   re-launched with a longer window.
**Test methodology note**: the stress-test script's "FAIL" counting is slightly wrong — it counts ANY
`action == "escalate"` as a failure, but "I want to speak to a manager" correctly escalating is NOT a
bug. Real failures are specifically empty/unparseable `content`, not every escalation.
**Backoff result confirmed**: did NOT meaningfully change the underlying rate — two separate 10-message
runs with retries=4+backoff both showed ~3/10 genuine empty-content failures (same ballpark as before).
**Full test suite re-confirmed clean**: `0 failed, 0 error(s) of 279 tests` (added
`tests/test_empty_content_retry.py`, 2 tests, mocking `requests.post` directly to cover the retry/backoff
logic — was 277 before this fix). Ledger updated (brain-sync skill isn't registered in this session, so
the ledger was written directly per the project's documented fallback). **Final honest conclusion given
to the user**: retries+backoff are a real, validated improvement worth keeping, but this is a hard
reliability ceiling on the free `deepseek-v4-flash-free` tier — genuine empty-content rate stays ~30% even
after 4 retries with backoff. The real fix for production reliability is switching the active provider to
a paid/more reliable one; that's a cost decision for the user, not something further retries can solve.
**Not yet committed** — pending user confirmation this is an acceptable stopping point (or a decision to
switch providers) before committing `models/ai_engine_llm.py` + the new test file + this file.

---

**Previous update, 2026-07-22 (earlier same day):** **✅ Audit fix plan COMPLETE and committed. Module version reset to
`19.0.1.0.0` for the first real release** (was `19.0.2.31.0` after many incremental dev bumps), also
committed. Two commits this session: `e545d68` (local embedding feature + prompt fix + all 35 audit
findings, 46 files) and `5c572c5` (version reset). Working tree clean. User asked me to free port 1900
(I stopped my own dev-server process) and is now running their own Odoo instance on it (`pts/0`, pid
43300 as of this check) — **do not start/stop the dev server on port 1900 without checking first**, it's
their session now, not mine. On `master` (no other branches, not pushed anywhere). `/loop 30m` active
(cron job `b2837be7`).

**User asked "is V1 ready to release?"** — gave an honest answer: functionally yes (all 35 findings
fixed, 277 tests passing, frontend verified live), but flagged that the two originally-deferred V2
security items (no row-level `ir.rule`, plaintext API keys — both re-verified still true) remain open by
design, plus release-mechanics items (version bump — now done; changelog — not done; real Odoo.sh
`requirements.txt` build — never tested, only local). User chose to reset the version now; other items
not yet requested.

## 2026-07-22: Phase 6 frontend JS — now FULLY verified live (was partial, now complete)
User asked for the frontend check to actually be done properly. Found the real reason the earlier
headless-Chrome click failed: the Live Chat widget mounts inside a **Shadow DOM**
(`.o-livechat-root`'s `.shadowRoot`), invisible to plain `document.querySelector` — not an OWL/event
quirk as first assumed. Redone correctly by querying through the shadow root: opened the widget, clicked
through the chatbot's option menu into "Ask our AI assistant" (the exact `forward_ai` step
`chatbot_patch.js` patches), typed a real question, got a real AI reply, and **caught the typewriter
animation genuinely mid-tick** (one poll showed text cut off mid-word, the next showed it complete with
quick-reply chips attached). Zero console errors/exceptions across the whole flow. All three Phase 6
fixes (M16 null-guard, M17 bounded Set, L6 mid-animation stop-check) confirmed working in the actual
running app — no manual check needed after all. Reusable note for future sessions: any headless-Chrome
verification of this widget needs `.shadowRoot` queries, not plain `document.querySelector`.

## 2026-07-22: Audit fix plan — ALL 8 PHASES COMPLETE
Plan: `~/.claude/plans/pways-ai-callcenter-audit-fix-plan-2026-07-22.md` (all phases marked done).
Phases 1-5 detailed further down this file; **Phases 7-8 summary** (Phase 6 detailed above):
- **Phase 7 (test coverage)** — new `test_llm_provider.py`, a real-dispatch test for automation
  server_action rules, direct tests for reply-chunking/typing-delay, one more isolation-gap closed.
  **Found and fixed a real, previously-undiscovered bug along the way**: `ai.callcenter.llm.provider`'s
  `_check_single_active` constraint made switching the active LLM provider via `action_set_active()`
  always fail whenever a second provider record existed — verified live via `odoo-bin shell` both before
  (raised `ValidationError`) and after (correctly switches) the fix. Root cause: the constraint validated
  synchronously before the model's own self-healing `_deactivate_siblings()` logic got a chance to run.
  Fixed by removing the redundant/conflicting constraint. New general Odoo lesson logged.
- **Phase 8 (LOW cleanup)** — deleted the dormant deprecated `body_text` field, added a minimal form view
  + `company_id` visibility for support categories, confirmed the Google Gemini gap is still accurately
  documented (no code change needed).
Full narrative detail for every fix: `Development/Odoo/Mistakes/pways_ai_callcenter_ledger.md`'s top
entries (2026-07-22).

## Next steps now that the fix plan is done and fully verified
1. **Nothing has been committed to git yet** — ask the user if/how they want to commit this (one big
   commit, per-phase commits, etc.) before doing so.
2. No other open verification threads — everything is confirmed working live.
3. Pick up wherever else the user wants to go next (roadmap Phase 9+, the embedding feature's real-API
   verification, etc.).

## 2026-07-22: Phase 5 detail (H2 multi-company + M1 decision)
Plan: `~/.claude/plans/pways-ai-callcenter-audit-fix-plan-2026-07-22.md`.
**Phase 5 highlights**:
- **H2 (multi-company context resolution)** — root cause traced and fixed: `ai.callcenter.queue` gained
  a `company_id` field capturing whichever company was correctly active when a message arrived;
  `_cron_process_queue` now reactivates that exact company via `with_company()` before processing,
  cascading to every downstream company-scoped lookup with no need to thread `company_id` through
  dozens of functions. **Real-verified**: created a genuine second company + company-scoped LLM
  provider via `odoo-bin shell`, confirmed a queue job under that company resolves ITS provider, not the
  default company's.
- **M1 (internal notes exposure)** — flagged to the user per the plan rather than silently changed; user
  delegated to "best for the module." Made it opt-in/off-by-default for new installs via a new setting
  (`ai_cc_partner_notes_access_enabled`), while leaving this dev DB's already-active config completely
  undisturbed — an admin can now also toggle the exposure on/off live via Settings, not just at install
  time (previously the only way to change it was directly editing the data-access record).
One real bug caught immediately by the test suite while implementing Phase 4 (not found by review):
tried to `|`-union `sale.order`/`support.ticket`/`crm.lead` recordsets in a new defense-in-depth check —
Odoo raises `TypeError: inconsistent models` even when both sides are empty, unlike plain Python sets.
Fixed by collecting display names into a list instead; logged as a new global Odoo lesson. Full narrative
detail for every fix: `Development/Odoo/Mistakes/pways_ai_callcenter_ledger.md`'s top two entries
(2026-07-22).
**Not yet started**: Phase 6 (frontend JS — needs live browser verification, not just the Python suite),
Phase 7 (test coverage additions), Phase 8 (remaining LOW cleanup).
**Not yet started**: Phase 5 (H2 — multi-company context resolution, the biggest/riskiest, root cause
already traced precisely in the plan doc), Phase 6 (frontend JS, needs live browser verification not just
the Python suite), Phase 7 (test coverage additions), Phase 8 (remaining LOW cleanup).

## 2026-07-22: Real bug found via live testing — LLM skipped policy facts before asking a follow-up question
User live-tested the chat with "i am not happy with what i got can i get refunde" and got a generic,
fact-free reply. Investigated with real evidence (not assumption): re-ran the exact query's retrieval —
confirmed the real local embedding model correctly surfaced the Returns & Refunds policy chunk, and the
LLM's own internal `full_answer` (stored, not customer-facing) correctly restated the real policy —
proving retrieval was NOT the problem. The customer-facing `reply` field specifically dropped all the
facts and jumped straight to asking for an order number. Root cause: `deepseek-v4-flash-free` (the active
free/lightweight LLM via opencode) not fully complying with the existing "reply must be complete" prompt
instruction. **Fix**: tightened `models/engine_constants.py`'s `RESPONSE_SCHEMA_INSTRUCTIONS` with an
explicit BAD/GOOD example pair — few-shot examples land better with lighter models than abstract wording.
**Re-verified for real**, same exact message via the Test Wizard: new reply states the real 30-day
refund policy first, then asks for the order number. **Broadly re-tested across 9 different message
types** (shipping, warranty, payment-decline, contact/hours, plain greeting, meta/capability question,
safety escalation, product/quote question) — fix generalizes correctly: real facts surface for policy
questions, no fake/forced facts get invented for greetings or meta questions. One minor, separate
observation (not caused by this fix): "when can I reach a real person" retrieved the Escalation-policy
chunk instead of Contact & Hours — a legitimate retrieval-ambiguity edge case, not touched.
**2 real test-isolation bugs found and fixed while re-running the suite**: `test_semantic_search.py`
never set the new `embedding_provider` field (assumed the "api" default, broke once the shared dev DB had
"local" persisted from this session's own live demo) — fixed by setting it explicitly.
`test_llm_rerank.py` never touched `embedding_enabled` at all — with the shared DB's embeddings now on,
its own throwaway test chunks started getting real embeddings generated, silently changing candidate
ordering it never anticipated — fixed by explicitly disabling embeddings in that test's setup, matching
this project's established isolation pattern. Full detail:
`Development/Odoo/Mistakes/pways_ai_callcenter_ledger.md`'s top entry (2026-07-22).

## 2026-07-22: Local embedding model feature — DONE
- **Files touched**: `requirements.txt` (new, `fastembed==0.8.0`), `models/knowledge_chunk.py` (provider
  branch in `_generate_embeddings_batch`/`_get_embedding_config`, new `_generate_embeddings_local`/
  `_get_local_embedding_model`), `models/res_config_settings.py` (new `ai_cc_embedding_provider` +
  `ai_cc_embedding_model_local` fields, pre-warm-on-save in `set_values()`), `views/res_config_settings_views.xml`
  (provider-conditional UI), `models/knowledge_document.py` + `views/knowledge_document_views.xml` (new
  manager-only "Regenerate Embeddings" button + bulk list action), `tests/test_local_embedding_provider.py`
  (new, 9 tests) + `tests/__init__.py` registration.
- **Real bug caught by manual verification, not the mocked unit tests**: originally shared ONE config key
  (`embedding_model`) between the API and local providers. Live `odoo-bin shell` check against the real
  dev DB (which already had a stale `"text-embedding-3-small"` value from earlier API use) showed
  switching to `local` silently inherited that invalid-for-fastembed model name, embeddings quietly failed
  (caught by existing error handling, logged a warning, fell back to keyword/full-text signals only).
  **Fixed properly**: split into two independent fields/keys — `embedding_model` (API-only, unchanged) and
  new `embedding_model_local` (local-only, defaults to `nomic-ai/nomic-embed-text-v1.5`). New regression
  test locks this in.
- **New Odoo 19 gotcha found + logged globally**: `ir.actions.server`'s group-restriction field is also
  `group_ids`, not `groups_id` — same rename pattern already known for `ir.ui.menu`/`res.users`, now
  confirmed on a third model. Extended the existing `Odoo-Mistakes.md` entry rather than duplicating it.
- **Local dev env note**: `pip install fastembed` needed `--break-system-packages` (no existing venv
  wraps `odoo-bin` here, PEP 668 blocks plain/`--user` installs) — used with explicit user confirmation
  after pre-checking PyPI reachability read-only first. Doesn't affect Odoo.sh, which installs from
  `requirements.txt` in its own build container regardless of this local box's restriction.
- **Verified for real**: `odoo-bin shell`, real fastembed model, genuinely paraphrased query (zero shared
  keywords) correctly matched the right knowledge chunk. Model cache confirmed persisted at
  `<filestore>/<db>/fastembed_cache` (the Odoo.sh-persistent path, not a temp dir). Full regression:
  `0 failed, 0 error(s) of 259 tests` (was 249).
- **fastembed is a LAZY import, not a manifest `external_dependencies` entry** — deliberate, so the whole
  module still installs fine for anyone using only the API provider (or no embeddings at all). Only
  `requirements.txt` lists it, so Odoo.sh can install it for admins who opt into local mode.
- Full detail: `Development/Odoo/Mistakes/pways_ai_callcenter_ledger.md`'s top entry (2026-07-22). Plan
  file (now marked DONE): `~/.claude/plans/make-proper-plane-to-mellow-dongarra.md`.

## 2026-07-22: Fix plan for all 35 audit findings — approved, queued behind the (now-done) embedding feature, NOT yet started
User asked for "a proper plan to fix all this findings" (the audit below). Went through Plan Mode:
verified exact current code (via direct `Read`, not just trusting the audit's prose) for every HIGH and
the trickier MEDIUM findings — H2's root cause, H3's exact escalation state-machine gap, H5's exact
transaction-boundary behavior, etc. — before designing fixes, so the plan reflects real code, not just
the audit's summary. **Plan now saved at
`/home/kashyap/.claude/plans/pways-ai-callcenter-audit-fix-plan-2026-07-22.md`** (moved out of the
combined file above on 2026-07-22) — a real, durable file, NOT session-bound.
**Plan structure** (8 phases, small/safe → biggest/riskiest, each ending with a full test-suite run):
1. Small isolated fixes (H9, H10, H4, H8, L4, M6, M5)
2. Identity/customer-facing correctness (H1 WhatsApp phone exact-match, H7 answer-cache language, M7
   quote product-matching)
3. Knowledge-base/quick-answer logic (M8 fence-aware heading split, M9 score normalization, M10 numeric
   context gate, M11 QA ambiguity check, L1 ReDoS guard, L2 trigger specificity, L3 double-snippet-build)
4. Escalation state machine + transaction boundaries (H3, M3 dead escalate branch in automation_rule,
   H5 quote-rollback-visibility, H6 follow-up-cron per-record commits, M4 webhook timeout)
5. **H2 — multi-company context resolution (biggest, user explicitly confirmed include-in-this-pass
   over defer-to-separate-session)**. Root cause already traced precisely: queue jobs never capture
   `company_id` at creation even though `self.env.company` is already correctly resolved at that moment;
   fix adds `company_id` to the queue model + `with_company()` at cron-processing time — reuses Odoo's
   native multi-company idiom instead of threading company_id through dozens of functions.
6. Frontend JS (M16 null-guard, M17 memory leak, L6 stale timer) — needs live dev-server visual
   verification per this project's UI-change rule, not just the Python test suite.
7. Test coverage additions (M12 llm_provider, M13 automation dispatch real-path test, M14 chunking
   algorithm test, M15 one more isolation-gap instance)
8. Remaining LOW cleanup (L5 delete dormant field, L7 support_category form view, L8 no-op
   confirmation-only)
**Approved** (ExitPlanMode succeeded 2026-07-22, covering both this plan and the embedding feature
together) but **not started** — user asked to implement the embedding feature first, which is now done.
Next session: start Phase 1 of this plan, or confirm with the user first if picking this up cold.

## 2026-07-22: Deep audit — full report saved, no fixes applied yet
Ran a full deep audit (workflow/logic, security/ACLs, knowledge-base search logic, frontend JS + views,
automation/queue/webhooks, test-suite quality) via 6 parallel read-only subagents + a real full
test-suite run (`0 failed, 0 error(s) of 249 tests`, confirms no regressions). **Full report:
`doc/audit_2026-07-22.md`** — 10 HIGH findings (real correctness/security bugs with concrete failure
scenarios, e.g. WhatsApp partner lookup using substring phone match, multi-company context never
resolved to the message's actual company, escalation re-firing every turn when no operator is online,
follow-up crons able to double-send real messages on partial batch failure, an answer-cache language
leak, a quick-answer "contains" trigger bug where "hi" matches inside "history"), plus 17 MEDIUM and 8
LOW findings. Per this project's standing workflow preference, this was report-only — nothing has been
fixed. Doc includes a suggested fix order for when the user says go.

## 2026-07-22 session summary (this session, in order)
1. **"Is this module working?"** — live health check (see V1/V2 section below), no issues found.
2. **"Add to v2"** — V1/V2 scope split written into `IMPLEMENTATION_ROADMAP.md` + memory (see below).
3. **"Anon visitor can't see chat icon"** — investigated live via a genuinely anonymous headless Chrome
   session driven over the Chrome DevTools Protocol (raw websocket, Python `websockets` lib). Confirmed
   the widget mounts correctly in the DOM with zero console errors for a clean anonymous session — **not
   a module bug**. Most likely cause is client-side (stale cached tab, or an ad-blocker/shields blocking
   "livechat"-pattern requests — Brave was observed running on this machine). Told user to confirm browser
   + exact URL used for the "logged out" test. No code changed. Full detail:
   `Development/Odoo/Mistakes/pways_ai_callcenter_ledger.md`'s entry for this date.
4. **"Remove the instant-ack message, it clutters the chat"** — this was already a plain Settings toggle
   (`ai_cc_instant_ack_enabled`), no code needed. Disabled it — but did it via raw `psql UPDATE` first,
   which doesn't invalidate Odoo's `@ormcache` on `ir.config_parameter.get_param()`, so the already-running
   dev server (port 1900) wouldn't have picked it up. Confirmed with user, then **restarted the dev
   server** (same launch command) to apply it — verified HTTP 200 + module still `installed` post-restart.
   New global Odoo gotcha logged to `Odoo-Mistakes.md` + new `Performance_Notes.md` file (first entry) +
   the project ledger.

**Dev server is now current** (restarted today, port 1900) — this supersedes the older "not restarted
since Phase 4" note further down; Phase 5-8's models/menus (WhatsApp Templates, Escalated Queue kanban,
automation rules, webhooks, etc.) should now actually be live in the UI, not just in the DB.

## V1/V2 scope decision (2026-07-22)
User confirmed: **this version (V1) is feature-complete for core operation** — remaining roadmap work
(Phase 5's 7 missing items, Phase 6/7's deferred items, Phase 9 Analytics, Phase 10 multi-tenant,
Phase 11 Security/compliance, Phase 12 dev API) is explicitly deferred to a **V2**. Full detail + the
live-verification evidence is in `IMPLEMENTATION_ROADMAP.md`'s new "V1/V2 scope decision" section (right
after the reconciliation status at the top).
**Two items flagged as V2-priority** (found via live DB checks while confirming V1 is safe to ship, not
just from the doc): **11.6 encrypted secrets** (live API key confirmed stored as plaintext) and
**11.1 record rules** (confirmed zero `ir.rule` rows for any `ai.callcenter.*` model — no per-team
row-level isolation). Tackle these two first when V2 work starts.
Live health check same day: crons active w/ `failure_count=0`, queue has zero stuck/failed jobs, zero
`ai_callcenter_failure_log` entries, module installed cleanly, server responds 200 — V1 confirmed
working, not just "no known bugs."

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
running dev server. **Restarted 2026-07-22** (to apply the instant-ack config fix) — Phase 5-8's new
models/fields/menus (WhatsApp Templates, 24h window field, Escalated Queue kanban, Take Over button, smart
buttons, ticket categories, auto-close cron, CRM stage intent routing, partner 360 view,
server-actions-on-escalate, rate limiting, VIP queue priority, bulk retry, follow-up crons, abandoned-chat
recovery, automation rules, outbound webhooks) should now be live and visible in the UI — not verified by
eye yet, only confirmed the server restarted cleanly with no errors.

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

## 2026-07-22: Exploratory discussion — local embedding models + vector DB (no changes made)
User asked what options exist for a local-embedding-model + vector-DB setup. Recapped the 2026-07-15
decision (memory: `session_ai_context_plan.md`'s "Self-hosted embedding stack" section) rather than
re-deriving: local model generation (e.g. `fastembed` + `bge-small-en-v1.5`, ~200-400MB install, tens of
ms/query on CPU) is realistic and Odoo.sh-safe on its own, but a real vector DB (pgvector or a separate
service) is NOT — Odoo.sh has zero Postgres-extension access, confirmed then. Storage/search would have
to stay the existing brute-force JSON-in-Text-field + Python cosine approach already built for the
external-API embeddings feature; only the vector-generation step would change from API call to local
model call. Asked user whether Odoo.sh is still the deployment target (unresolved — waiting on their
answer) since that decision gates whether real pgvector becomes an option. Purely a discussion, no code
or config touched.

## Next
1. **Audit fix plan is DONE** (all 8 phases, all 35 findings) — see the top of this file. Nothing
   committed to git yet; ask the user how they want to commit before doing so.
2. Phase 6's frontend JS changes still want a manual browser check when convenient (couldn't fully
   verify via headless automation).
3. Otherwise: pick the next roadmap phase (9+), one of the deferred items, the embedding feature's
   real-API verification, or whatever the user wants to tackle next — no other open threads.
