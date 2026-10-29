"""End-to-end test for `rag graph rebuild`/`stats`: builds the page graph
from documents already in the metadata store, using the real orchestration
code path (not just GraphStore in isolation, which test_graph_store.py
already covers)."""

import ollama
import pytest
from click.testing import CliRunner

from src.core.config import settings
from src.indexing.metadata_store import MetadataStore


@pytest.fixture
def scratch_env(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "metadata_db_path", tmp_path / "metadata.db")
    monkeypatch.setattr(settings, "graph_db_path", tmp_path / "graph_db")

    import src.graph.graph_store as graph_store_module
    graph_store_module.reset_graph_store_singleton()

    # GraphStore.add_document_pages calls embedder.embed_batch(), which uses
    # ollama.embed() (batch), not ollama.embeddings() (single-text) — must
    # return one vector per input text to match `input`'s length.
    monkeypatch.setattr(ollama, "embed", lambda model, input: {"embeddings": [[0.1] * 768 for _ in input]})

    yield

    graph_store_module.reset_graph_store_singleton()


def _seed_document(doc_id: str, pages: dict) -> None:
    """pages: {page_number: text}"""
    store = MetadataStore(settings.full_metadata_db_path)
    store.add_document(doc_id, {"file_name": f"{doc_id}.pdf", "file_path": f"/{doc_id}", "page_count": len(pages)})
    for i, (page, text) in enumerate(pages.items()):
        store.add_chunk(f"{doc_id}_chunk_{i}", doc_id, {
            "chunk_index": i, "text": text, "page_numbers": [page],
        })


def test_rebuild_builds_graph_from_existing_documents(scratch_env):
    _seed_document("docA", {1: "first page", 2: "second page"})
    _seed_document("docB", {1: "another document"})

    from src.cli.commands.graph import graph as graph_cli

    result = CliRunner().invoke(graph_cli, ["rebuild"])

    assert result.exit_code == 0, result.output
    assert "3 nodes" in result.output

    from src.graph.graph_store import get_graph_store

    stats = get_graph_store().stats()
    assert stats["nodes"] == 3  # docA has 2 pages, docB has 1


def test_rebuild_creates_sequential_edges_within_a_document(scratch_env):
    _seed_document("docA", {1: "first page", 2: "second page"})

    from src.cli.commands.graph import graph as graph_cli
    from src.graph.graph_store import node_key, get_graph_store

    CliRunner().invoke(graph_cli, ["rebuild"])

    assert get_graph_store().graph.has_edge(node_key("docA", 1), node_key("docA", 2))


def test_rebuild_with_no_documents_does_not_error(scratch_env):
    from src.cli.commands.graph import graph as graph_cli

    result = CliRunner().invoke(graph_cli, ["rebuild"])

    assert result.exit_code == 0, result.output


def test_stats_reflects_rebuilt_graph(scratch_env):
    _seed_document("docA", {1: "first page"})

    from src.cli.commands.graph import graph as graph_cli

    CliRunner().invoke(graph_cli, ["rebuild"])
    result = CliRunner().invoke(graph_cli, ["stats"])

    assert result.exit_code == 0, result.output
    assert "1" in result.output
