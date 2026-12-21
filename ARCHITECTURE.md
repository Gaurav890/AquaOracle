# AquaOracle architecture

AquaOracle runs a document index, a web application, and a model service on the application host. Two paths meet at the index. Ingestion turns PDF pages into searchable passages. A question reads a permitted subset of those passages and produces an answer with links back to the source file.

![PDF ingestion, storage, scoped retrieval, answer generation and evaluation](docs/media/architecture.svg)

[Run the application](README.md#run-locally) · [Watch the recorded request flow](docs/media/demo.mp4) · [Inspect the sample document](docs/media/sample-inventory.pdf)

## Runtime and storage

| Component | Responsibility | Implementation |
| --- | --- | --- |
| Browser workspace | Account signup and login, persistent chats, uploads, source preview, streamed text, citations, ratings and evaluations | [HTML, CSS and JavaScript](src/web/static/) |
| FastAPI process | Serves the static UI and JSON endpoints, resolves the session and chat owner, starts the indexing worker, and delivers server-sent events | [Application factory](src/api/main.py) · [Routes](src/api/routes/) |
| Local CLI | Ingests PDFs or directories, queries the collection directly, inspects and rebuilds the graph, and manages evaluation-admin access | [CLI commands](src/cli/commands/) |
| SQLite | Stores accounts, sessions, encrypted provider keys, chats, messages, attachments, indexing jobs and query logs, alongside document, passage, table and figure records | [Database setup](src/core/db.py) · [Metadata store](src/indexing/metadata_store.py) |
| Embedded Qdrant | Holds passage embeddings plus the payload needed for document filtering, text retrieval and page lookup | [Vector store](src/indexing/vector_store.py) |
| NetworkX | Stores a graph of document pages with sequential and semantic edges, persisted to disk between runs | [Page graph](src/graph/graph_store.py) |
| Model runtime | Ollama embeds passages and questions, resolves follow-up references, and supplies the default answer model. A local cross-encoder scores query–passage pairs. Per-chat cloud clients are optional. | [Chat service](src/api/services/chat_service.py) · [Reranker](src/retrieval/reranker.py) · [Generation clients](src/generation/) |

By default, SQLite lives at `data/metadata.db`, Qdrant at `data/vector_store/`, the page graph at `data/graph_db/page_graph.pkl`, and web-uploaded originals under `data/uploads/<user-id>/`. For CLI imports, the metadata records the original file path. Keep those files in place if readers need working PDF links. In Docker, the app runs in the container, Ollama runs on the host, and host mounts persist the application data. [Compose topology](docker-compose.yml) · [Path settings](src/core/config.py)

## From upload to searchable attachment

1. The browser submits a PDF to `POST /api/chats/{chat_id}/indexing-jobs`. The server checks ownership, saves the original, creates a job row and returns HTTP 202. The drawer polls for progress.
2. A single background worker parses the pages, extracts document metadata, tables and figure records, then splits page text into passages. Chunks retain page numbers and line ranges for later citation. Table data and figure metadata are stored separately. The searchable vectors come from passage text.
3. Ollama embeds the passages. The worker writes document and chunk metadata to SQLite and embeddings to Qdrant. For the graph, it embeds page text, links adjacent pages of a document, and connects pages whose similarity meets the threshold.
4. Once ingestion succeeds, a database transaction attaches the document to the chat, applies the requested sharing setting and marks the job ready. A failed job exposes a retry action. On startup, the worker requeues interrupted jobs and processes pending jobs.

The CLI calls the same ingestion service directly. Its imports have no account owner and enter the web app's shared library. [Upload routes](src/api/routes/documents.py) · [Queue and recovery](src/api/services/indexing_jobs.py) · [Ingestion service](src/document_processing/ingestion_service.py)

## From question to cited answer

```mermaid
sequenceDiagram
    actor Reader
    participant UI as Browser
    participant API as FastAPI
    participant Index as Local retrieval
    participant Model as Answer provider
    participant DB as SQLite
    Reader->>UI: Send a question
    UI->>API: Question and previewed document IDs
    API->>DB: Resolve owner, attachments and library
    alt Source set changed
        API-->>UI: HTTP 409
        UI-->>Reader: Restore draft and refresh source list
    else Source set matches
        API->>DB: Read recent chat history, then save question
        alt Empty scope
            API->>DB: Record empty-library outcome
            API-->>UI: Explain how to add a PDF
        else Documents available
            API->>Index: Retrieve within allowed document IDs
            Index-->>API: Ranked passages and citation map
            API->>Model: Question and assembled excerpts
            Model-->>API: Answer tokens
            API-->>UI: Stream tokens
            API->>DB: Save answer, sources and query log
            API-->>UI: Final answer and PDF links
        end
    end
```

**Scope.** The preview and retrieval filter use the same resolver. A chat with attachments searches only those files. Otherwise it searches documents the user shared with their own library and ownerless CLI imports. If a browser-supplied preview differs from the current set, the server rejects the send before persisting the question. The PDF endpoint separately checks access when a reader opens a source chip. [Scope resolver](src/chat/scoping.py) · [Chat routes](src/api/routes/chats.py) · [File access](src/api/routes/documents.py)

**Follow-ups.** The service reads at most six recent messages from the same chat, capped at 1,200 characters per message. It excludes failed exchanges from usable context. When history is available, a local model can clarify a reference such as “each one.” A successful rewrite accompanies the original request for retrieval and answer generation. If rewriting fails, retrieval uses the original question. [Question preparation](src/api/services/chat_service.py)

**Retrieval.** These are the repository defaults. The CLI allows per-query overrides. [Retrieval configuration](config/retrieval.yaml) · [Pipeline implementation](src/retrieval/retrieval_pipeline.py)

| Stage | Default behavior |
| --- | --- |
| Vector search | Embed the question and retrieve up to 100 candidate passages, filtered by the chat's document IDs in the web path. |
| Reranking | Score query–passage pairs with the MiniLM cross-encoder and keep up to 25 results. |
| Page expansion | Start from the pages in the ranked results. Walk one hop with up to 10 neighbors per expansion, using sequential edges and semantic neighbors at similarity 0.75 or above. Limit traversal to permitted documents and fetch additional chunks from SQLite. |
| Context assembly | Deduplicate passages by chunk ID, order them by relevance, and fit them into the configured 8,192-token passage budget. Assign citation indices before generation. |

**Generation and delivery.** Ollama is the default. If the user selects a cloud provider, the live prompt sent to it can include retrieved document text and a clarification derived from chat history. The response generator maps recognized citation numbers back to retrieved passages. The browser displays page and available line ranges and links to the authorized PDF route with a page fragment. [Response generator](src/generation/response_generator.py) · [Streaming bridge](src/api/services/streaming.py) · [Browser chat](src/web/static/js/chat.js)

## What happens when requests overlap?

One web process owns the embedded index. Retrieval and index writes acquire an in-process lock when accessing shared index resources. The retrieval worker closes its Qdrant client before answer generation starts, so another chat can retrieve while the first streams tokens. A dedicated thread passes generated tokens through a queue to FastAPI's event stream. Run a single web process for each data directory and stop it before using a standalone CLI process on that index. [Index lock](src/indexing/vector_store.py) · [Concurrency regression test](tests/unit/test_chats.py)

## Identity and data boundaries

Passwords are hashed with bcrypt. A cookie identifies a server-side session, and logout deletes that session. A user supplies optional provider keys through settings. The app encrypts stored keys with Fernet using the installation's stable `SECRET_KEY`. An account's shared library is available across that account's chats. CLI imports form a separate collection visible to signed-in users. The CLI has direct filesystem access and operates outside browser account boundaries. [Authentication](src/auth/) · [Settings routes](src/api/routes/settings.py) · [CLI query](src/cli/commands/query.py)

## What the evaluation records

For a completed query, the log captures allowed and retrieved document IDs, retrieved passage IDs, provider, available token counts, measured stage times, estimated provider cost, and citation signals. It can also hold user feedback or record a deviation such as an empty library or provider failure. Users see their own logs. Admins can select an all-user view. [Query log writer](src/eval/service.py) · [Evaluation routes](src/api/routes/eval.py)

| Signal | Interpretation |
| --- | --- |
| Citation check | Flags out-of-range source numbers and substantial uncited answers. Unchecked answers display **Not evaluated**. Opening the passage lets a reader judge whether it supports the claim. |
| Total time | Sum of instrumented retrieval stages and generation. Browser time also includes other work such as local follow-up rewriting. |
| Estimated cost | Provider pricing estimate where supported. Local inference still uses host compute. |
| Feedback | An explicit user rating tied to the answer. An unrated answer contributes no user judgment. |

## Verify the implementation

The unit suite covers source isolation, stale previews, job recovery, overlapping chats, graph filtering, citation formatting, and evaluation handling. The live integration test creates a synthetic PDF in a scratch index, checks embedding and graph creation, queries a real Ollama model and verifies that retrieval and timing data reach the response. Its nonempty-answer check establishes pipeline execution. A reader can check the two recorded factual answers directly against the included page. [Unit tests](tests/unit/) · [Live integration test](tests/integration/test_live_ollama_pipeline.py) · [CI workflow](.github/workflows/tests.yml) · [Demo source PDF](docs/media/sample-inventory.pdf)
