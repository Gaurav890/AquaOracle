# RAG Platform Architecture

## Overview

This document describes the architecture of the privacy-focused RAG (Retrieval-Augmented Generation) platform.

## System Architecture

```
┌─────────────────────────────────────────────────────────────┐
│                  USER INTERFACE LAYER                        │
│  CLI Commands | FastAPI REST/SSE API | Web App (multi-user) │
└──────────────────────────┬──────────────────────────────────┘
                           │
┌──────────────────────────┴──────────────────────────────────┐
│         AUTH, CHAT & DOCUMENT SCOPING (web app only)         │
│  Session cookies → per-user chats → allowed-doc-id resolver │
└──────────────────────────┬──────────────────────────────────┘
                           │
┌──────────────────────────┴──────────────────────────────────┐
│              QUERY PROCESSING & GENERATION                   │
│  Query → Retrieval Pipeline → LLM (Ollama/OpenAI/Anthropic) │
│         → Response with Citations (provider is per-chat,     │
│           chosen by the user; local Ollama by default)       │
└──────────────────────────┬──────────────────────────────────┘
                           │
┌──────────────────────────┴──────────────────────────────────┐
│        EVAL & OBSERVABILITY (every query, always-on)         │
│  scope · authority · budget · verification · containment →  │
│  QueryLog row → Eval tab (per-model comparison + feedback)  │
└──────────────────────────┬──────────────────────────────────┘
                           │
┌──────────────────────────┴──────────────────────────────────┐
│           MULTI-STAGE RETRIEVAL PIPELINE                     │
│  ┌─────────────────────────────────────────────────────┐   │
│  │  1. Vector Search (HNSW) → Top 50-100 candidates    │   │
│  │  2. Re-ranking (MiniLLM) → Top 10-20 chunks         │   │
│  │  3. Graph Expansion → Add context from linked pages │   │
│  │  4. Context Assembly → Build citation map           │   │
│  └─────────────────────────────────────────────────────┘   │
└──────────────────────────┬──────────────────────────────────┘
                           │
┌──────────────────────────┴──────────────────────────────────┐
│              STORAGE & INDEX LAYER                           │
│  ┌─────────────┐  ┌─────────────┐  ┌──────────────────┐   │
│  │ Qdrant      │  │ NetworkX    │  │ SQLite           │   │
│  │ Vector DB   │  │ Page Graph  │  │ Metadata Store   │   │
│  └─────────────┘  └─────────────┘  └──────────────────┘   │
└──────────────────────────┬──────────────────────────────────┘
                           │
┌──────────────────────────┴──────────────────────────────────┐
│         DOCUMENT PROCESSING PIPELINE                         │
│  PDF Parsing → Text/Table/Figure Extraction → Chunking      │
│  → Embedding (Ollama) → Indexing → Graph Building           │
└──────────────────────────────────────────────────────────────┘
```

## Component Details

### 1. Document Processing Pipeline

**Purpose**: Extract and prepare content from PDF documents

**Components**:
- **PDFParser** (`src/document_processing/pdf_parser.py`)
  - Uses PyMuPDF (fitz) for comprehensive PDF parsing
  - Extracts text, layout, page metadata
  - Preserves document structure

- **TableExtractor** (`src/document_processing/table_extractor.py`)
  - Uses pdfplumber for table detection and extraction
  - Preserves table structure (rows, columns, headers)
  - Converts tables to structured format

- **FigureExtractor** (`src/document_processing/figure_extractor.py`)
  - Extracts images and diagrams
  - Identifies figure captions
  - Stores figure metadata

- **Chunker** (`src/document_processing/chunker.py`)
  - **Strategy**: Hybrid semantic + sliding window
  - Respects natural boundaries (paragraphs, sections)
  - Max chunk size: 1024 tokens with 20% overlap
  - Preserves metadata (doc_id, page_numbers, section_title)

- **MetadataExtractor** (`src/document_processing/metadata_extractor.py`)
  - Extracts title, author, organization, year
  - Parses PDF metadata fields
  - Uses filename heuristics for missing data

**Data Flow**:
```
PDF File → PDFParser → PDFDocument
                     ↓
          [Tables, Figures, Metadata]
                     ↓
                 Chunker
                     ↓
              List of Chunks
```

### 2. Embedding & Vector Storage

**Purpose**: Generate and store embeddings for semantic search

**Components**:
- **OllamaEmbedder** (`src/embedding/ollama_embedder.py`)
  - Uses Ollama API with nomic-embed-text model
  - Batch processing for efficiency (batch_size=32)
  - 768-dimensional embeddings
  - Error handling and retry logic

- **VectorStore** (`src/indexing/vector_store.py`)
  - Qdrant vector database (embedded mode)
  - HNSW index for fast similarity search
  - Distance metric: Cosine similarity
  - Payload indexing for metadata filtering

**Storage Schema**:
```json
{
  "vector": [768 floats],
  "payload": {
    "chunk_id": "doc_id_chunk_0",
    "doc_id": "CDC_2017",
    "text": "chunk text...",
    "page_numbers": [1, 2],
    "token_count": 512
  }
}
```

### 3. Metadata Storage

**Purpose**: Store document and chunk metadata in relational format

**Database**: SQLite

**Schema**:

**documents** table:
```sql
- doc_id (PRIMARY KEY)
- file_name, file_path
- title, author, organization, year
- page_count, chunk_count, table_count, figure_count
- file_size, processed_at
- metadata_json
```

**chunks** table:
```sql
- id (AUTOINCREMENT)
- chunk_id (UNIQUE)
- doc_id (FOREIGN KEY)
- chunk_index
- text, token_count
- page_numbers (JSON array)
- section_title
- char_start, char_end
- metadata_json
- created_at
```

**Indexes**:
- `idx_chunks_doc_id` on chunks(doc_id)
- `idx_documents_org` on documents(organization)
- `idx_documents_year` on documents(year)

`TableExtractor`/`FigureExtractor` results are persisted here via `MetadataStore.add_table`/`add_figure`, queryable per-document via `get_tables`/`get_figures`. They aren't embedded into the vector store, though, so a query can't yet retrieve a table or figure by semantic similarity the way it retrieves prose chunks.

### 4. Retrieval Pipeline

**Purpose**: Multi-stage retrieval for high-quality results

**Stages**:

1. **Vector Search** (`src/retrieval/vector_retriever.py`)
   - Generate query embedding
   - Search Qdrant with HNSW
   - Retrieve top K=50-100 candidates
   - Filter by metadata if needed

2. **Re-ranking** (`src/retrieval/reranker.py`)
   - Use cross-encoder model (ms-marco-MiniLM-L-6-v2)
   - Score each (query, chunk) pair
   - Select top N=10-20 most relevant
   - More accurate than vector similarity alone

3. **Graph Expansion** (`src/graph/graph_store.py`, see §7 "Graph Retrieval" below for the full design)
   - From the reranked top chunks, extract source pages
   - Traverse the persisted page graph (`GraphStore.expand()`), k=1-2 hops
   - Filtered to the caller's `doc_filter` throughout traversal — never just at the end
   - Add chunks from related pages not already covered by vector search/rerank

4. **Context Assembly** (`src/retrieval/context_assembler.py`)
   - Merge chunks from all stages
   - Remove duplicates
   - Sort by: relevance → document → page
   - Trim to context window (8192 tokens)
   - Build citation map

**Retrieval Pipeline** (`src/retrieval/retrieval_pipeline.py`)
- Orchestrates all stages
- Configurable (enable/disable stages)
- Returns RetrievalResult with chunks and citation map

### 5. LLM Generation

**Purpose**: Generate answers with citations using local LLM

**Components**:

- **OllamaClient** (`src/generation/ollama_client.py`)
  - Interface to Ollama API
  - Model: llama3.1:8b
  - Temperature: 0.1 (factual responses)
  - Supports streaming and chat modes

- **Prompt Templates** (`src/generation/prompt_templates.py`)
  - **System Prompt**: Instructions for factual, cited responses
  - **RAG Prompt**: Question + context with source markers
  - Citation extraction and validation prompts

- **ResponseGenerator** (`src/generation/response_generator.py`)
  - Orchestrates retrieval + generation
  - Builds prompt with context
  - Generates answer with LLM
  - Formats sources for display
  - Returns RAGResponse with answer, sources, metadata

**Prompt Structure**:
```
Context from source documents:

[1] Source: CDC, 2017.pdf, Pages 45-47
[Text content...]

[2] Source: OSHA technical manual, Page 23
[Text content...]

---

Question: What are water quality standards?

Instructions:
- Answer using ONLY the context
- Cite sources using [1], [2], etc.
- If not in context, say so

Answer:
```

### 6. User Interfaces

#### CLI (`src/cli/`)
- **Commands**: ingest, query, index
- Built with Click
- Rich terminal output with colors and progress bars
- Entry point: `rag` command

**Example**:
```bash
rag ingest soc/
rag query "What are CDC water quality standards?"
rag index status
```

#### Web platform (`src/api/` + `src/web/static/`)

The web UI was originally a single-user Gradio app. It has been rebuilt into a multi-user
platform: FastAPI backend (`src/api/`) serving a hand-written vanilla HTML/CSS/JS frontend
(`src/web/static/` — no Node toolchain, no React/Vue/Svelte, styled in a dark/sharp-edged
Linear/Vercel look). The old Gradio app (`src/web/app.py`, `theme.py`) and the `gradio`
dependency have both been removed.

- **App factory** (`src/api/main.py`): `create_app()` registers the auth/chats/documents/settings
  routers, mounts the static frontend, and refuses to start if `SECRET_KEY` isn't set (needed to
  encrypt stored provider API keys). Launched via `rag web` (`src/cli/commands/web.py`, now a thin
  `uvicorn.run(...)` wrapper) or `make web`, served at `:7860`.
- **Auth** (`src/auth/`, `src/api/routes/auth.py`): real signup/login/logout. Passwords hashed
  with `bcrypt`. Sessions are opaque `secrets.token_urlsafe(32)` tokens stored server-side in a
  `sessions` table and set as an `httponly`/`samesite=Lax` cookie — deliberately not JWT (JWT
  revocation needs a blocklist anyway for a single local server) and not Starlette's built-in
  `SessionMiddleware` (that round-trips the whole session payload in a signed cookie and can't be
  revoked server-side without rotating the app secret for every user). `httponly` also means the
  cookie is unreadable from page JavaScript — verified during Phase 3 testing, which is why live
  endpoint verification for this rebuild is done via a real login (curl/httpx capturing its own
  `Set-Cookie`) rather than replaying a token pulled out of `document.cookie`.
- **Chats** (`src/chat/`, `src/api/routes/chats.py`): each user has multiple persistent `Chat`
  rows, each with its own `Message` history and its own `provider`/`model` (default: Ollama).
  Sending a message streams the answer over SSE (`src/api/services/streaming.py`, using the same
  `on_token` callback contract `ResponseGenerator.generate()` already exposed) and persists both
  the user's message and the assistant's reply — including on failure, so a reload always shows
  what happened.
- **Document scoping** (`src/chat/scoping.py`, `src/api/routes/documents.py`): a document uploaded
  inside a chat is scoped to that chat by default (`ChatDocument` junction table); an explicit
  "add to shared knowledge base" toggle (`documents.is_shared`) makes it visible from all of that
  user's other chats too. `get_allowed_doc_ids()` resolves one chat's visible set as: its own
  chat-scoped uploads, ∪ that user's shared docs, ∪ legacy/CLI-ingested docs (`owner_user_id IS
  NULL`, which stay visible to everyone — this preserves `rag ingest`'s existing behavior with
  zero CLI changes). That id list is passed to `VectorStore.search()` as a `doc_filter`, which
  Qdrant applies as `MatchAny` (OR-match across the list) rather than the single-value
  `MatchValue` equality filter it used before this rebuild. A chat with nothing visible
  short-circuits with a friendly note instead of querying Qdrant with an empty filter.
- **Multi-provider generation, BYOK** (`src/generation/base_client.py`,
  `provider_factory.py`, `src/api/routes/settings.py`): `OllamaClient`/`OpenAIClient`/
  `AnthropicClient` all implement one small `LLMClient` interface (`generate`/`generate_stream`/
  `.model` — the entire surface `ResponseGenerator` actually calls). `create_llm_client()`
  dispatches on the chat's `provider`, raising a clear `MissingApiKeyError` (surfaced as a normal
  in-chat error, not a crash) rather than letting a cloud SDK throw its own exception when no key
  is on file. A user's OpenAI/Anthropic key is entered once in the Settings modal, encrypted at
  rest with Fernet (`src/core/crypto.py`, keyed by `SECRET_KEY`), and decrypted server-side only
  for the duration of one generation call. **Only the live prompt for a chat's selected cloud
  provider ever leaves the machine, and only when that provider is explicitly selected** —
  documents, embeddings, and chat history are never sent anywhere regardless of provider choice.
- Shares ingestion logic with the CLI through `src/document_processing/ingestion_service.py`
  (now parameterized with `owner_user_id`/`is_shared`, defaulting to today's CLI behavior), so
  upload-triggered ingestion and `rag ingest` can't drift apart.
- Keeps the embedder, re-ranker, and the default Ollama LLM client warm for the server's
  lifetime, but opens and closes a fresh `VectorStore` per request (see Concurrency note below)
  — Qdrant's embedded mode only allows one open client on its storage path at a time. Cloud
  provider clients (`OpenAIClient`/`AnthropicClient`) are built fresh per request instead, since
  they may need a different decrypted API key per call and don't do `OllamaClient`'s eager
  connection test (which would otherwise cost a billed API call just to construct the object).

**Concurrency note**: because of that single-client constraint, the web server and the `rag`
CLI (`ingest`/`query`) shouldn't be run against the same `data/vector_store` at the same time.

### 7. Graph Retrieval (`src/graph/`)

Stage 3 of the retrieval pipeline (§4 above) was a documented `pass` from the project's original
build — `retrieval.yaml`'s `stage3_graph_expansion` block was fully specified but two call sites
(`src/cli/commands/query.py`, `src/api/services/chat_service.py`) hardcoded
`graph_expansion_enabled=False` regardless. Now implemented:

- **Graph shape**: one undirected `networkx.Graph`, corpus-wide (not per-chat — chat-scoping is
  enforced at *traversal* time instead, described below). Nodes are pages, keyed
  `f"{doc_id}::{page_number}"`, carrying `doc_id`/`page_number`/`embedding` as node attributes.
  Edges carry `kind` (`"semantic"` or `"sequential"`) and `weight` (cosine similarity for
  semantic edges, `1.0` for sequential). Persisted via `pickle` to
  `settings.full_graph_db_path / "page_graph.pkl"` — networkx graphs pickle natively, and this is
  a locally-generated file, not user-uploaded, so pickle's "don't unpickle untrusted data" caveat
  doesn't apply.
- **Page embeddings are computed independently of chunk embeddings**: Qdrant is never queried for
  stored vectors anywhere in this codebase (only written), so each page gets its own one-off
  embedding at graph-build time — concatenate the text of every chunk whose `page_numbers`
  includes that page, embed that blob once via the same `OllamaEmbedder.embed_batch()` used
  elsewhere. Decoupled entirely from the chunk-level vector store.
- **Build timing**: incremental, piggybacking on ingestion (`ingestion_service.py::ingest_pdf()`)
  — a new document's pages get compared against every existing node's stored embedding to add
  semantic edges above `similarity_threshold`, plus sequential edges to adjacent pages within the
  same document. `rag graph rebuild` does a full from-scratch rebuild (recovery, or after
  changing `similarity_threshold` — existing edges don't retroactively update); `rag graph stats`
  reports node/edge counts.
- **Query-time expansion**: `RetrievalPipeline.retrieve()`'s Stage 3 extracts `(doc_id, page)`
  pairs from the reranked top chunks, calls `GraphStore.expand(seed_pages, max_hops,
  max_neighbors, similarity_threshold, include_sequential, allowed_doc_ids)`. `max_neighbors`/
  `max_hops` are purely *traversal* bounds, not graph-density limits — all edges meeting
  `similarity_threshold` are stored at build time; the graph describes the true relationships
  that exist, and traversal decides how much of it to use for one query. Expansion-found pages'
  chunks are fetched via a new `MetadataStore.list_chunks(doc_id)` and appended to the working
  chunk list before `ContextAssembler.assemble()` runs — assemble already dedupes by `chunk_id`,
  sorts (expansion chunks have no `rerank_score`, so they naturally sort after chunks the
  reranker actually scored), and trims to the token budget, so no changes were needed there.
- **The scoping constraint this feature didn't exist to worry about when the roadmap was
  written**: this predates the multi-user rebuild, when there was one global corpus everyone
  could see. Today each chat only has access to a scoped subset of documents
  (`get_allowed_doc_ids()`, `src/chat/scoping.py`), enforced today by a Qdrant filter *inside*
  `VectorStore.search()` — confirmed to be the **only** enforcement point in the whole retrieval
  path; nothing downstream (reranker, context assembler, response generator) re-checks `doc_id`
  membership. `GraphStore.expand()` enforces that same scoping itself, during traversal — an
  unauthorized page is never visited **as a result or as a hop-through springboard** to reach
  further pages, not just filtered from the final list. Verified with dedicated tests, including
  a case where an out-of-scope document sits directly between two in-scope documents in the
  graph, confirming traversal never routes through it. `allowed_doc_ids=None` (the CLI's
  `doc_filter`-less path) means unrestricted, matching the CLI's existing "sees the whole corpus"
  behavior.

### 8. Eval & Observability (`src/eval/`)

Every query produces one `QueryLog` row (`src/eval/models.py`) answering six questions, written
by `save_query_log()` (`src/eval/service.py`) on every path through
`send_message()` (`src/api/routes/chats.py`) — the successful-answer path, the no-documents
short-circuit, a `MissingApiKeyError`, and a generation exception all produce a row, so the audit
trail has no gaps.

- **Scope** (`scope_json`): the doc_ids a chat was allowed to search, which doc_ids/chunk_ids
  retrieval actually returned, whether reranking ran. Sourced from `get_allowed_doc_ids()` and a
  new `retrieved_doc_ids`/`retrieved_chunk_ids` pair `ResponseGenerator.generate()` adds to its
  metadata.
- **Authority** (`authority_json`): which provider answered, whether that meant an external API
  call, whether the result was persisted (always true — there's no answer that isn't stored).
- **Budget** (`budget_json`): prompt/completion token counts and per-stage latency
  (`vector_search_ms`/`rerank_ms`/`generation_ms`/`total_ms`), plus an estimated `$` cost from a
  small static pricing table (`src/eval/pricing.py`) — `None` for unknown models rather than a
  fabricated number, `$0` always for Ollama. The token/latency numbers come from real
  instrumentation added to the generation and retrieval layers (see below), not from the pricing
  table, so they stay accurate even as provider pricing drifts.
- **Verification** (`verification_json`): `ungrounded_citation_indices` (citations the model wrote
  that don't correspond to any chunk that was really retrieved — a genuine hallucinated-citation
  check), `avg_rerank_score_of_cited`, `no_citations_flag` (a substantial answer citing nothing),
  all computed in `ResponseGenerator._compute_verification()`; plus a user-supplied `up`/`down`
  rating set later via `POST /api/messages/{id}/feedback`.
- **Containment** (`containment_json`, nullable): `null` on the success path; otherwise
  `{"event": ..., "detail": ...}` for `no_documents`/`missing_api_key`/`generation_error`.
  Observability only in this version — nothing is blocked or rate-limited based on this data yet.
- **Auditability**: `raw_metadata_json` stores `RAGResponse.metadata` verbatim (with its
  `UsageInfo` dataclass converted to a plain dict first) as a catch-all, so a query can be fully
  reconstructed even from a field that isn't yet promoted into one of the structured columns above.

**Instrumentation this required** (none of it existed before): `LLMClient.generate()`/
`generate_stream()` (`src/generation/base_client.py`) gained an optional `on_usage` callback —
a plain closure, not stored instance state, so it stays safe even though the default `OllamaClient`
is a warm singleton shared across concurrent requests (`chat_service.py::_get_ollama_client`).
Each provider client captures usage from its own SDK's response shape: Ollama's raw
`prompt_eval_count`/`eval_count` (present on the final chunk when streaming), OpenAI's
`response.usage` (requires `stream_options={"include_usage": True}` to populate when streaming —
without it a streamed response never reports tokens at all), Anthropic's `response.usage` /
`stream.get_final_message().usage`. `RetrievalPipeline.retrieve()` now times its vector-search and
rerank stages with `time.perf_counter()` — previously zero timing existed anywhere in retrieval.

**API** (`src/api/routes/eval.py`): `GET /api/eval/summary` groups `QueryLog` rows by
`(provider, model)` — count, avg tokens, avg latency, thumbs-up/down rate, groundedness pass
rate, containment-event count, total cost — the actual "which model performs better" view.
`GET /api/eval/logs` is the paginated per-query list. Both default to the caller's own rows
(`scope=mine`); `scope=all` is gated behind `get_current_admin_user` (`src/api/deps.py`), a new
`users.is_admin` column with no other role concept yet in the app. `rag admin grant/revoke
<email>` (`src/cli/commands/admin.py`) is the only way to create the first admin — there's no
seed/bootstrap mechanism otherwise.

**Frontend** (`src/web/static/eval.html` + `js/eval.js`): a separate page, following the
`auth.html` precedent (no SPA router exists in this app to extend). A summary table, a paginated
log table, and a click-through detail modal that labels the six dimensions rather than dumping
raw JSON. All user-controlled text (questions, chat titles, custom model names) is passed through
an `esc()` helper before being interpolated into `innerHTML` — an XSS gap found and fixed during
this build, since an admin viewing `scope=all` is exactly the scenario where unescaped content
from other users' input becomes dangerous. 👍/👎 controls were added to `chat.js`'s message
rendering, threaded through the SSE `done` event's new `message_id` field.

## Technology Stack

### Core
- **Python 3.9+**
- **Poetry**: Dependency management

### LLM & Embeddings
- **Ollama**: Local LLM infrastructure
- **llama3.1:8b**: Text generation (4.7 GB)
- **nomic-embed-text**: Embeddings (768 dim, 274 MB)

### Storage
- **Qdrant**: Vector database (embedded mode)
- **SQLite**: Metadata storage
- **NetworkX**: Page-level semantic + sequential graph, `src/graph/graph_store.py`, pickled to `data/graph_db/`

### Document Processing
- **PyMuPDF (fitz)**: PDF parsing
- **pdfplumber**: Table extraction
- **pytesseract**: OCR (optional)
- **tiktoken**: Token counting

### Retrieval & ML
- **sentence-transformers**: Re-ranking models
- **transformers**: ML model infrastructure
- **torch**: Deep learning backend

### UI & CLI
- **Click**: CLI framework
- **Rich**: Terminal formatting
- **FastAPI**: REST/SSE API + static frontend host
### Auth & Security
- **bcrypt**: Password hashing
- **cryptography (Fernet)**: Encryption at rest for stored provider API keys
- **email-validator**: Pydantic `EmailStr` validation for signup

### Cloud LLM Providers (opt-in BYOK)
- **openai**: OpenAI chat completions (`OpenAIClient`)
- **anthropic**: Anthropic messages API (`AnthropicClient`) — pinned `^0.40.0`; 0.39.x is
  incompatible with the httpx version already pinned transitively by other deps (it passes a
  `proxies` kwarg httpx 0.28+ rejects)

### Utilities
- **loguru**: Structured logging
- **pydantic**: Configuration management
- **tqdm**: Progress bars

## Configuration

### Environment Variables (`.env`)
```env
# Paths
PROJECT_ROOT=/Users/gaurav/PROJECTS/RAG
SOURCE_DOCS_PATH=soc
DATA_PATH=data

# Ollama
OLLAMA_HOST=http://localhost:11434
OLLAMA_LLM_MODEL=llama3.1:8b
OLLAMA_EMBED_MODEL=nomic-embed-text

# Retrieval
VECTOR_TOP_K=50
RERANK_TOP_N=10
MAX_CONTEXT_TOKENS=8192

# API
API_HOST=0.0.0.0
API_PORT=8000

# Auth & Security (web platform) — required, the app refuses to start without it
# Generate with:
#   python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
SECRET_KEY=

# Logging
LOG_LEVEL=INFO
LOG_FILE=logs/rag.log
```

In Docker, `.env` is excluded from the build context (`.dockerignore`) so `SECRET_KEY` is never
baked into an image layer — `docker-compose.yml`'s `env_file: .env` injects it into the
*running* container instead, read from the host at `docker compose up`/`run` time.

### YAML Configurations

**models.yaml**: Model parameters
**retrieval.yaml**: Retrieval pipeline settings
**chunking.yaml**: Chunking strategies

These are loaded via `load_model_config()`/`load_retrieval_config()`/`load_chunking_config()` in `src/core/config.py` and drive the CLI commands (`src/cli/commands/*.py`) — editing them changes ingestion/retrieval behavior on the next run. The one exception is `stage3_graph_expansion.enabled`: since graph expansion isn't implemented, the app logs a warning and ignores that flag rather than acting on it. `rag query --top-k`/`--top-n` still override the YAML defaults per-invocation.

## Data Flow

### Ingestion
```
PDF File
  ↓
PDFParser → [Document, Pages]
  ↓
Extractors → [Tables, Figures]
  ↓
Chunker → [Chunks with metadata]
  ↓
Embedder → [Embeddings]
  ↓
Storage → [Qdrant + SQLite]
```

### Query
```
User Question
  ↓
Embedder → Query Embedding
  ↓
Vector Search → Top K candidates
  ↓
Re-ranker → Top N chunks
  ↓
Graph Expansion → Add context
  ↓
Context Assembly → Final context + citation map
  ↓
LLM Generator → Answer with citations
  ↓
User Response
```

## Performance Characteristics

### Current Scale (17 PDFs, ~56 MB)
- **Ingestion**: ~4-5 minutes measured on the author's machine (one-time; hardware-dependent)
- **Query Latency**: ~20-30 seconds end-to-end, dominated by `llama3.1:8b` generation time. Since each `rag query` is its own CLI process, it also re-tests the Ollama connection and reloads the re-ranker model every time — there's no persistent "warm" state between queries.
- **Memory**: ~4 GB RAM
- **Disk**: ~500 MB (indices + metadata)

### Optimizations
1. **Batch Embedding**: Process 32 chunks at once
2. **HNSW Index**: O(log N) search complexity
3. **Caching**: Query results, embeddings
4. **Lazy Loading**: Load models on demand

## Security & Privacy

### Privacy Guarantees
- All storage — documents, embeddings, chat history, and stored provider API keys — stays local
  regardless of which LLM provider a chat uses
- Local Ollama is the default provider and requires no external API calls at all
- OpenAI/Anthropic are strictly opt-in per chat (BYOK): choosing one sends **only that request's
  live prompt** to the provider's API — never documents, embeddings, or other chats' history —
  and only for the duration of that one generation call
- No telemetry or tracking

### Data Protection
- Local file storage with OS permissions
- No cloud storage or services (aside from a user's own explicitly-chosen cloud LLM provider)
- SQLite database with file-level security
- Passwords hashed with bcrypt, never stored in plaintext
- Session tokens are opaque and server-revocable (not JWT) — logout deletes the session row, so
  no app-wide secret rotation is needed to invalidate one user's session
- Provider API keys encrypted at rest (Fernet, keyed by `SECRET_KEY`) and never echoed back to
  the client once stored — the Settings UI shows only a masked suffix

## Scalability

### Current Limits
- ~100 documents: Single machine with 8GB RAM
- ~1000 documents: 16GB RAM, SSD recommended
- ~10000 documents: 32GB RAM, dedicated vector DB server

### Scaling Options
1. **Qdrant Server Mode**: Separate vector DB server
2. **PostgreSQL**: Replace SQLite for metadata
3. **Neo4j**: Replace NetworkX for graph
4. **Distributed Processing**: Multi-node ingestion
5. **GPU Acceleration**: Faster embedding generation

## Testing Strategy

### Unit Tests
- Component-level testing
- Mock external dependencies
- Fast execution (<10s)

### Integration Tests
- End-to-end pipeline testing
- Real dependencies
- Sample document corpus

### Performance Tests
- Query latency benchmarks
- Retrieval quality metrics (precision@k, MRR)
- Memory usage profiling

## Future Enhancements

### Near-term
- Active containment: budget caps / rate limiting on top of the Eval tab's existing logging-only containment data
- Query quality evaluation beyond the automated citation-groundedness check (e.g. retrieval precision/recall against a labeled query set)

The Eval tab's cost-tracking (verified against a real OpenAI/Anthropic call), the Docker path
(re-verified against the multi-user app — see `docker-compose.yml`'s `env_file: .env` and
`rag web --host`), and Graph Retrieval (§7 above) are all done; see PROJECT_STATUS.md's Known
Limitations "Resolved" list for what those turned up.

### Later
- Multi-modal support (retrieve tables/figures by semantic similarity, not just prose)
- Query expansion and rewriting
- Hybrid search (BM25 + vector)
- Advanced analytics, export and reporting

## References

- [Ollama Documentation](https://ollama.ai/)
- [Qdrant Documentation](https://qdrant.tech/documentation/)
- [PyMuPDF Documentation](https://pymupdf.readthedocs.io/)
- [sentence-transformers](https://www.sbert.net/)

---

**Last Updated**: 2026-09-08
