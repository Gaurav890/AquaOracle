# RAG Platform - Project Status

**Last Updated**: September 8, 2026
**Version**: 0.12.0 (Multi-user platform + eval/observability + graph retrieval complete)
**Implementation**: ~95% Complete (core RAG pipeline, now 3-stage); web platform rebuild: all 6 phases done; Eval tab: all 4 phases done; Graph Retrieval: done

---

## Current Status: Core Pipeline, Web Platform, Eval Tab, and Graph Retrieval All Production-Ready ✅

The RAG platform's document processing/retrieval/generation core is **fully operational**. The web frontend has been rebuilt from a single-user Gradio app into a full multi-user platform (real accounts, per-chat + shared document scoping, opt-in OpenAI/Anthropic alongside local Ollama) — see "Web Platform Rebuild" below for the full phase-by-phase history. Every query now produces a structured audit-log row (scope/authority/budget/verification/containment) surfaced in a dedicated Eval tab with per-model comparison and user thumbs up/down — see "Eval & Observability" below. Retrieval is now a 3-stage pipeline (vector search → rerank → graph expansion), following semantic/sequential links between pages without ever crossing a chat's document-scoping boundary — see "Graph Retrieval" (Phase 4) below.

Core pipeline, tested end-to-end with:
- 17 PDFs ingested (~56 MB)
- 6,138 chunks indexed, each with correct per-chunk page **and line** numbers, 100% embedded
- 461 tables and 1,046 figures extracted and persisted (queryable via `MetadataStore.get_tables`/`get_figures`, though not yet part of vector search)
- Full query pipeline verified working, with citations that point to the specific page **and line range** a chunk came from, and that list only the sources an answer actually cites

**Review and build history (five rounds)**:
1. Found and fixed two correctness bugs that had gone unnoticed — vector IDs collided across documents, so search only ever returned results from one of the 17 PDFs, and every chunk was tagged with its entire document's page range instead of its real page.
2. Wired up the previously-decorative `config/*.yaml` files, persisted extracted table/figure content (previously discarded), switched embedding to real batched Ollama calls with honest failure handling instead of silent zero-vectors, and added a unit test suite.
3. Root-caused a batch of embedding failures that round 2's honest-failure handling surfaced: table-of-contents pages full of dot leaders (`....................`) and repeated non-breaking spaces tokenize far less efficiently under `nomic-embed-text`'s tokenizer than under the chunker's size estimate. Added a text-cleaning step that strips this layout noise before chunking.
4. Added line-level citations: chunk size dropped from 1024 to ~300 tokens (so a line range stays tight rather than spanning most of a page), the chunker now tracks each chunk's real line range per page, and retrieval's `top_k`/`top_n` defaults were raised (100/25) to keep the same total context per answer despite smaller chunks. Also fixed the CLI's "Sources:" list, which used to print every retrieved chunk regardless of whether the answer cited it — it was even missing citations formatted as `[1, 5]` (comma-grouped) — so it now correctly shows only what was actually used.
5. Built a first web UI (`rag web`) as a Gradio app with a custom dark theme, streaming chat, and a document management panel. **This has since been replaced** — see below.

See `git log` for details across all five rounds.

---

## Web Platform Rebuild (complete — all 6 phases)

The Gradio app above was single-user, single-conversation, Ollama-only, and — per direct user feedback — visually looked unfinished. It has been replaced with a full multi-user platform: real accounts, ChatGPT-style multiple persistent chats, per-chat document uploads with an explicit "add to shared knowledge base" action, and opt-in OpenAI/Anthropic generation (bring-your-own-key) alongside local Ollama — with the explicit privacy guarantee that **all storage (documents, embeddings, chat history, API keys) stays local regardless of provider; only the live prompt for a chosen cloud provider ever leaves the machine, and only when that provider is explicitly selected for that chat**. Frontend is a hand-written vanilla HTML/CSS/JS app (no Node toolchain, no React/Vue) served by FastAPI, styled in a dark/sharp-edged Linear/Vercel look.

- [x] **Phase 1 — Foundation**: SQLAlchemy schema for `users`/`sessions`/`user_api_keys` (`src/auth/models.py`), bcrypt password hashing, opaque server-side session tokens in an `httponly` cookie (not JWT — needs server-side revocation without an app-wide secret rotation), Fernet encryption at rest for stored provider API keys (`src/core/crypto.py`), bare FastAPI skeleton + `auth.html`, `rag web` repointed from Gradio's `.launch()` to `uvicorn` serving the FastAPI app.
- [x] **Phase 2 — Chat CRUD + Ollama streaming**: `Chat`/`Message` models (`src/chat/models.py`), chat CRUD + SSE-streamed message send (`src/api/routes/chats.py`, `src/api/services/streaming.py`), sidebar + chat + composer UI (`app.html`, `js/sidebar.js`, `js/chat.js`) — functional parity with the old Gradio Chat tab, now multi-user and multi-conversation.
- [x] **Phase 3 — Document scoping**: per-chat document uploads (`ChatDocument` junction table), an explicit "add to shared knowledge base" toggle (`documents.owner_user_id`/`is_shared` columns), `VectorStore.search()` generalized from single-value `MatchValue` filtering to `MatchAny` for list-valued filters, `get_allowed_doc_ids()` resolves each chat's visible-doc set as (chat-scoped uploads) ∪ (that user's shared docs) ∪ (legacy CLI-ingested docs, which stay visible to everyone — `owner_user_id IS NULL`), doc drawer UI. A chat with nothing visible short-circuits with a friendly note instead of querying Qdrant with an empty filter. **Verified live end-to-end** through the real HTTP layer (curl + browser): uploaded a PDF, confirmed it appeared in both the chat drawer and the global document list, sent a real question, and confirmed the answer cited both the newly-uploaded doc and the pre-existing shared corpus. This pass also caught and fixed a real bug: `VectorStore.delete_by_doc_id()` was passing a raw dict as Qdrant's `points_selector` (works in some qdrant-client versions, silently rejected in the pinned one) — fixed to use proper `Filter`/`FieldCondition`/`MatchValue` objects, with a regression test added.
- [x] **Phase 4 — Multi-provider BYOK**: `LLMClient` abstract base (`src/generation/base_client.py`) — `OllamaClient`/new `OpenAIClient`/`AnthropicClient` all implement it; `create_llm_client()` dispatch factory (`src/generation/provider_factory.py`) raises a clear `MissingApiKeyError` rather than a raw SDK exception when a cloud provider is selected with no key on file; per-chat provider/model picker (`PATCH /api/chats/{id}/provider`) and a Settings modal for adding/removing OpenAI/Anthropic keys (masked on display, raw value never returned) (`src/api/routes/settings.py`). **Verified live**: saved a (deliberately invalid) OpenAI key through the real Settings UI, switched a chat to OpenAI, sent a message, and confirmed a real network call went to OpenAI's API (proving the "only when explicitly selected" behavior) and that the resulting 401 rendered as a clean in-chat error rather than crashing the stream. Also caught and fixed a real dependency bug during this phase: `anthropic==0.39.0` passed a now-removed `proxies` kwarg to httpx, incompatible with the httpx version already pinned transitively by other deps — bumped to `anthropic^0.40.0`.
- [x] **Phase 5 — Visual polish pass**: moved `auth.html`'s inline `<style>` block into `components.css` so every page draws from the same stylesheet; replaced ad-hoc inline `style="..."` attributes in `app.html` with real classes (`.btn-sm`, `.chat-topbar-actions`); added a generic `.btn:disabled` rule — disabled secondary buttons (e.g. "Documents" before a chat is selected) were previously visually indistinguishable from enabled ones. Found and fixed a real UX gap while reviewing the chat view: a `.typing-indicator` CSS class existed but was never referenced by any JS, so the ~20-30s wait for the first token showed a completely empty assistant bubble with no feedback that anything was happening — wired up an animated three-dot indicator that appears immediately on send and is naturally replaced by streamed text on the first token. Verified live: auth login/signup/error states, empty app shell (disabled-button contrast), sidebar with multiple chats and long-title truncation, a full multi-turn conversation with citations, the typing indicator itself, and the documents/settings/provider modals — all re-checked after the CSS changes with no regressions.
- [x] **Phase 6 — Cutover cleanup**: deleted the old Gradio app (`src/web/app.py`, `theme.py`, and the now-empty `src/web/components/`), removed the `gradio` dependency from `pyproject.toml` and relocked, cleared a stale comment in `src/api/services/streaming.py` that referenced the deleted file, and swept the docs. Verified the server still boots and serves both `auth.html`/`app.html` correctly with `gradio` fully out of the dependency tree.

**Test coverage added this rebuild**: 117 unit tests passing (up from 63 pre-rebuild), covering auth flow, chat CRUD/streaming/ownership isolation, document scoping (`MatchAny` filtering, per-user visibility, the allowed-doc-ids union), and the provider abstraction (factory dispatch, missing-key handling, OpenAI/Anthropic clients with the SDK calls mocked out). Ruff is clean except 7 pre-existing, previously-flagged cosmetic findings (bare `except`, one unused variable) in files this rebuild didn't touch.

---

## Eval & Observability (complete — all 4 phases)

There was no way to tell which provider/model was actually performing better, no way for users to signal a wrong answer, and no structured record of what happened on any given query beyond the raw chat transcript. Every query now produces one audit-log row answering six questions: **scope** (which doc_ids/chunks retrieval touched), **authority** (did anything leave the machine or get persisted), **budget** (tokens, latency, an estimated $ cost), **verification** (an automated citation-groundedness check plus a user thumbs up/down), **containment** (what happened when something deviated — missing key, no documents, generation error), and **auditability** (the whole thing reconstructable after the fact, including a raw-metadata catch-all column so nothing is ever lost even if a field isn't yet surfaced into the structured columns).

- [x] **Phase A — Instrumentation**: all three LLM clients (`OllamaClient`/`OpenAIClient`/`AnthropicClient`) now report real token usage via an `on_usage` callback — previously silently discarded even though every provider's SDK (including Ollama's own package) already returns it. `RetrievalPipeline.retrieve()` now times the vector-search and rerank stages (previously zero timing instrumentation existed anywhere in retrieval). `ResponseGenerator` computes three automated verification signals: `ungrounded_citation_indices` (the model cited `[7]` but only 6 chunks were ever retrieved — a real hallucinated-citation check `_format_sources` was silently swallowing before), `avg_rerank_score_of_cited`, and `no_citations_flag`. `Reranker.rerank()` was already attaching `rerank_score` to each chunk — that just needed one line to reach the citation display.
- [x] **Phase B — Persistence**: new `QueryLog` table (`src/eval/models.py`) — `scope_json`/`authority_json`/`budget_json`/`verification_json`/`containment_json` plus a `raw_metadata_json` catch-all, one row per assistant message, written on every path including the no-documents short-circuit, a missing-API-key error, and a generation exception. New `users.is_admin` column with a working additive migration (`ALTER TABLE`) against the already-populated production DB. New `POST /api/messages/{id}/feedback` endpoint for the thumbs up/down.
- [x] **Phase C — Eval API**: `GET /api/eval/summary` (grouped by provider+model: count, avg tokens, avg latency, thumbs-up/down rate, groundedness pass rate, containment-event count, total estimated cost) and `GET /api/eval/logs` (paginated per-query audit trail) — both scoped to the caller by default, with an admin-only `scope=all` for a cross-user aggregate (`get_current_admin_user` in `src/api/deps.py`). New `rag admin grant/revoke <email>` CLI command, since there was no other bootstrap path to create the first admin.
- [x] **Phase D — Frontend**: new `/eval.html` page — a model-comparison table, a paginated query log, and a click-through detail modal labeling all six dimensions clearly rather than dumping raw JSON. 👍/👎 buttons under every assistant message in chat, wired to the feedback endpoint, with the rating persisted and re-shown on reload. Found and fixed a real XSS gap during this phase: question text and chat titles were being interpolated into `innerHTML` unescaped in the new eval page — added an `esc()` helper and applied it to every field carrying free-text/user-controlled content, which matters a lot more once an admin can view every user's data in one place.

**Design decisions confirmed with the user**: containment is logging/observability-only for v1 (records what happened, doesn't block or rate-limit anything — see Known Limitations); the `$` cost estimate comes from a small static per-model pricing table (`src/eval/pricing.py`) clearly presented as approximate, while raw token/latency numbers stay the durable ground truth; visibility is per-user by default with an explicit admin role for the cross-user aggregate, rather than everyone seeing everyone's queries by default.

**Verified live** (real data, not mocks): sent a real question, rated it 👍, confirmed the citation deep-link still worked, saw it appear correctly in both the summary table and the six-dimension detail modal with real token counts/timing/groundedness. Confirmed the admin/non-admin split with two separate accounts — 403 for `scope=all` as a regular user, 200 with both users' data as an admin (granted via the new CLI command).

**Test coverage added**: 38 new unit tests (155 total, up from 117) — LLM client usage-callback capture (all three providers), retrieval timing, verification-signal computation, `QueryLog` persistence across all four containment paths, feedback endpoint (happy path + ownership isolation + invalid rating), and the eval API's scoping/aggregation math. Ruff stays at the same 7 pre-existing findings, none new.

---

## Quick Start Status

### ✅ Working Now
```bash
make build              # Build Docker image
make ingest             # Index all documents
make query Q="question" # Ask questions with citations
make status             # View statistics
make web                # Launch the web UI at http://localhost:7860
```

### Current Data
- **Documents Indexed**: 17 PDFs
- **Chunks**: 6,138 (~300 tokens each, for tight line-level citations), all embedded and searchable (0 failures)
- **Tables**: 461 (persisted, queryable by document)
- **Figures**: 1,046 (persisted, queryable by document)
- **Vector Store**: Qdrant (embedded)
- **Metadata DB**: SQLite

---

## Implementation Progress by Phase

### ✅ Phase 1: Foundation & Setup (100%)
- [x] Project structure and dependencies
- [x] Poetry configuration
- [x] Pydantic configuration management
- [x] Loguru structured logging
- [x] YAML configs (models, retrieval, chunking)
- [x] Ollama models (llama3.1:8b, nomic-embed-text)

### ✅ Phase 2: PDF Processing (100%)
- [x] PyMuPDF parser for text extraction
- [x] pdfplumber for table extraction
- [x] Figure extraction with captions
- [x] Semantic chunker (1024 tokens, 20% overlap)
- [x] Metadata extraction
- [x] SQLite metadata store

**Results**:
- All 17 PDFs successfully parsed
- Text, tables, and figures are extracted and persisted per document (tables/figures are queryable by document, not yet part of semantic search)
- 6,138 chunks generated, each tagged with its real source page(s) and line range; all embed successfully

### ✅ Phase 3: Embedding & Vector Storage (100%)
- [x] Ollama embedder (nomic-embed-text, 768-dim)
- [x] Batch processing (32 chunks/batch)
- [x] Qdrant vector store (embedded mode)
- [x] HNSW indexing with cosine similarity
- [x] Metadata filtering

**Results**:
- All chunks embedded and stored with collision-safe vector IDs (a bug that let one document's chunks silently overwrite another's was found and fixed on 2026-08-22)
- Fast vector search working, confirmed returning results across all 17 documents
- Metadata filtering operational

### ✅ Phase 4: Semantic Page Graph (100%)
**Status**: Done — built the same session as the Eval tab, after `retrieval.yaml`'s
`stage3_graph_expansion` block sat fully specified but ignored (two call sites hardcoded
`graph_expansion_enabled=False` regardless of what the YAML said) since the project's original
build.

- [x] NetworkX graph store (`src/graph/graph_store.py`) — one undirected corpus-wide graph, nodes
  are pages (`doc_id::page_number`), persisted via `pickle` to `data/graph_db/page_graph.pkl`
- [x] Page-level semantic linking — each page gets its own embedding (concatenated text of every
  chunk touching that page, embedded once at ingest time — decoupled from chunk-level vectors,
  since Qdrant is never queried for stored vectors back out anywhere in this codebase), edges
  added above `similarity_threshold`
- [x] Sequential edges between adjacent pages within the same document (`include_sequential`)
- [x] Graph traversal (`GraphStore.expand()`) — BFS up to `max_hops`, capped to `max_neighbors`
  highest-weight edges per hop
- [x] Graph expansion wired into retrieval (`RetrievalPipeline`'s Stage 3, previously a `pass`)
  — `src/api/services/chat_service.py` and `src/cli/commands/query.py` now actually honor
  `retrieval.yaml`'s `stage3_graph_expansion.enabled` instead of hardcoding it off
- [x] New `rag graph rebuild`/`rag graph stats` CLI commands; `rag query --no-graph` to disable
  per-invocation

**The critical constraint this feature didn't exist to worry about when the roadmap was
written**: documents aren't global anymore since the multi-user rebuild — each chat only has
access to a scoped subset (`get_allowed_doc_ids()`). `GraphStore.expand()` enforces that same
scoping *during traversal* (an unauthorized page is never visited as a result **or** as a
hop-through springboard to reach other pages) — verified with dedicated tests, including a case
where an out-of-scope document sits directly between two in-scope documents in the graph and
confirming traversal never routes through it.

**Verified live** against the real `soc/` corpus (~19 documents): `rag graph rebuild` built the
graph from every already-ingested document, `rag graph stats` showed a plausible node/edge count,
and a real query returned citations from a page that wasn't in the pre-expansion (graph-disabled)
baseline for the same question.

**Test coverage**: 24 new tests — `GraphStore` node/edge construction and traversal (the scoping
tests are the most important ones in the whole feature), `MetadataStore.list_chunks()`, the CLI
commands end-to-end, and `RetrievalPipeline`'s Stage 3 wiring (including the `doc_filter` →
`allowed_doc_ids` translation that's the actual enforcement point).

### ✅ Phase 5: Multi-Stage Retrieval (100%)
- [x] Vector search (top-K retrieval)
- [x] Cross-encoder re-ranking (MiniLLM)
- [x] Context assembly with citations
- [x] Retrieval pipeline orchestration
- [x] Graph expansion (Phase 4, above)

**Results**:
- 3-stage retrieval working (vector + rerank + graph expansion)
- High-quality results
- Proper citation tracking

### ✅ Phase 6: LLM Generation (100%)
- [x] Ollama client (llama3.1:8b)
- [x] Prompt templates for RAG
- [x] Response generator
- [x] Citation formatting
- [x] Source attribution

**Results**:
- Answers grounded in documents
- Explicit citations [Doc, Page X]
- Temperature 0.1 for accuracy

### ✅ Phase 7: CLI Interface (100%)
- [x] Click framework with commands
- [x] Rich terminal output
- [x] Ingest command (file/directory)
- [x] Query command
- [x] Index management (status, list)

**Commands**:
```bash
rag ingest soc/
rag query "question"
rag index status
rag index list
```

### ✅ Phase 7.5: Docker Setup (100%)
- [x] Dockerfile with Python 3.11
- [x] docker-compose.yml
- [x] Makefile with convenient commands
- [x] Volume mounts (soc/, data/, logs/)
- [x] Ollama host connectivity

**Docker Commands**:
```bash
make build
make ingest
make query Q="question"
make status
make web
make shell
make logs
make clean
```

### ✅ Phase 8: REST API (100%)
**Status**: Done — FastAPI app under `src/api/`, `rag web` / `make web` serves it at `http://localhost:7860`

- [x] FastAPI application with auth, chats, documents, and settings routers
- [x] Session-cookie auth (`/api/auth/*`)
- [x] Chat CRUD + SSE-streamed message send (`/api/chats/*`)
- [x] Per-chat/shared document upload and scoping (`/api/documents/*`)
- [x] Provider API key management (`/api/settings/api-keys`)
- [ ] Swagger docs not specifically curated (FastAPI's auto-generated `/docs` works, but summaries/examples haven't been polished)

### ✅ Phase 9: Web UI (rebuilt — see "Web Platform Rebuild" above)
**Status**: Replaced. The old Gradio files have been physically deleted (not just unused) and
`rag web` now serves the FastAPI + hand-written vanilla JS platform. See the "Web Platform
Rebuild" section above for the full phase-by-phase history (all 6 phases done).

**Design note**: the server keeps the embedder, reranker, and (for Ollama) the LLM client warm
for its whole lifetime, but opens/closes a fresh `VectorStore` per request — Qdrant's embedded
mode only allows one open client on its storage path at a time, so the web server and the `rag`
CLI still shouldn't be used against the same index simultaneously (same constraint as
`rag ingest` + `rag query` already had). Cloud provider (OpenAI/Anthropic) clients are built
fresh per request instead of kept warm, since they need a possibly-per-request decrypted API key
and don't do an eager connection test the way `OllamaClient` does.

### ✅ Phase 10: Documentation (100%)
- [x] README.md with Docker setup
- [x] ARCHITECTURE.md
- [x] PROJECT_STATUS.md (this file)
- [x] Configuration examples

---

## Feature Status

### Core Features ✅
| Feature | Status | Notes |
|---------|--------|-------|
| PDF Processing | ✅ Working | Text, tables, figures |
| Semantic Chunking | ✅ Working | 1024 tokens, 20% overlap |
| Vector Embeddings | ✅ Working | nomic-embed-text (768-dim) |
| Vector Search | ✅ Working | Qdrant HNSW |
| Re-ranking | ✅ Working | Cross-encoder MiniLLM |
| LLM Generation | ✅ Working | llama3.1:8b |
| Source Citations | ✅ Working | Document + page + line range; only actually-cited sources shown |
| CLI Interface | ✅ Working | All commands functional |
| Docker Support | ✅ Working | Full containerization |

### Advanced Features
| Feature | Status | Priority |
|---------|--------|----------|
| Graph Retrieval | ✅ Working | Page-level semantic + sequential linking, `src/graph/` |
| REST API | ✅ Working | FastAPI, `src/api/` |
| Multi-user accounts | ✅ Working | Signup/login/logout, bcrypt + session cookies |
| Multi-conversation chat | ✅ Working | Persistent chats per user, SSE streaming |
| Per-chat / shared document scoping | ✅ Working | Upload scoped to a chat by default; explicit share-to-KB toggle |
| Multi-provider LLM (BYOK) | ✅ Working | Ollama (default, local) + opt-in OpenAI/Anthropic |
| Web UI | ✅ Working | FastAPI + hand-written vanilla HTML/CSS/JS, Linear/Vercel-style dark theme |
| Per-query audit log (Eval tab) | ✅ Working | Scope/authority/budget/verification/containment per query, `src/eval/` |
| Automated groundedness check | ✅ Working | Flags citations that don't correspond to a retrieved chunk |
| User feedback (👍/👎) | ✅ Working | Per-message, surfaced in the Eval tab's summary and log |
| Admin cross-user eval view | ✅ Working | `is_admin` flag, `rag admin grant/revoke` |
| Active budget/containment enforcement | ⏳ Future | Medium — v1 is logging-only by design, see Known Limitations |
| Query Expansion | ⏳ Future | Low |
| Hybrid Search | ⏳ Future | Low |

---

## System Performance

### Tested Performance (17 PDFs, ~56 MB)

| Metric | Value |
|--------|-------|
| Ingestion Time | ~4-5 minutes measured on the author's machine (one-time; hardware-dependent) |
| Query Latency | ~20-30 seconds per query, mostly LLM generation time |
| Memory Usage | 4-6 GB RAM |
| Disk Usage | ~70 MB (indices + data, excluding Ollama models) |
| Vector Store Size | 54 MB |
| Metadata DB Size | 13 MB |

Note: each `rag query` is a fresh CLI process — it reconnects to Ollama and reloads the re-ranker model every time, so there's no "warm" second query the way a long-running server would have.

### Quality Metrics
- **Retrieval**: High-quality results with re-ranking
- **Citations**: Accurate document and page attribution
- **Answers**: Grounded in source documents
- **Privacy**: 100% local processing

---

## Architecture Summary

### Technology Stack
```
User Interface:
  - CLI (Click + Rich) ✅
  - Docker (Makefile commands) ✅
  - REST API (FastAPI) ✅
  - Web UI (FastAPI + vanilla HTML/CSS/JS, multi-user) ✅

Processing:
  - PDF: PyMuPDF, pdfplumber ✅
  - Embeddings: Ollama (nomic-embed-text) ✅
  - LLM: Ollama (llama3.1:8b) ✅

Storage:
  - Vectors: Qdrant (embedded) ✅
  - Metadata: SQLite ✅
  - Graph: NetworkX (page-level, pickled to data/graph_db/) ✅

Retrieval:
  - Vector Search: HNSW ✅
  - Re-ranking: Cross-encoder ✅
  - Graph Expansion: Scoping-aware traversal, src/graph/graph_store.py ✅
  - Context Assembly: ✅
```

### Data Flow
```
Documents (soc/)
    ↓
PDF Processing → Chunks + Metadata
    ↓
Embedding → Vector Store (Qdrant)
    ↓
Query → Vector Search → Re-rank → Context Assembly
    ↓
LLM Generation → Answer + Citations
```

---

## Known Limitations

### Current
1. **Single Document Type**: PDFs only (extensible to other formats)
2. **English Only**: LLM and embedding models are English-focused
3. **Single-writer index**: Qdrant's embedded mode locks its storage folder — `rag ingest`, `rag query`, and `rag web` can't run against the same `data/vector_store` at the same time.
4. **Tables/figures aren't in vector search yet**: table and figure content is persisted and queryable by document (`MetadataStore.get_tables`/`get_figures`), but not embedded, so a question can't yet retrieve a table by semantic similarity the way it can retrieve prose chunks.
5. **No live OpenAI/Anthropic integration test**: there's still no automated test exercising a real (non-mocked) OpenAI/Anthropic call — see "Eval cost estimates" below, which was verified manually instead.
6. **Containment is observability-only**: the Eval tab's containment dimension records deviation events (missing API key, no documents, generation error) but doesn't act on them — no budget caps, no rate limiting, no automatic fallback to a cheaper/local provider. A confirmed, deliberate v1 scope decision, not an oversight.
7. **Graph rebuild is a full re-embed**: `rag graph rebuild` re-embeds every page in the corpus from scratch (there's no incremental "only re-embed what changed" mode) — fine for this corpus's scale, but would need revisiting for a much larger one. Normal ingestion (`rag ingest`) only embeds the new document's pages, so this only matters for a manual full rebuild (e.g. after changing `similarity_threshold`).

### Resolved since the last update
- ~~Only unit tests exist~~ — added `tests/integration/test_live_ollama_pipeline.py`, a real (non-mocked) ingest→retrieve→generate pipeline test against a live Ollama instance. Excluded from the default `pytest` run (`pyproject.toml`'s `testpaths = ["tests/unit"]`, since it needs Ollama actually running) — run explicitly with `poetry run pytest tests/integration`. Self-skips with a clear reason if Ollama isn't reachable, so it's still safe inside a broader `pytest tests/` sweep.
- ~~Eval cost estimates unverified against a real cloud response~~ — verified manually: added a real API key through the Settings UI, sent a real message, confirmed the resulting Eval log entry's token counts and `$` estimate were sane.
- ~~Docker not re-verified for the multi-user app~~ — re-verified, and this surfaced two real bugs, both fixed:
  1. **`.env` (including `SECRET_KEY`) was being baked directly into the Docker image** — `.dockerignore` didn't exclude it, so `COPY . .` copied it into an image layer. Fixed: `.env` added to `.dockerignore`; `docker-compose.yml` now injects it into the *running* container via `env_file: .env` instead, sourced from the host at `docker compose up`/`run` time, never baked into the image.
  2. **`rag web` was unreachable from outside its own container** even with `-p 7860:7860` published — it hardcoded `host="127.0.0.1"` (loopback), and a process bound to loopback inside a container's network namespace can't be reached through a published port at all, by design. Fixed: `rag web` gained a `--host` option (default stays `127.0.0.1` for native/local use, matching the precedent of not exposing an auth-bearing app by default); `Makefile`'s `web` target now passes `--host 0.0.0.0` for the Docker path specifically. Verified end-to-end after the fix: signup, chat creation, a real Ollama-backed message with citations, and a populated Eval log entry, all through the running container.
- ~~No Graph Retrieval~~ — built (Phase 4, above): page-level semantic + sequential linking, scoping-aware traversal, wired into `RetrievalPipeline`'s previously-unimplemented Stage 3.

### Not Blockers
- REST API: CLI and web UI cover current usage
- Multi-format: PDFs cover current use case

---

## Installation & Usage

### Prerequisites
1. Docker Desktop
2. Ollama with models:
   - llama3.1:8b
   - nomic-embed-text

### Setup (5 Minutes)
```bash
# 1. Pull Ollama models
ollama pull llama3.1:8b
ollama pull nomic-embed-text

# 2. Build Docker image
make build

# 3. Ingest documents
make ingest

# 4. Query
make query Q="What is Legionella?"
```

### All Commands
```bash
make help              # Show all commands
make build             # Build Docker image
make ingest            # Index all documents
make query Q="?"       # Ask questions
make status            # Show statistics
make list              # List documents
make web               # Launch the web UI
make shell             # Interactive terminal
make logs              # View logs
make clean             # Reset everything
make rebuild           # Rebuild Docker image
make test-connection   # Test Ollama connection
```

---

## Next Steps

The web platform rebuild's 6 phases, the Eval tab's 4 phases, and Graph Retrieval are now all
complete — see the sections above.

### Immediate
- [ ] Decide on and, if wanted, build active containment (budget caps / rate limiting on top of the existing logging) — deliberately out of scope for now, see Known Limitations.
- [ ] Query quality evaluation beyond the automated citation-groundedness check (e.g. retrieval precision/recall against a labeled query set)

### Testing
- [x] Unit tests for components (181 tests: chunker, vector store, metadata store, config loaders, embedder, response generator, citations, auth, chats, document scoping, provider factory/clients, settings routes, eval/audit logging, feedback, graph store/CLI/retrieval-pipeline integration)
- [x] Integration test for the full pipeline against a real Ollama instance (`tests/integration/`, run explicitly — see Known Limitations)
- [x] A real (non-mocked) OpenAI/Anthropic call exercised as a manual smoke test (verified the Eval tab's cost tracking against it)

### Long Term (Future)
1. **Advanced Features**
   - Query expansion
   - Multi-modal understanding (retrieve tables/figures by semantic similarity, not just prose)
   - Hybrid search (BM25 + vector)

---

## Success Criteria

### MVP Requirements ✅
- [x] Ingest all PDFs successfully
- [x] Extract text, tables, figures
- [x] Generate embeddings
- [x] Build searchable index
- [x] Query pipeline working
- [x] Source citations accurate
- [x] Docker setup for collaborators
- [x] Documentation complete

### Quality Targets ✅
- [x] Query latency < 3s
- [x] Accurate citations
- [x] Grounded answers (no hallucinations)
- [x] Easy setup for collaborators

---

## Conclusion

**Status**: Core RAG pipeline production-ready ✅ · Multi-user web platform rebuild complete (6/6 phases) ✅ · Eval/observability tab complete (4/4 phases) ✅ · Graph Retrieval complete ✅

**What's Working**:
- Complete document processing pipeline
- 3-stage retrieval (vector search + rerank + scoping-aware graph expansion)
- LLM generation with citations (Ollama, OpenAI, or Anthropic — user's choice, per chat)
- Full CLI interface
- Multi-user web platform: accounts, persistent multi-conversation chat, per-chat/shared document scoping, BYOK provider settings — all storage local regardless of provider
- Per-query audit trail and model comparison (Eval tab): scope/authority/budget/verification/containment on every query, automated groundedness checks, user thumbs up/down, admin cross-user view
- Docker containerization, re-verified against the multi-user web app (two real bugs found and fixed — see Known Limitations' "Resolved" list)
- Comprehensive documentation

**What's Optional**:
- Active containment/budget enforcement (v1 is deliberately logging-only)

**Bottom Line**: The core system is fully functional. The web platform supports real multi-user accounts and BYOK cloud providers on top of the local-first RAG pipeline, now with a per-query audit trail that answers "which model performs better" and "how do we know this answer was right," and retrieval that follows semantic/sequential relationships between pages without ever crossing a chat's document-scoping boundary — consistent visual design across every view, legacy Gradio app fully removed.

---

**Ready to use!** See [README.md](README.md) for setup instructions.
