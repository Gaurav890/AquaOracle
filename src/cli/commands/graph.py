"""Page-level semantic graph management CLI commands."""

import click
from rich.console import Console
from rich.table import Table

from src.core.config import settings, load_model_config, load_retrieval_config
from src.embedding.ollama_embedder import OllamaEmbedder
from src.graph.graph_store import get_graph_store
from src.indexing.metadata_store import MetadataStore

console = Console()


@click.group()
def graph():
    """Manage the page-level semantic graph used for retrieval expansion."""
    pass


@graph.command()
def rebuild():
    """Rebuild the page graph from scratch, from every document already in
    the metadata store. Use after changing similarity_threshold in
    retrieval.yaml (existing edges don't retroactively update), or if the
    graph file is missing/corrupted."""
    model_config = load_model_config()
    retrieval_config = load_retrieval_config()

    metadata_store = MetadataStore(settings.full_metadata_db_path)
    embedder = OllamaEmbedder(
        model=settings.ollama_embed_model,
        host=settings.ollama_host,
        batch_size=model_config.embed_batch_size,
    )

    graph_store = get_graph_store()
    graph_store.clear()

    documents = metadata_store.list_documents()
    if not documents:
        console.print("[yellow]No documents in the metadata store — nothing to build.[/yellow]")
        return

    with console.status("[cyan]Rebuilding page graph...") as status:
        for doc in documents:
            doc_id = doc["doc_id"]
            status.update(f"[cyan]Processing {doc_id}...")
            chunks = metadata_store.list_chunks(doc_id)
            page_texts: dict = {}
            for chunk in chunks:
                for page in chunk.get("page_numbers", []):
                    page_texts.setdefault(page, []).append(chunk.get("text", ""))
            page_texts = {page: "\n".join(pieces) for page, pieces in page_texts.items()}
            graph_store.add_document_pages(
                doc_id,
                page_texts,
                embedder,
                similarity_threshold=retrieval_config.graph_similarity_threshold,
                include_sequential=retrieval_config.graph_include_sequential,
            )

    graph_store.save()
    stats = graph_store.stats()
    console.print(f"[green]Rebuilt page graph: {stats['nodes']} nodes, {stats['edges']} edges[/green]")


@graph.command()
def stats():
    """Show page graph node/edge counts."""
    graph_store = get_graph_store()
    result = graph_store.stats()

    table = Table(title="Page Graph Stats")
    table.add_column("Metric")
    table.add_column("Value", justify="right")
    table.add_row("Nodes (pages)", str(result["nodes"]))
    table.add_row("Edges", str(result["edges"]))
    console.print(table)
