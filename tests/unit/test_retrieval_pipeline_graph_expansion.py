"""Tests for RetrievalPipeline's Stage 3 (graph expansion): that it's wired
up correctly end-to-end, and — the most important case — that a chat's
doc_filter correctly becomes GraphStore.expand()'s allowed_doc_ids, so
expansion can never surface a document outside a chat's scope. GraphStore's
own traversal-level scoping logic is covered in test_graph_store.py; this
file covers the RetrievalPipeline plumbing around it.
"""

from src.retrieval.context_assembler import ContextAssembler
from src.retrieval.retrieval_pipeline import RetrievalPipeline


class FakeVectorRetriever:
    def __init__(self, results):
        self.results = results

    def retrieve(self, query, top_k, doc_filter=None):
        return list(self.results)


class FakeGraphStore:
    def __init__(self, expansion_keys, pages_by_key):
        self.expansion_keys = expansion_keys
        self.pages_by_key = pages_by_key
        self.last_expand_kwargs = None

    def expand(self, seed_pages, **kwargs):
        self.last_expand_kwargs = {"seed_pages": seed_pages, **kwargs}
        return self.expansion_keys

    def page_key_to_doc_and_page(self, key):
        return self.pages_by_key.get(key)


class FakeMetadataStore:
    def __init__(self, chunks_by_doc):
        self.chunks_by_doc = chunks_by_doc

    def list_chunks(self, doc_id):
        return list(self.chunks_by_doc.get(doc_id, []))


def make_pipeline(vector_results, graph_store, metadata_store, **kwargs):
    return RetrievalPipeline(
        vector_retriever=FakeVectorRetriever(vector_results),
        reranker=None,
        rerank_enabled=False,
        context_assembler=ContextAssembler(max_context_tokens=100000),
        graph_expansion_enabled=True,
        graph_store=graph_store,
        metadata_store=metadata_store,
        **kwargs,
    )


def test_expansion_chunks_are_added_to_final_results():
    vector_results = [{"chunk_id": "seed_chunk", "doc_id": "docA", "text": "seed", "page_numbers": [1]}]
    graph_store = FakeGraphStore(
        expansion_keys=["docA::2"],
        pages_by_key={"docA::2": {"doc_id": "docA", "page_number": 2}},
    )
    metadata_store = FakeMetadataStore({
        "docA": [{"chunk_id": "expansion_chunk", "doc_id": "docA", "text": "neighbor", "page_numbers": [2]}],
    })
    pipeline = make_pipeline(vector_results, graph_store, metadata_store)

    result = pipeline.retrieve(query="test")

    chunk_ids = {c["chunk_id"] for c in result.chunks}
    assert "seed_chunk" in chunk_ids
    assert "expansion_chunk" in chunk_ids
    graph_stage = next(s for s in result.metadata["stages"] if s["stage"] == "graph_expansion")
    assert graph_stage["chunks_added"] == 1


def test_expansion_skips_pages_already_covered_by_vector_search():
    """If vector search already returned a chunk from page 2, expansion
    must not re-fetch/re-add that same page's chunks again."""
    vector_results = [
        {"chunk_id": "seed_chunk", "doc_id": "docA", "text": "seed", "page_numbers": [1]},
        {"chunk_id": "already_have_page2", "doc_id": "docA", "text": "already here", "page_numbers": [2]},
    ]
    graph_store = FakeGraphStore(
        expansion_keys=["docA::2"],
        pages_by_key={"docA::2": {"doc_id": "docA", "page_number": 2}},
    )
    metadata_store = FakeMetadataStore({
        "docA": [
            {"chunk_id": "already_have_page2", "doc_id": "docA", "text": "already here", "page_numbers": [2]},
            {"chunk_id": "other_chunk_same_page", "doc_id": "docA", "text": "other", "page_numbers": [2]},
        ],
    })
    pipeline = make_pipeline(vector_results, graph_store, metadata_store)

    result = pipeline.retrieve(query="test")

    graph_stage = next(s for s in result.metadata["stages"] if s["stage"] == "graph_expansion")
    assert graph_stage["chunks_added"] == 0


def test_doc_filter_list_becomes_allowed_doc_ids_set():
    """The critical wiring check: a chat's doc_filter={"doc_id": [...]} must
    reach GraphStore.expand() as allowed_doc_ids, or expansion would search
    the whole corpus regardless of what the chat is actually scoped to."""
    vector_results = [{"chunk_id": "c1", "doc_id": "docA", "text": "x", "page_numbers": [1]}]
    graph_store = FakeGraphStore(expansion_keys=[], pages_by_key={})
    metadata_store = FakeMetadataStore({})
    pipeline = make_pipeline(vector_results, graph_store, metadata_store)

    pipeline.retrieve(query="test", doc_filter={"doc_id": ["docA", "docB"]})

    assert graph_store.last_expand_kwargs["allowed_doc_ids"] == {"docA", "docB"}


def test_doc_filter_single_value_becomes_singleton_allowed_doc_ids():
    vector_results = [{"chunk_id": "c1", "doc_id": "docA", "text": "x", "page_numbers": [1]}]
    graph_store = FakeGraphStore(expansion_keys=[], pages_by_key={})
    metadata_store = FakeMetadataStore({})
    pipeline = make_pipeline(vector_results, graph_store, metadata_store)

    pipeline.retrieve(query="test", doc_filter={"doc_id": "docA"})

    assert graph_store.last_expand_kwargs["allowed_doc_ids"] == {"docA"}


def test_no_doc_filter_means_unrestricted_expansion():
    """The CLI path — no doc_filter at all — must pass allowed_doc_ids=None
    through to GraphStore.expand() (its own documented "unrestricted" case),
    not an empty set (which would mean "nothing is allowed")."""
    vector_results = [{"chunk_id": "c1", "doc_id": "docA", "text": "x", "page_numbers": [1]}]
    graph_store = FakeGraphStore(expansion_keys=[], pages_by_key={})
    metadata_store = FakeMetadataStore({})
    pipeline = make_pipeline(vector_results, graph_store, metadata_store)

    pipeline.retrieve(query="test", doc_filter=None)

    assert graph_store.last_expand_kwargs["allowed_doc_ids"] is None


def test_graph_expansion_disabled_by_default_does_nothing():
    vector_results = [{"chunk_id": "c1", "doc_id": "docA", "text": "x", "page_numbers": [1]}]
    pipeline = RetrievalPipeline(
        vector_retriever=FakeVectorRetriever(vector_results),
        reranker=None,
        rerank_enabled=False,
        context_assembler=ContextAssembler(max_context_tokens=100000),
        graph_expansion_enabled=False,
    )

    result = pipeline.retrieve(query="test")

    assert [c["chunk_id"] for c in result.chunks] == ["c1"]
    assert not any(s["stage"] == "graph_expansion" for s in result.metadata["stages"])


def test_graph_expansion_enabled_without_stores_skips_gracefully():
    """graph_expansion_enabled=True but no graph_store/metadata_store
    provided must not raise — just skip the stage (with a logged warning)."""
    vector_results = [{"chunk_id": "c1", "doc_id": "docA", "text": "x", "page_numbers": [1]}]
    pipeline = RetrievalPipeline(
        vector_retriever=FakeVectorRetriever(vector_results),
        reranker=None,
        rerank_enabled=False,
        context_assembler=ContextAssembler(max_context_tokens=100000),
        graph_expansion_enabled=True,
        graph_store=None,
        metadata_store=None,
    )

    result = pipeline.retrieve(query="test")

    assert [c["chunk_id"] for c in result.chunks] == ["c1"]
