"""Web UI CLI command."""

import click
import uvicorn
from rich.console import Console

from src.core.config import settings

console = Console()


@click.command()
@click.option('--port', default=None, type=int, help='Port to serve on (default: from settings)')
@click.option(
    '--host', default='127.0.0.1',
    help=(
        'Interface to bind. Keep the default for local-only use. Inside Docker (or to allow '
        'other devices on your network to connect), pass --host 0.0.0.0 explicitly — binding to '
        'loopback inside a container makes the app unreachable through a published port even '
        'with -p, since only traffic from within that container\'s own network namespace can '
        'reach it. Not exposed via `make web` beyond the container boundary unless you also open '
        'this port on your firewall/router.'
    ),
)
def web(port, host):
    """
    Launch the web UI — chat-based Q&A plus document management.

    Example:
        rag web
        rag web --port 8080
        rag web --host 0.0.0.0   # required inside Docker
    """
    resolved_port = port or settings.web_ui_port
    console.print(f"\n[bold cyan]Starting web UI[/bold cyan] at [bold]http://{host}:{resolved_port}[/bold]\n")

    uvicorn.run("src.api.main:create_app", factory=True, host=host, port=resolved_port)
