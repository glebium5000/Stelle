"""`stelle api`: send a saved request, and say which hosts a secret may go to.

A send goes through the running server when there is one, so it shares that
server's history and cookies. Otherwise it runs here. Either way it goes
through the dispatcher as `cli`.
"""

import json
from typing import Annotated, Any

import typer
from pydantic import JsonValue

from stelle.cli.common import (
    HERE,
    JsonOption,
    ServerClient,
    WorkspaceOption,
    echo,
    fail,
    handle_errors,
    open_workspace,
    passphrase_for,
    print_json,
)
from stelle.core.audit import AuditLog, user_change
from stelle.core.dispatcher import Completed, Dispatcher
from stelle.core.errors import StelleError
from stelle.core.workspace import Workspace
from stelle.server.runtime import open_dispatcher, running_cli

app = typer.Typer(help="Send saved API requests and manage where secrets may be sent.")
hosts_app = typer.Typer(help="Which hosts each secret may be sent to.")
cookies_app = typer.Typer(help="The cookies kept for each environment.")
app.add_typer(hosts_app, name="hosts")
app.add_typer(cookies_app, name="cookies")

WAIT_SECONDS = 280.0
"""How long `send` waits. Under the server client's read timeout."""


def _require_extra() -> None:
    try:
        import stelle.api  # noqa: F401  # pyright: ignore[reportUnusedImport]
    except ImportError:
        fail("The API client isn't installed. Install it with `uv sync --extra api`.")


def make_dispatcher(workspace: Workspace, passphrase: str | None) -> Dispatcher:
    """The dispatcher used when no server is running. Tests replace it."""
    return open_dispatcher(workspace, passphrase)


def _call(workspace: Workspace, action: str, args: dict[str, JsonValue]) -> dict[str, JsonValue]:
    info = running_cli(workspace)
    if info is not None:
        client = ServerClient(info)
        try:
            result = client.request("POST", f"/api/actions/{action}", json=args)
        finally:
            client.close()
        output: dict[str, JsonValue] = result["output"]
        return output
    from stelle.api.engine import close_engine

    dispatcher = make_dispatcher(workspace, passphrase_for(workspace.load_settings()))
    try:
        done = dispatcher.call(action, args, "cli")
        assert isinstance(done, Completed)  # only MCP callers are made to wait
        return done.output
    finally:
        close_engine(workspace)


@app.command("send")
@handle_errors
def send_command(
    request: Annotated[str, typer.Argument(help="The request, as <collection>/<path>, or its id.")],
    workspace: WorkspaceOption = HERE,
    env: Annotated[
        str | None, typer.Option("--env", "-e", help="The environment to send it with.")
    ] = None,
    as_json: JsonOption = False,
) -> None:
    """Send a saved request and print the response."""
    ws = open_workspace(workspace)
    _require_extra()
    from stelle.api.schema import SendOut

    args: dict[str, JsonValue] = {"request": request, "wait_seconds": WAIT_SECONDS}
    if env:
        args["environment"] = env
    out = SendOut.model_validate(_call(ws, "api_send_saved", args))
    if as_json:
        print_json(out)
        return
    for warning in out.warnings:
        echo(f"Warning: {warning}", err=True)
    if out.request is not None:
        echo(f"{out.request.method} {out.request.url}")
    response = out.response
    if response is None:
        echo(out.note or f"The request is {out.status}.")
        return
    line = f"{response.status} {response.reason}".strip()
    line += f"  {response.http_version}  {response.size_bytes:,} bytes"
    if out.timing is not None:
        line += f"  {out.timing.total_ms:.0f} ms"
    echo(line)
    for hop in out.redirects:
        echo(f"  after {hop.status} from {hop.url}")
    for header in response.headers:
        echo(f"{header.name}: {header.value}")
    echo()
    if response.body_text is not None:
        echo(response.body_text)
    elif response.size_bytes:
        kind = response.content_type or "binary data"
        echo(f"[{response.size_bytes:,} bytes of {kind}, not shown. Use --json to get it.]")
    if response.body_note:
        echo(response.body_note, err=True)
    echo(f"Saved in the history as {out.send_id}.", err=True)


def _bindings(workspace: Workspace) -> Any:
    _require_extra()
    from stelle.api.hosts import HostBindings

    return HostBindings(workspace)


@hosts_app.command("list")
@handle_errors
def hosts_list(workspace: WorkspaceOption = HERE, as_json: JsonOption = False) -> None:
    """List the hosts each secret may be sent to."""
    known: dict[str, list[str]] = _bindings(open_workspace(workspace)).all()
    if as_json:
        typer.echo(json.dumps({"hosts": known}, indent=2))
    elif known:
        for name, hosts in known.items():
            echo(f"{name}: {', '.join(hosts)}")
    else:
        echo(
            "No secret may be sent anywhere yet. "
            "Allow a host with `stelle api hosts set <secret> <host>`."
        )


@hosts_app.command("set")
@handle_errors
def hosts_set(
    name: Annotated[str, typer.Argument(help="The secret's name, like api_key.")],
    hosts: Annotated[
        list[str] | None,
        typer.Argument(help="Hosts it may go to: api.example.com or *.example.com."),
    ] = None,
    workspace: WorkspaceOption = HERE,
) -> None:
    """Replace the hosts a secret may be sent to. With no hosts, it may go nowhere."""
    ws = open_workspace(workspace)
    bindings = _bindings(ws)
    wanted = list(hosts or [])
    with user_change(
        AuditLog(ws),
        enabled=ws.load_settings().audit.log_ui_and_cli,
        actor="cli",
        tool="api_set_secret_hosts",
        args={"name": name, "hosts": [*wanted]},
        action_class="write",
    ) as record:
        saved: list[str] = bindings.set(name, wanted, "cli")
        record.result = {"hosts": len(saved)}
    if saved:
        echo(f"secret:{name} may now be sent to {', '.join(saved)} and nowhere else.")
    else:
        echo(f"secret:{name} may not be sent anywhere now.")


@cookies_app.command("clear")
@handle_errors
def cookies_clear(
    collection: Annotated[str, typer.Argument(help="The collection's folder name.")],
    workspace: WorkspaceOption = HERE,
    env: Annotated[
        str | None,
        typer.Option("--env", "-e", help="The environment. Leave out for sends without one."),
    ] = None,
) -> None:
    """Delete the cookies kept for a collection's environment."""
    ws = open_workspace(workspace)
    _require_extra()
    from stelle.api.cookies import CookieStore
    from stelle.api.store import CollectionStore

    store = CollectionStore(ws)
    store.collection(collection)
    if env is not None and env not in store.environment_names(collection):
        raise StelleError(
            "environment_not_found",
            f"{collection} has no environment called {env}. "
            f"It has: {', '.join(store.environment_names(collection)) or 'none'}.",
        )
    count = CookieStore(ws.state / "api" / "cookies").clear(collection, env)
    echo(f"Deleted {count} cookie{'' if count == 1 else 's'}.")
