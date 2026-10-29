"""Complete retrieval pipeline orchestration."""

import time
from typing import List, Dict, Any, Optional
from dataclasses import dataclass
from loguru import logger

from src.graph.graph_store import node_key
from src.retrieval.vector_retriever import VectorRetriever
from src.retrieval.reranker import Reranker
from src.retrieval.context_assembler import ContextAssembler


@dataclass
class RetrievalResult:
    """Result from retrieval pipeline."""

    chunks: List[Dict[str, Any]]
    citation_map: Dict[str, Any]
    total_tokens: int
    metadata: Dict[str, Any]


class RetrievalPipeline:
    """
    Complete multi-stage retrieval pipeline.

    Stages:
    1. Vector search → Top K candidates
    2. Re-ranking → Top N chunks
    3. Graph expansion → Add related context (TODO)
    4. Context assembly → Build final context
    """

    def __init__(
        self,
        vector_retriever: VectorRetriever,
        reranker: Optional[Reranker] = None,
        context_assembler: Optional[ContextAssembler] = None,
        rerank_enabled: bool = True,
        graph_expansion_enabled: bool = False,
        graph_store=None,
        metadata_store=None,
        graph_max_hops: int = 1,
        graph_max_neighbors: int = 10,
        graph_similarity_threshold: float = 0.75,
        graph_include_sequential: bool = True,
    ):
        """
        Initialize retrieval pipeline.

        Args:
            vector_retriever: Vector retrieval component
            reranker: Re-ranking component
            context_assembler: Context assembly component
            rerank_enabled: Enable re-ranking stage
            graph_expansion_enabled: Enable graph expansion stage. Requires
                graph_store and metadata_store to actually do anything —
                silently skipped (with a warning) if either is missing.
            graph_store: src.graph.graph_store.GraphStore instance
            metadata_store: src.indexing.metadata_store.MetadataStore
                instance, used to fetch chunks for an expansion-found page
            graph_max_hops/max_neighbors/similarity_threshold/include_sequential:
                traversal bounds, see GraphStore.expand()
        """
        self.logger = logger.bind(name="RetrievalPipeline")
        self.vector_retriever = vector_retriever
        self.reranker = reranker or Reranker()
        self.context_assembler = context_assembler or ContextAssembler()
        self.rerank_enabled = rerank_enabled
        self.graph_expansion_enabled = graph_expansion_enabled
        self.graph_store = graph_store
        self.metadata_store = metadata_store
        self.graph_max_hops = graph_max_hops
        self.graph_max_neighbors = graph_max_neighbors
        self.graph_similarity_threshold = graph_similarity_threshold
        self.graph_include_sequential = graph_include_sequential

    def retrieve(
        self,
        query: str,
        top_k: int = 50,
        top_n: int = 10,
        doc_filter: Optional[Dict[str, Any]] = None,
    ) -> RetrievalResult:
        """
        Execute full retrieval pipeline.

        Args:
            query: Search query
            top_k: Number of candidates from vector search
            top_n: Number of final chunks after re-ranking
            doc_filter: Filter by document metadata

        Returns:
            RetrievalResult with chunks and citation map
        """
        self.logger.info(f"Starting retrieval pipeline for query: {query[:50]}...")

        metadata = {
            "query": query,
            "stages": [],
            "timing_ms": {},
        }

        # Stage 1: Vector Search
        self.logger.info(f"Stage 1: Vector search (top_k={top_k})")
        stage_start = time.perf_counter()
        vector_results = self.vector_retriever.retrieve(
            query=query,
            top_k=top_k,
            doc_filter=doc_filter,
        )
        metadata["timing_ms"]["vector_search"] = round((time.perf_counter() - stage_start) * 1000, 1)
        metadata["stages"].append({
            "stage": "vector_search",
            "results_count": len(vector_results),
            "top_k": top_k,
        })

        current_results = vector_results

        # Stage 2: Re-ranking
        if self.rerank_enabled and self.reranker:
            self.logger.info(f"Stage 2: Re-ranking (top_n={top_n})")
            stage_start = time.perf_counter()
            current_results = self.reranker.rerank(
                query=query,
                chunks=current_results,
                top_n=top_n,
            )
            metadata["timing_ms"]["rerank"] = round((time.perf_counter() - stage_start) * 1000, 1)
            metadata["stages"].append({
                "stage": "reranking",
                "results_count": len(current_results),
                "top_n": top_n,
            })

        # Stage 3: Graph Expansion
        if self.graph_expansion_enabled:
            if not self.graph_store or not self.metadata_store:
                self.logger.warning(
                    "Stage 3: graph_expansion_enabled but graph_store/metadata_store not "
                    "provided — skipping."
                )
            else:
                self.logger.info(f"Stage 3: Graph expansion (max_hops={self.graph_max_hops})")
                stage_start = time.perf_counter()

                seed_pages = set()
                covered_doc_pages = set()
                for chunk in current_results:
                    doc_id = chunk.get("doc_id")
                    if not doc_id:
                        continue
                    for page in chunk.get("page_numbers", []):
                        seed_pages.add(node_key(doc_id, page))
                        covered_doc_pages.add((doc_id, page))

                allowed_doc_ids = None
                if doc_filter and "doc_id" in doc_filter:
                    value = doc_filter["doc_id"]
                    allowed_doc_ids = set(value) if isinstance(value, (list, tuple, set)) else {value}

                expansion_keys = self.graph_store.expand(
                    seed_pages,
                    max_hops=self.graph_max_hops,
                    max_neighbors=self.graph_max_neighbors,
                    similarity_threshold=self.graph_similarity_threshold,
                    include_sequential=self.graph_include_sequential,
                    allowed_doc_ids=allowed_doc_ids,
                )

                existing_chunk_ids = {c.get("chunk_id") for c in current_results}
                chunks_added = 0
                for key in expansion_keys:
                    page_info = self.graph_store.page_key_to_doc_and_page(key)
                    if not page_info:
                        continue
                    doc_id, page = page_info["doc_id"], page_info["page_number"]
                    if (doc_id, page) in covered_doc_pages:
                        continue  # already represented via vector search/rerank
                    for chunk in self.metadata_store.list_chunks(doc_id):
                        if page not in chunk.get("page_numbers", []):
                            continue
                        if chunk.get("chunk_id") in existing_chunk_ids:
                            continue
                        expansion_chunk = dict(chunk)
                        expansion_chunk["source"] = "graph_expansion"
                        current_results.append(expansion_chunk)
                        existing_chunk_ids.add(chunk.get("chunk_id"))
                        chunks_added += 1

                metadata["timing_ms"]["graph_expansion"] = round((time.perf_counter() - stage_start) * 1000, 1)
                metadata["stages"].append({
                    "stage": "graph_expansion",
                    "seed_pages": len(seed_pages),
                    "expansion_pages": len(expansion_keys),
                    "chunks_added": chunks_added,
                })

        # Stage 4: Context Assembly
        self.logger.info("Stage 4: Context assembly")
        final_chunks, citation_map = self.context_assembler.assemble(
            chunks=current_results,
            query=query,
        )

        # Calculate total tokens
        total_tokens = sum(len(chunk.get("text", "")) // 4 for chunk in final_chunks)

        metadata["stages"].append({
            "stage": "context_assembly",
            "final_chunks": len(final_chunks),
            "total_tokens": total_tokens,
        })

        result = RetrievalResult(
            chunks=final_chunks,
            citation_map=citation_map,
            total_tokens=total_tokens,
            metadata=metadata,
        )

        self.logger.info(f"Retrieval complete: {len(final_chunks)} chunks, {total_tokens} tokens")
        return result
