"""Tests for GraphStore: node/edge construction and, most importantly,
that expand() never crosses a document-scoping boundary — the one thing
standing between a chat and another user's document content once
expansion chunks are appended downstream (nothing after that re-checks
doc_id membership)."""

import pytest

from src.graph.graph_store import GraphStore, _cosine_similarity, node_key


class FakeEmbedder:
    """Returns a fixed embedding per input text, keyed by exact text match
    — lets tests control similarity precisely without a real Ollama call."""

    def __init__(self, by_text):
        self.by_text = by_text

    def embed_batch(self, texts, show_progress=False):
        return [self.by_text[t] for t in texts]


@pytest.fixture
def store(tmp_path):
    return GraphStore(path=tmp_path / "graph.pkl")


def test_cosine_similarity_identical_vectors_is_one():
    assert _cosine_similarity([1, 0, 0], [1, 0, 0]) == pytest.approx(1.0)


def test_cosine_similarity_orthogonal_vectors_is_zero():
    assert _cosine_similarity([1, 0, 0], [0, 1, 0]) == pytest.approx(0.0)


def test_add_document_pages_creates_sequential_edges(store):
    embedder = FakeEmbedder({"page1": [1, 0, 0], "page2": [0, 1, 0], "page3": [0, 0, 1]})
    store.add_document_pages(
        "docA", {1: "page1", 2: "page2", 3: "page3"}, embedder, similarity_threshold=0.99
    )

    assert store.graph.has_edge(node_key("docA", 1), node_key("docA", 2))
    assert store.graph.has_edge(node_key("docA", 2), node_key("docA", 3))
    assert not store.graph.has_edge(node_key("docA", 1), node_key("docA", 3))
    edge = store.graph.edges[node_key("docA", 1), node_key("docA", 2)]
    assert edge["kind"] == "sequential"


def test_add_document_pages_skips_sequential_when_disabled(store):
    embedder = FakeEmbedder({"page1": [1, 0, 0], "page2": [0, 1, 0]})
    store.add_document_pages(
        "docA", {1: "page1", 2: "page2"}, embedder, similarity_threshold=0.99, include_sequential=False
    )

    assert not store.graph.has_edge(node_key("docA", 1), node_key("docA", 2))


def test_semantic_edge_added_only_above_threshold(store):
    # Identical text -> identical embedding -> similarity 1.0, above threshold.
    embedder = FakeEmbedder({"about legionella": [1, 0, 0], "unrelated topic": [0, 1, 0]})
    store.add_document_pages("docA", {1: "about legionella"}, embedder, similarity_threshold=0.9)
    store.add_document_pages("docB", {1: "about legionella"}, embedder, similarity_threshold=0.9)
    store.add_document_pages("docC", {1: "unrelated topic"}, embedder, similarity_threshold=0.9)

    assert store.graph.has_edge(node_key("docA", 1), node_key("docB", 1))
    assert not store.graph.has_edge(node_key("docA", 1), node_key("docC", 1))


def test_expand_finds_sequential_neighbor(store):
    embedder = FakeEmbedder({"p1": [1, 0, 0], "p2": [0, 1, 0], "p3": [0, 0, 1]})
    store.add_document_pages("docA", {1: "p1", 2: "p2", 3: "p3"}, embedder, similarity_threshold=0.99)

    result = store.expand({node_key("docA", 1)}, max_hops=1)

    assert result == [node_key("docA", 2)]


def test_expand_respects_max_hops(store):
    embedder = FakeEmbedder({"p1": [1, 0, 0], "p2": [0, 1, 0], "p3": [0, 0, 1]})
    store.add_document_pages("docA", {1: "p1", 2: "p2", 3: "p3"}, embedder, similarity_threshold=0.99)

    one_hop = store.expand({node_key("docA", 1)}, max_hops=1)
    two_hops = store.expand({node_key("docA", 1)}, max_hops=2)

    assert node_key("docA", 3) not in one_hop
    assert node_key("docA", 3) in two_hops


def test_expand_respects_max_neighbors(store):
    same_vec = [1, 0, 0]
    embedder = FakeEmbedder({f"p{i}": same_vec for i in range(6)} | {"seed": same_vec})
    store.add_document_pages("docA", {0: "seed"}, embedder, similarity_threshold=0.9)
    for i in range(1, 6):
        store.add_document_pages(f"doc{i}", {1: f"p{i}"}, embedder, similarity_threshold=0.9)

    result = store.expand({node_key("docA", 0)}, max_hops=1, max_neighbors=2)

    assert len(result) == 2


def test_expand_never_crosses_scoping_boundary_even_when_strongly_connected(store):
    """The critical test: docB is maximally similar to docA (same vector,
    guaranteed edge) but is NOT in allowed_doc_ids — expand() must never
    return it, even as a single hop from an authorized seed."""
    same_vec = [1, 0, 0]
    embedder = FakeEmbedder({"a": same_vec, "b": same_vec})
    store.add_document_pages("docA", {1: "a"}, embedder, similarity_threshold=0.9)
    store.add_document_pages("docB", {1: "b"}, embedder, similarity_threshold=0.9)
    assert store.graph.has_edge(node_key("docA", 1), node_key("docB", 1))  # sanity: strongly connected

    result = store.expand(
        {node_key("docA", 1)}, max_hops=2, allowed_doc_ids={"docA"}
    )

    assert node_key("docB", 1) not in result


def test_expand_disallowed_node_not_used_as_hop_through_springboard(store):
    """docB is out of scope but sits between docA and docC in the graph —
    expand() must not traverse THROUGH docB to reach docC."""
    # a-b and b-c both cosine ~0.707 (above threshold); a-c cosine 0.0 (below)
    # — reaching C from A is only possible by hopping through B.
    v_a, v_b, v_c = [1, 0], [0.7, 0.7], [0, 1]
    embedder = FakeEmbedder({"a": v_a, "b": v_b, "c": v_c})
    store.add_document_pages("docA", {1: "a"}, embedder, similarity_threshold=0.5)
    store.add_document_pages("docB", {1: "b"}, embedder, similarity_threshold=0.5)
    store.add_document_pages("docC", {1: "c"}, embedder, similarity_threshold=0.5)
    assert store.graph.has_edge(node_key("docA", 1), node_key("docB", 1))
    assert store.graph.has_edge(node_key("docB", 1), node_key("docC", 1))

    result = store.expand(
        {node_key("docA", 1)}, max_hops=2, allowed_doc_ids={"docA", "docC"}
    )

    assert node_key("docB", 1) not in result
    assert node_key("docC", 1) not in result  # only reachable via docB


def test_expand_unrestricted_when_allowed_doc_ids_is_none(store):
    """No scoping concept for the CLI path — expand() must return
    everything reachable when allowed_doc_ids isn't passed at all."""
    same_vec = [1, 0, 0]
    embedder = FakeEmbedder({"a": same_vec, "b": same_vec})
    store.add_document_pages("docA", {1: "a"}, embedder, similarity_threshold=0.9)
    store.add_document_pages("docB", {1: "b"}, embedder, similarity_threshold=0.9)

    result = store.expand({node_key("docA", 1)}, max_hops=1, allowed_doc_ids=None)

    assert node_key("docB", 1) in result


def test_save_and_load_round_trips(tmp_path):
    embedder = FakeEmbedder({"p1": [1, 0, 0], "p2": [0, 1, 0]})
    store = GraphStore(path=tmp_path / "graph.pkl")
    store.add_document_pages("docA", {1: "p1", 2: "p2"}, embedder, similarity_threshold=0.99)
    store.save()

    reloaded = GraphStore(path=tmp_path / "graph.pkl")

    assert reloaded.stats() == store.stats()
    assert reloaded.graph.has_edge(node_key("docA", 1), node_key("docA", 2))


def test_stats_reports_node_and_edge_counts(store):
    embedder = FakeEmbedder({"p1": [1, 0, 0], "p2": [0, 1, 0]})
    store.add_document_pages("docA", {1: "p1", 2: "p2"}, embedder, similarity_threshold=0.99)

    stats = store.stats()

    assert stats["nodes"] == 2
    assert stats["edges"] == 1
