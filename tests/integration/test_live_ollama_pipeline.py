"""Integration test: the full ingest -> retrieve -> generate pipeline
against a REAL running Ollama instance — no mocked embeddings, reranker, or
LLM calls anywhere.

Not part of the default `poetry run pytest` (see pyproject.toml's
testpaths=["tests/unit"]) since it needs Ollama actually running locally
with this project's configured models. Run explicitly:

    poetry run pytest tests/integration -v

Skips itself (rather than failing) if Ollama isn't reachable, so it's safe
to leave in a normal `pytest tests/` sweep too.
"""

import os
import socket
import pymupdf

import pytest

from src.core.config import settings


def _ollama_reachable() -> bool:
    try:
        with socket.create_connection(("127.0.0.1", 11434), timeout=1):
            return True
    except OSError:
        return False


pytestmark = pytest.mark.skipif(
    not os.environ.get("GITHUB_ACTIONS") and not _ollama_reachable(),
    reason="Ollama is not reachable on localhost:11434 — start it to run this test"
)


@pytest.fixture
def scratch_index(tmp_path, monkeypatch):
    """Points the pipeline at a throwaway metadata DB + vector store + page
    graph so this never touches the real project's data/ directory. The
    graph store is a module-level singleton (src/graph/graph_store.py) — it
    must be reset too, or ingest_pdf() would write into whatever graph was
    already loaded (pointing at the real data/graph_db/ if this is the
    first thing in the process to touch it, or a previous test's scratch
    path otherwise)."""
    monkeypatch.setattr(settings, "metadata_db_path", tmp_path / "metadata.db")
    monkeypatch.setattr(settings, "vector_store_path", tmp_path / "vector_store")
    monkeypatch.setattr(settings, "graph_db_path", tmp_path / "graph_db")

    import src.graph.graph_store as graph_store_module
    graph_store_module.reset_graph_store_singleton()

    yield settings

    graph_store_module.reset_graph_store_singleton()


def test_full_ingest_and_query_pipeline_against_real_ollama(scratch_index, tmp_path):
    fixture_pdf = tmp_path / "archive.pdf"
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        page.insert_textbox((50, 50, 500, 500), (
            "The spring archive holds forty-two maps. Staff photographed each map twice, "
            "recorded the shelf number and stored each sheet in its own sleeve. "
            "The inventory began in March and finished in June."
        ))
        pdf.save(fixture_pdf)

    from src.document_processing.ingestion_service import ingest_pdf

    result = ingest_pdf(fixture_pdf)

    assert result.success, f"ingestion failed: {result.error}"
    assert result.chunks > 0
    assert result.failed_embeddings == 0, "one or more chunks failed to embed against the real Ollama instance"

    from src.graph.graph_store import get_graph_store

    graph_stats = get_graph_store().stats()
    assert graph_stats["nodes"] == result.pages, "one page graph node expected per PDF page"

    from src.api.services.chat_service import build_response_generator

    response_gen, vector_store = build_response_generator(provider="ollama")
    try:
        response = response_gen.generate(
            question="What is this document about?",
            top_k=10,
            top_n=5,
        )
    finally:
        vector_store.close()

    assert response.answer.strip() != "", "real Ollama generation returned an empty answer"
    assert response.metadata["retrieved_chunks"] > 0, "vector search found nothing in the freshly-ingested index"
    assert response.metadata["model"]
    # Real timing/usage instrumentation (added for the Eval tab) should be
    # populated end-to-end too, not just in the mocked unit tests.
    assert response.metadata["timing_ms"]["generation"] is not None
    assert response.metadata["timing_ms"]["vector_search"] is not None
