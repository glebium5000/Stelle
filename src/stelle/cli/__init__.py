"""Typer app for the `stelle` command."""

from pathlib import Path
from typing import Annotated

import typer

from stelle import __version__
from stelle.cli import api, approvals, audit, data, secrets
from stelle.cli.common import (
    HERE,
    JsonOption,
    WorkspaceOption,
    fail,
    handle_errors,
    open_workspace,
    passphrase_for,
    print_json,
    stdout_is_tty,
)
from stelle.core.workspace import Workspace

app = typer.Typer(
    name="stelle",
    help="Local data workbench, API client and PDF toolkit.",
    no_args_is_help=True,
    # Rich tracebacks print local variables, which can hold secret values.
    pretty_exceptions_enable=False,
)
app.add_typer(api.app, name="api")
app.add_typer(approvals.app, name="approvals")
app.add_typer(audit.app, name="audit")
app.add_typer(data.app, name="data")
app.add_typer(secrets.app, name="secrets")


def _print_version(value: bool) -> None:
    if value:
        typer.echo(f"stelle {__version__}")
        raise typer.Exit()


@app.callback()
def root(
    version: Annotated[
        bool,
        typer.Option(
            "--version",
            help="Show the version and exit.",
            callback=_print_version,
            is_eager=True,
        ),
    ] = False,
) -> None:
    """Local data workbench, API client and PDF toolkit."""


@app.command()
@handle_errors
def init(
    path: Annotated[Path, typer.Argument(help="Where to create it.", file_okay=False)] = HERE,
) -> None:
    """Create a workspace: stelle.toml, sources.yaml, the folders and a .gitignore."""
    workspace = Workspace.init(path)
    typer.echo(f"Created a Stelle workspace in {workspace.root}.")


@app.command()
@handle_errors
def serve(
    workspace: WorkspaceOption = HERE,
    port: Annotated[
        int | None,
        typer.Option(min=1, max=65535, help="Port to use, or the next free one. Default 7240."),
    ] = None,
    no_browser: Annotated[bool, typer.Option("--no-browser", help="Don't open a browser.")] = False,
) -> None:
    """Start the local server and open Stelle in your browser."""
    from stelle.server.runtime import serve as run_server

    ws = open_workspace(workspace)
    passphrase = passphrase_for(ws.load_settings())

    def ready(url: str) -> None:
        from stelle.cli.browser import open_link
        from stelle.cli.session import ui_link

        address = url.split("/?", 1)[0]
        at_terminal = stdout_is_tty()
        stop = " Stop it with Ctrl+C." if at_terminal else ""
        typer.echo(f"Stelle is running at {address} for {ws.root}.{stop}")
        # The browser gets a one-time link through a private file, never the token itself.
        opened = not no_browser and open_link(ws, ui_link(ws))
        # The link carries the token, so only show it to a person at a terminal.
        if not opened and at_terminal:
            typer.echo(f"Open this link in your browser: {url}")

    run_server(ws, port=port, passphrase=passphrase, on_ready=ready)


@app.command()
@handle_errors
def stop(workspace: WorkspaceOption = HERE) -> None:
    """Stop the server running for a workspace, including one `stelle mcp` started."""
    from stelle.cli.session import NotRunningError, stop_server

    ws = open_workspace(workspace)
    try:
        pid = stop_server(ws)
    except NotRunningError as exc:
        fail(exc.message)
    typer.echo(f"Stopped Stelle for {ws.root} (process {pid}).")


@app.command()
@handle_errors
def status(workspace: WorkspaceOption = HERE, as_json: JsonOption = False) -> None:
    """Show whether a server is running for a workspace, where, and since when.

    Exits with 0 when one is running and answering, and 1 otherwise.
    """
    from stelle.cli.session import server_status

    ws = open_workspace(workspace)
    info = server_status(ws)
    if as_json:
        print_json(info)
    elif not info.running:
        typer.echo(f"No Stelle server is running for {ws.root}. Start one with `stelle serve`.")
    elif not info.answering:
        typer.echo(
            f"Stelle's server for {ws.root} (process {info.pid}) isn't answering. "
            "Stop it with `stelle stop`, or end the process yourself."
        )
    else:
        since = f", since {info.started_at:%Y-%m-%d %H:%M} UTC" if info.started_at else ""
        typer.echo(f"Stelle is running for {ws.root} at {info.url} (process {info.pid}){since}.")
    if not (info.running and info.answering):
        raise typer.Exit(1)


@app.command("open")
@handle_errors
def open_ui(
    workspace: WorkspaceOption = HERE,
    no_browser: Annotated[
        bool, typer.Option("--no-browser", help="Print the link instead of opening it.")
    ] = False,
) -> None:
    """Open the running server's UI in your browser, with a new one-time sign-in link."""
    from stelle.cli.browser import open_link
    from stelle.cli.session import NotRunningError, ui_link

    ws = open_workspace(workspace)
    try:
        url = ui_link(ws)
    except NotRunningError as exc:
        fail(exc.message)
    if not no_browser and open_link(ws, url):
        typer.echo(f"Opened Stelle for {ws.root} in your browser.")
        return
    # The link works once and expires in five minutes, so printing it is safe enough.
    typer.echo(f"Open this link in your browser. It works once: {url}")


@app.command()
@handle_errors
def mcp(workspace: WorkspaceOption = HERE) -> None:
    """Run the MCP bridge on stdio for Claude Code and other MCP clients."""
    from stelle.mcp.bridge import run as run_bridge

    run_bridge(open_workspace(workspace))


def main() -> None:
    app()
