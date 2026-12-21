# AquaOracle

Ask a question about your PDFs, see which documents were searched, and open the cited page to check the answer. AquaOracle runs document indexing, retrieval, and answer generation locally by default. It includes a browser workspace for researchers and a command-line interface for indexing and querying a collection.

[**Watch the 58-second demo (MP4)**](docs/media/demo.mp4) · [Try the sample PDF](docs/media/sample-inventory.pdf) · [Explore the architecture](ARCHITECTURE.md)

[![AquaOracle workspace with an Add a PDF button, suggested questions and a preview of the searchable library. Open the demo video.](docs/media/01-workspace.png)](docs/media/demo.mp4)

## Try the recorded workflow

1. Create a local account, choose **Add a PDF**, and upload the [synthetic Alder Creek inventory](docs/media/sample-inventory.pdf). When indexing finishes, **Documents** lists the file and the composer shows **Attached PDFs**.
2. Ask **“How many survey maps did the archive team catalogue? Cite the source.”** In the recording, the answer is **forty-two**. Select its source chip to open the original PDF at page one.
3. Ask **“How many times was each one photographed?”** The recorded answer is **twice**. Open **Evaluations** and select the question to inspect its retrieved passage, provider, and timing.

| Choose the source | Check the answer |
| --- | --- |
| [![Documents drawer with the Alder Creek inventory marked ready to search](docs/media/02-source-scope.png)](docs/media/02-source-scope.png) | [![Two answers about the map inventory with clickable page and line references](docs/media/03-cited-conversation.png)](docs/media/03-cited-conversation.png) |
| The first ready attachment switches the chat from its shared library to its attached PDFs. | The follow-up uses recent messages in the same chat to resolve “each one.” |

The recording uses one synthetic page and a local model. Both answers matched the page and both source links returned the original PDF. Model waits are shortened in the video.

## Run locally

From the repository root, use Python 3.11, Poetry, and a running Ollama service. Download the two default models on the host. The cross-encoder reranker also downloads its weights on first use.

```bash
ollama pull llama3.1:8b
ollama pull nomic-embed-text
poetry install
```

For a fresh checkout, create the local settings file and generate a key. Paste the generated value into the empty `SECRET_KEY=` entry in `.env`. Keep that key across restarts so stored provider keys remain readable.

```bash
cp -n .env.example .env
poetry run python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

```bash
poetry run rag web
```

Open [the workspace on localhost](http://127.0.0.1:7860), choose **Sign up**, and create your own login. The local provider works without a cloud API key.

### Docker with Ollama on the host

With Docker Compose and a running host Ollama service, pull the same two models above. From the repository root, create `.env`, build the image, and generate a key inside it if this is your first setup.

```bash
cp -n .env.example .env
docker compose build
docker compose run --rm rag-platform python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Set `SECRET_KEY` in `.env` to that value for a new installation. If you already configured a key, keep it. Start the web server and open the same localhost address.

```bash
docker compose run --rm -p 127.0.0.1:7860:7860 rag-platform rag web --host 0.0.0.0
```

Compose uses `host.docker.internal:11434` to reach Ollama and mounts `./data` for persistence. If model requests fail, this command checks the model list from inside the container.

```bash
docker compose run --rm rag-platform curl -fsS http://host.docker.internal:11434/api/tags
```

## System architecture

![AquaOracle data flow from PDF upload through local indexing, scoped retrieval, generation, source links and query evaluation](docs/media/architecture.svg)

| Step | What happens |
| --- | --- |
| Index | FastAPI queues the upload. A background worker extracts page text, chunks it with line metadata, embeds passages with Ollama, and builds a page graph. |
| Select sources | The browser previews the next search. FastAPI checks the document IDs again before saving the question. If they changed while the user was typing, the draft is restored for review. |
| Retrieve | Embedded Qdrant finds candidate passages. A cross-encoder reranks them. A bounded NetworkX graph walk can add relevant pages within the same allowed document set. |
| Answer | The app fits passages into a context budget and streams the model's output. Recognized citations become links to the original PDF, with page and available line ranges. |
| Inspect | SQLite records the retrieved passages, provider, timing, token usage when available, and citation checks. A user can rate an answer or inspect an individual query. |

Ollama handles answers by default. Selecting a cloud provider for a chat sends the assembled prompt, including the question and retrieved document text, to that provider. PDF files, local indexes, and saved chats remain on the application host. [Full architecture, storage layout, concurrency, and failure handling](ARCHITECTURE.md)

## Read an evaluation

[![Evaluations page showing two real queries from the synthetic demo with citation checks and recorded latency](docs/media/04-evaluations.png)](docs/media/05-query-detail.png)

Select a question to compare its allowed documents with the passages actually retrieved. The dashboard's **Groundedness** indicator checks citation markers against the available passages. To judge whether the passage supports the claim, open the PDF. The latency column sums instrumented pipeline stages. In the recorded follow-up it showed **16.6 seconds** while the browser observed **45.0 seconds** from Send to completion. Local follow-up rewriting is one step outside that timer. [Full-size query detail](docs/media/05-query-detail.png)

## Use the CLI

The CLI works directly on the local collection. Command-line imports are available in the web app's shared library across users. Use the chat upload for account-owned files. Stop the web process before running a separate CLI operation against the same embedded vector index.

```bash
poetry run rag ingest docs/media/sample-inventory.pdf
poetry run rag index status
poetry run rag query "How many survey maps did the archive team catalogue?"
poetry run rag graph stats
```

For bulk indexing, pass a directory of PDFs to `rag ingest`. Use `rag query --no-graph` to run a query with graph expansion disabled. The [Makefile](Makefile) also provides Docker shortcuts.

## Configuration and tests

| Setting | Where to change it |
| --- | --- |
| Host, Ollama model names, data paths, session and key settings | [Environment template](.env.example) |
| Generation parameters, embedding dimensions and reranker model | [Model configuration](config/models.yaml) |
| Chunk size and overlap | [Chunking configuration](config/chunking.yaml) |
| Search candidates, reranking depth, graph neighbors and context budget | [Retrieval configuration](config/retrieval.yaml) |

```bash
poetry run pytest tests/unit
poetry run pytest tests/integration
```

The unit suite uses isolated fixtures. The integration test needs a running Ollama service and model weights to ingest a real PDF, retrieve passages, and generate an answer. GitHub Actions runs both suites for pull requests. [CI workflow](.github/workflows/tests.yml) · [Recorded passing run](https://github.com/Gaurav890/AquaOracle/actions/runs/50723253967) · [Project history and status](PROJECT_STATUS.md)

## License

All rights reserved.
