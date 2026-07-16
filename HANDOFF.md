# HANDOFF — pways_ai_callcenter

**Updated:** 2026-07-16, idle — no code changes yet this session. All 2026-07-15 work below still stands
unchanged. This session so far: a `/start-work` was begun but interrupted before AC/DoD was captured (no repo
existed yet — user chose "git init now" when asked, but init hasn't happened, no task/branch created), then the
user pivoted to an exploratory question (see below). `/loop 30m` active — refreshes this file every 30 min or
immediately once real work starts.

## This session's exploratory discussion (no code changed)
User asked whether there's a way to give the AI knowledge-base context **without a vector database** (follow-up
to the 2026-07-15 self-hosted-embeddings discussion below). Verified against live code (not just memory) via an
Explore agent — confirmed current state of `models/knowledge_chunk.py`, `knowledge_document.py`,
`res_config_settings.py`, `ai_engine_prompt.py`, `data_access.py`/`ai_engine_llm.py`:
- **Keyword scoring** (`ilike`+token overlap) — on by default, no vector DB, no external key.
- **Embeddings+cosine similarity** (built 2026-07-15) — confirmed NOT pgvector, just a `Text` field storing
  JSON, pure-Python cosine math. Off by default; needs a *separate* embeddings API key (`ai_cc_embedding_*`
  settings) — this is the piece that has an external dependency, not the storage.
- **LLM-as-judge reranking** (built 2026-07-15) — off by default (`ai_cc_knowledge_llm_rerank_enabled`), no
  vector DB, no separate key, reuses the existing chat LLM. Recommended as the answer to "no vector DB" —
  zero new infra/cost beyond one extra LLM call per message.
- **Agentic tool-calling** (`search_customer_data`) — already on whenever any data-access config exists.
- Proposed but **not built**: Postgres full-text search (`tsvector`/`to_tsquery`) as a native, zero-dependency
  middle ground between keyword and embeddings — mentioned as the next cheapest option if LLM-reranking proves
  insufficient.
- **Left open, waiting on user**: whether to flip `ai_cc_knowledge_llm_rerank_enabled` on and verify live, or
  go deeper on the full-text-search option first. Not yet decided.

## Full session summary — every plan item done
Plan file: `/home/kashyap/.claude/plans/so-what-i-want-tender-milner.md` (approved). Every item now complete:

- **Items 1+2** (catalog fix + live Odoo data): `Personal/Tasks/2026-07-15-catalog-fix-live-data-sources.md`
- **Items 5+6** (knowledge tags + semantic search, no pgvector): `Personal/Tasks/2026-07-15-semantic-search-knowledge-structure.md`
- **Item 7** (agentic tool-calling): `Personal/Tasks/2026-07-15-agentic-tool-calling.md`
- **Bonus: LLM-as-judge reranking** (no separate embeddings key needed): `Personal/Tasks/2026-07-15-llm-reranking-knowledge-search.md`
- **Items 3+4** (knowledge content + system prompt templates, filled with fictional test content
  "Northwind Gadgets" per user request): `Personal/Tasks/2026-07-15-items-3-4-content-templates.md`

All Status: Done, all with real regression test coverage, most with real live `opencode` API verification (not
just mocks) — the active provider in this dev DB made genuine end-to-end checks cheap all session.

## Biggest finding this session: real content upload surfaced a genuine chunking bug
Uploading real multi-section content for items 3+4 immediately exposed that `content_type="text"` knowledge
documents never actually chunked by `## Heading` the way the module's own on-screen format help promises —
they silently fell back to blind 2000-character-window slicing that mixes unrelated topics together. A
10-section policy document collapsed into 2 diluted blobs. **Fixed**: new `_build_chunks_from_headings` in
`knowledge_document.py`, one chunk per heading, falls back to the old behavior only for heading-less documents.
Found *because* real content was uploaded and inspected — no existing test had caught this since all prior
"text" content-type tests used short single-section documents where the bug was invisible.

**Second-order finding**: persisting that same real test content (deliberately not rolled back, so the user
can browse/test it in the Odoo UI) broke 2 pre-existing tests that implicitly assumed a near-empty knowledge
base. Fixed by isolating those tests (deactivate other active docs for the test's duration), not by removing
the user's content — correct direction, since production systems accumulate real content over time and tests
shouldn't be fragile to that. **Standing risk, not fully audited**: other `search_relevant`-calling tests could
hit the same issue later as more content gets added — grep `search_relevant\|find_best_match\|find_qa_match`
across `tests/*.py` if a mystery test failure shows up.

Both findings logged in full detail: `Development/Odoo/Mistakes/pways_ai_callcenter_ledger.md`.

## Current dev DB state
- `pways_ai_callcenter.system_prompt` is set to the filled Northwind Gadgets system prompt (casual/upbeat
  brand voice) — **not the module's original generic default** — if testing something unrelated to this
  content, be aware the AI's persona has changed from earlier in the session.
- Two real Knowledge Documents exist: "Northwind Gadgets — Company Policies" (10 chunks) and "Northwind
  Gadgets — FAQ" (5 chunks).
- Templates (both blank-placeholder originals and this filled example) live in the module at `templates/`.

## Not yet done (unrelated, deferred from prior sessions)
- LLM provider dispatch tests for Google Gemini specifically (no tool-calling, and no dedicated test coverage
  at all) and queue/cron retry-logic tests.
- Mocking the real LLM API calls in the pre-existing test suite (makes some test classes slow/costly).
- Real-API embeddings verification for item 6 specifically, if a genuine embeddings-capable key ever becomes
  available (opencode is chat-only, can't test that one item).

## Dev server
Running on port 1900, confirmed 200 on `/web/login`.

## Post-completion discussion: self-hosted embeddings explored, explicitly deferred
After all 7 items shipped, user asked a series of "what if we allow external dependencies" questions about
semantic search (local embedding model vs. API key, resource weight, how the vector DB fits into the pipeline).
Fully answered — recommended stack if ever built: `fastembed` + `BAAI/bge-small-en-v1.5` (ONNX, avoids full
PyTorch) for embedding generation, `pgvector` on the same Postgres instance (not a separate vector-DB service)
for storage/search. Concrete resource numbers given: ~200-400MB install, ~200-500MB RAM, tens of ms per text on
CPU, no GPU needed. **User confirmed twice: still exploring, not building this yet.** Full detail saved in two
places for durability: the plan file's "Explicitly not recommended right now" section, and vault memory
`session_ai_context_plan.md` (`/home/kashyap/.claude/projects/-home-kashyap-odoo-v19-pways-ai-callcenter/memory/`).

Also saved to vault memory this session: a new `user_exploratory_style.md` memory documenting how the user
likes concepts explained during exploratory (non-coding) discussion — concrete numbers, expect iterative
follow-up questions, plain language, different mode from his default speed/terse coding preference.

## Next
All planned work is done and nothing is in-progress or blocked. Waiting for the user's direction — could be:
real (non-test) company content to replace the Northwind placeholder, greenlighting the self-hosted embedding
approach (would need a non-Odoo.sh deployment decision first), further testing/exploration of what's built, or
something entirely new.
