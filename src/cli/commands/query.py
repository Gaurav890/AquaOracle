"""Query CLI commands."""

import click
from rich.console import Console
from rich.live import Live
from rich.panel import Panel
from rich.spinner import Spinner
from loguru import logger

from src.core.config import settings, load_model_config, load_retrieval_config
from src.embedding.ollama_embedder import OllamaEmbedder
from src.graph.graph_store import get_graph_store
from src.indexing.metadata_store import MetadataStore
from src.indexing.vector_store import VectorStore
from src.retrieval.vector_retriever import VectorRetriever
from src.retrieval.reranker import Reranker
from src.retrieval.context_assembler import ContextAssembler
from src.retrieval.retrieval_pipeline import RetrievalPipeline
from src.generation.ollama_client import OllamaClient
from src.generation.response_generator import ResponseGenerator


console = Console()
model_config = load_model_config()
retrieval_config = load_retrieval_config()


@click.command()
@click.argument('question', required=False)
@click.option('--top-k', default=retrieval_config.vector_top_k, help='Number of candidates from vector search')
@click.option('--top-n', default=retrieval_config.rerank_top_n, help='Number of final chunks after re-ranking')
@click.option('--no-rerank', is_flag=True, help='Disable re-ranking')
@click.option('--no-graph', is_flag=True, help='Disable graph expansion (stage 3), even if retrieval.yaml enables it')
def query(question, top_k, top_n, no_rerank, no_graph):
    """
    Query the RAG system.

    Examples:
        rag query "What are CDC water quality standards?"
        rag query "What are water quality standards?" --top-k 100 --top-n 20
    """
    if not question:
        console.print("[yellow]Interactive query mode not yet implemented.[/yellow]")
        console.print("[yellow]Please provide a question as an argument.[/yellow]")
        return

    console.print(f"\n[bold cyan]Question:[/bold cyan] {question}\n")

    def answer_panel(text: str) -> Panel:
        return Panel(text, title="[bold green]Answer[/bold green]", border_style="green")

    try:
        with Live(Spinner("dots", text="Processing query..."), console=console, refresh_per_second=10) as live:
            # Initialize components
            embedder = OllamaEmbedder(
                model=settings.ollama_embed_model,
                host=settings.ollama_host,
                batch_size=model_config.embed_batch_size,
            )

            vector_store = VectorStore(
                path=settings.full_vector_store_path,
                embedding_dim=model_config.embed_dimensions,
            )

            vector_retriever = VectorRetriever(
                vector_store=vector_store,
                embedder=embedder,
                top_k=top_k,
            )

            rerank_enabled = (not no_rerank) and retrieval_config.rerank_enabled
            reranker = Reranker(model_name=model_config.reranker_model, top_n=top_n) if rerank_enabled else None

            graph_expansion_enabled = (not no_graph) and retrieval_config.graph_expansion_enabled

            context_assembler = ContextAssembler(
                max_context_tokens=retrieval_config.max_context_tokens,
            )

            retrieval_pipeline = RetrievalPipeline(
                vector_retriever=vector_retriever,
                reranker=reranker,
                context_assembler=context_assembler,
                rerank_enabled=rerank_enabled,
                graph_expansion_enabled=graph_expansion_enabled,
                graph_store=get_graph_store() if graph_expansion_enabled else None,
                metadata_store=MetadataStore(settings.full_metadata_db_path) if graph_expansion_enabled else None,
                graph_max_hops=retrieval_config.graph_max_hops,
                graph_max_neighbors=retrieval_config.graph_max_neighbors,
                graph_similarity_threshold=retrieval_config.graph_similarity_threshold,
                graph_include_sequential=retrieval_config.graph_include_sequential,
            )

            llm_client = OllamaClient(
                model=settings.ollama_llm_model,
                host=settings.ollama_host,
                temperature=model_config.llm_temperature,
                max_tokens=model_config.llm_max_tokens,
            )

            response_gen = ResponseGenerator(
                retrieval_pipeline=retrieval_pipeline,
                llm_client=llm_client,
            )

            # Generate response — retrieval runs first (fast, the spinner
            # above still shows), then generation streams token-by-token so
            # the answer appears progressively instead of after a single
            # ~20-30s wait. Total generation time is unchanged; this only
            # improves perceived latency.
            accumulated = []

            def on_token(piece: str) -> None:
                accumulated.append(piece)
                live.update(answer_panel("".join(accumulated)))

            response = response_gen.generate(
                question=question,
                top_k=top_k,
                top_n=top_n,
                on_token=on_token,
            )

        # Display sources
        console.print("\n[bold cyan]Sources:[/bold cyan]")
        console.print(response.formatted_sources)

        # Display metadata
        console.print(f"\n[dim]Retrieved {response.metadata['retrieved_chunks']} chunks, "
                     f"{response.metadata['total_tokens']} tokens[/dim]")

    except Exception as e:
        console.print(f"\n[bold red]Error:[/bold red] {e}")
        logger.exception("Query failed")
        raise click.Abort()
