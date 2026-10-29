"""Corpus-wide page-level graph: semantic similarity + sequential edges
between pages, used for query-time retrieval expansion
(src/retrieval/retrieval_pipeline.py's Stage 3).

Nodes are pages (`f"{doc_id}::{page_number}"`), not chunks — a page's own
embedding is computed once from the concatenated text of every chunk that
touches it. Chunk vectors are never read back from Qdrant anywhere in this
codebase (only written), so this is deliberately decoupled from the
chunk-level vector store rather than trying to reuse those embeddings.
"""

import pickle
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

import networkx as nx
from loguru import logger

from src.core.config import settings


def node_key(doc_id: str, page: int) -> str:
    return f"{doc_id}::{page}"


def _cosine_similarity(a: List[float], b: List[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    norm_a = sum(x * x for x in a) ** 0.5
    norm_b = sum(y * y for y in b) ** 0.5
    if norm_a == 0 or norm_b == 0:
        return 0.0
    return dot / (norm_a * norm_b)


class GraphStore:
    """Wraps one persisted networkx.Graph. Safe to hold warm across an
    entire `rag ingest` directory run or the life of the web server process
    — unlike VectorStore/Qdrant, an in-memory networkx graph has no
    exclusive-lock concern, so there's no open/use/close-per-request dance
    needed here."""

    def __init__(self, path: Optional[Path] = None):
        self.logger = logger.bind(name="GraphStore")
        self.path = path or (settings.full_graph_db_path / "page_graph.pkl")
        self.graph = self._load()

    def _load(self) -> nx.Graph:
        if self.path.exists():
            try:
                with open(self.path, "rb") as f:
                    return pickle.load(f)
            except Exception as e:
                self.logger.error(f"Failed to load graph from {self.path}, starting fresh: {e}")
        return nx.Graph()

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path, "wb") as f:
            pickle.dump(self.graph, f)

    def clear(self) -> None:
        self.graph = nx.Graph()

    def add_document_pages(
        self,
        doc_id: str,
        page_texts: Dict[int, str],
        embedder,
        similarity_threshold: float = 0.75,
        include_sequential: bool = True,
    ) -> None:
        """Adds one node per page in page_texts, with sequential edges to
        adjacent pages in the same document and semantic edges to any
        existing page (in any document, including other new pages from
        this same call) scoring at or above similarity_threshold."""
        if not page_texts:
            return

        pages = sorted(page_texts.keys())
        texts = [page_texts[p] for p in pages]
        embeddings = embedder.embed_batch(texts, show_progress=False)

        new_nodes = []
        for page, embedding in zip(pages, embeddings):
            if embedding is None:
                continue
            key = node_key(doc_id, page)
            self.graph.add_node(key, doc_id=doc_id, page_number=page, embedding=embedding)
            new_nodes.append((key, page, embedding))

        if include_sequential:
            for i in range(len(new_nodes) - 1):
                key_a, page_a, _ = new_nodes[i]
                key_b, page_b, _ = new_nodes[i + 1]
                if page_b == page_a + 1:
                    self.graph.add_edge(key_a, key_b, kind="sequential", weight=1.0)

        for key_a, _, embedding_a in new_nodes:
            for key_b, data_b in self.graph.nodes(data=True):
                if key_b == key_a:
                    continue
                other_embedding = data_b.get("embedding")
                if not other_embedding:
                    continue
                score = _cosine_similarity(embedding_a, other_embedding)
                if score >= similarity_threshold:
                    self.graph.add_edge(key_a, key_b, kind="semantic", weight=score)

    def expand(
        self,
        seed_pages: Set[str],
        max_hops: int = 1,
        max_neighbors: int = 10,
        similarity_threshold: float = 0.75,
        include_sequential: bool = True,
        allowed_doc_ids: Optional[Set[str]] = None,
    ) -> List[str]:
        """Page keys reachable from seed_pages within max_hops, excluding
        the seeds themselves.

        When allowed_doc_ids is given, a node is never visited — as a
        result OR as a hop-through springboard to reach further nodes —
        unless its doc_id is in that set. This is the only thing standing
        between a chat and another user's document content once expansion
        chunks are appended downstream: nothing after this re-checks
        doc_id membership (see src/retrieval/retrieval_pipeline.py).
        allowed_doc_ids=None means unrestricted (the CLI's existing
        "sees the whole corpus" behavior, which has no scoping concept).
        """
        def is_allowed(key: str) -> bool:
            if allowed_doc_ids is None:
                return True
            data = self.graph.nodes.get(key)
            return bool(data) and data.get("doc_id") in allowed_doc_ids

        frontier = {s for s in seed_pages if s in self.graph and is_allowed(s)}
        visited = set(frontier)
        result: List[str] = []

        for _ in range(max_hops):
            next_frontier: Set[str] = set()
            for node in frontier:
                candidates = []
                for neighbor, edge_data in self.graph[node].items():
                    if neighbor in visited or not is_allowed(neighbor):
                        continue
                    kind = edge_data.get("kind")
                    if kind == "semantic" and edge_data.get("weight", 0) < similarity_threshold:
                        continue
                    if kind == "sequential" and not include_sequential:
                        continue
                    candidates.append((neighbor, edge_data.get("weight", 0)))
                candidates.sort(key=lambda x: x[1], reverse=True)
                for neighbor, _ in candidates[:max_neighbors]:
                    if neighbor not in visited:
                        visited.add(neighbor)
                        next_frontier.add(neighbor)
                        result.append(neighbor)
            frontier = next_frontier
            if not frontier:
                break

        return result

    def stats(self) -> Dict[str, int]:
        return {"nodes": self.graph.number_of_nodes(), "edges": self.graph.number_of_edges()}

    def page_key_to_doc_and_page(self, key: str) -> Optional[Dict[str, Any]]:
        data = self.graph.nodes.get(key)
        if not data:
            return None
        return {"doc_id": data["doc_id"], "page_number": data["page_number"]}


_graph_store: Optional[GraphStore] = None


def get_graph_store() -> GraphStore:
    global _graph_store
    if _graph_store is None:
        _graph_store = GraphStore()
    return _graph_store


def reset_graph_store_singleton() -> None:
    """Test-only: forces the next get_graph_store() call to load fresh
    (e.g. after monkeypatching settings.graph_db_path to a scratch path)."""
    global _graph_store
    _graph_store = None
