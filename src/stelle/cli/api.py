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


# OAuth 2.0 sign-in and written-out credentials (STL-12)

auth_app = typer.Typer(help="OAuth 2.0 sign-in and the tokens Stelle keeps.")
api_secrets_app = typer.Typer(help="Credentials written out in request files.")
app.add_typer(auth_app, name="auth")
app.add_typer(api_secrets_app, name="secrets")

LOGIN_POLL_SECONDS = 1.0


def open_browser(url: str) -> bool:
    """Open `url` in the browser. Tests replace it."""
    import webbrowser

    return webbrowser.open(url)


def _local_engine(workspace: Workspace) -> Any:
    """The API engine, when no server is running. The caller closes it."""
    from stelle.api.engine import engine_of

    dispatcher = make_dispatcher(workspace, passphrase_for(workspace.load_settings()))
    return engine_of(workspace, dispatcher.settings, dispatcher.secrets)


@auth_app.command("login")
@handle_errors
def auth_login(
    request: Annotated[str, typer.Argument(help="The request, as <collection>/<path>.")],
    workspace: WorkspaceOption = HERE,
    env: Annotated[
        str | None, typer.Option("--env", "-e", help="The environment to sign in with.")
    ] = None,
    no_browser: Annotated[
        bool, typer.Option("--no-browser", help="Print the sign-in address instead.")
    ] = False,
) -> None:
    """Sign in with OAuth 2.0 in the browser and keep the token for the request."""
    import time

    ws = open_workspace(workspace)
    _require_extra()
    from stelle.api.oauth import LoginStarted, LoginStatus

    info = running_cli(ws)
    if info is None:
        fail(
            "Signing in needs the Stelle server, because the provider sends your browser "
            "back to it. Start it with `stelle serve`, then run this again."
        )
    client = ServerClient(info)
    try:
        started = LoginStarted.model_validate(
            client.request(
                "POST", "/api/oauth/logins", json={"request": request, "environment": env}
            )
        )
        if no_browser or not open_browser(started.authorization_url):
            echo("Open this address in your browser to sign in:")
            echo(started.authorization_url)
        else:
            echo("Sign in in the browser window that opened.")
        echo("Waiting for the sign-in to finish. Press Ctrl+C to stop.", err=True)
        deadline = time.monotonic() + started.expires_in + 5
        while True:
            status = LoginStatus.model_validate(
                client.request("GET", f"/api/oauth/logins/{started.login_id}")
            )
            if status.status == "done":
                summary = status.token.describe() if status.token else "token set"
                echo(f"Signed in. {summary}.")
                return
            if status.status in ("failed", "expired"):
                fail(status.error or "The sign-in didn't finish. Run this again.")
            if time.monotonic() > deadline:
                fail("The sign-in took more than ten minutes. Run this again.")
            time.sleep(LOGIN_POLL_SECONDS)
    finally:
        client.close()


@auth_app.command("status")
@handle_errors
def auth_status(
    request: Annotated[
        str | None,
        typer.Argument(help="The request, as <collection>/<path>. Leave out for every token."),
    ] = None,
    workspace: WorkspaceOption = HERE,
    env: Annotated[str | None, typer.Option("--env", "-e", help="The environment.")] = None,
    as_json: JsonOption = False,
) -> None:
    """Say whether OAuth 2.0 tokens are set and when they expire. Never the token."""
    ws = open_workspace(workspace)
    _require_extra()
    from stelle.api.engine import close_engine
    from stelle.api.oauth import TokenStatus

    info = running_cli(ws)
    if request is not None and info is not None:
        client = ServerClient(info)
        try:
            params = {"request": request, **({"environment": env} if env else {})}
            got = client.request("GET", "/api/oauth/token-status", params=params)
        finally:
            client.close()
        statuses = [TokenStatus.model_validate(got)]
    else:
        try:
            engine = _local_engine(ws)
            statuses = [engine.token_status(request, env)] if request else engine.oauth.statuses()
        finally:
            close_engine(ws)
    if as_json:
        data = [{**s.model_dump(mode="json"), "summary": s.describe()} for s in statuses]
        typer.echo(json.dumps({"tokens": data}, indent=2))
        return
    if not statuses:
        echo("Stelle keeps no OAuth 2.0 tokens yet. Sign in with `stelle api auth login`.")
    for status in statuses:
        where = f" ({status.collection})" if request is None and status.collection else ""
        echo(f"{status.reference}{where}: {status.describe()}")
        if status.hosts:
            echo(f"  It may be sent to {', '.join(status.hosts)}.")


@api_secrets_app.command("move")
@handle_errors
def secrets_move(
    request: Annotated[str, typer.Argument(help="The request, as <collection>/<path>.")],
    field: Annotated[
        str, typer.Argument(help="Where the credential is, such as auth.token or headers[0].")
    ],
    name: Annotated[str, typer.Argument(help="The secret's new name, like api_key.")],
    hosts: Annotated[
        list[str],
        typer.Option("--host", help="A host it may be sent to. Repeat for more than one."),
    ],
    workspace: WorkspaceOption = HERE,
) -> None:
    """Put a credential written out in a request file in the secret store.

    The file then has {{secret:<name>}} where the value was. Nothing else in it changes.
    """
    ws = open_workspace(workspace)
    _require_extra()
    from stelle.api.engine import close_engine
    from stelle.api.move import ACTION_CLASS, TOOL, Moved, move_to_secret_store

    args: dict[str, JsonValue] = {"request": request, "field": field, "name": name}
    info = running_cli(ws)
    if info is not None:
        client = ServerClient(info)
        try:
            got = client.request(
                "POST", "/api/requests/move-secret", json={**args, "hosts": [*hosts]}
            )
        finally:
            client.close()
        moved = Moved.model_validate(got)
    else:
        try:
            with user_change(
                AuditLog(ws),
                enabled=ws.load_settings().audit.log_ui_and_cli,
                actor="cli",
                tool=TOOL,
                args={**args, "hosts": [*hosts]},
                action_class=ACTION_CLASS,
            ) as record:
                moved = move_to_secret_store(_local_engine(ws), request, field, name, hosts, "cli")
                record.result = {"path": moved.path, "field": moved.field}
        finally:
            close_engine(ws)
    echo(f"{moved.path}: {moved.field} now reads {{{{secret:{name}}}}}.")
    echo(f"secret:{name} may be sent to {', '.join(moved.hosts)} and nowhere else.")


# Import and export


@app.command("import")
@handle_errors
def import_command(
    source: Annotated[
        str | None,
        typer.Argument(
            help="The file to import, or a Bruno collection's folder.", show_default=False
        ),
    ] = None,
    curl: Annotated[
        str | None, typer.Option("--curl", help="Import this curl command instead of a file.")
    ] = None,
    into: Annotated[
        str | None,
        typer.Option("--into", help="Add the requests to this collection instead of a new one."),
    ] = None,
    format: Annotated[
        str,
        typer.Option(
            "--format", help="auto, postman, bruno, insomnia, openapi or curl. auto works it out."
        ),
    ] = "auto",
    name: Annotated[
        str | None, typer.Option("--name", help="A name for the new collection.")
    ] = None,
    env_files: Annotated[
        list[str] | None,
        typer.Option("--env-file", help="A Postman environment file to import too. Repeatable."),
    ] = None,
    workspace: WorkspaceOption = HERE,
    as_json: JsonOption = False,
) -> None:
    """Import requests from Postman, Bruno, Insomnia, OpenAPI or a curl command."""
    from pathlib import Path

    ws = open_workspace(workspace)
    _require_extra()
    from stelle.api.importers.writer import ImportReport

    if (source is None) == (curl is None):
        fail("Give a file to import, or a curl command with --curl.")
    args: dict[str, JsonValue] = {"format": format}
    if source is not None:
        # Relative to where you are, not to the workspace.
        args["path"] = str(Path(source).expanduser().resolve())
    if curl is not None:
        args["curl"] = curl
    if into:
        args["into"] = into
    if name:
        args["name"] = name
    if env_files:
        args["environment_files"] = [str(Path(f).expanduser().resolve()) for f in env_files]
    report = ImportReport.model_validate(_call(ws, "api_import", args))
    if as_json:
        print_json(report)
        return
    count = len(report.requests)
    where = "a new collection" if report.new_collection else "the collection"
    echo(f"Imported {count} request{'' if count == 1 else 's'} into {where} {report.collection}.")
    for path in report.requests:
        echo(f"  {path}")
    if report.environments:
        echo(f"Environments: {', '.join(report.environments)}")
    if report.skipped:
        echo("Left out:")
        for item in report.skipped:
            echo(f"  {item.where}: {item.what}. {item.reason[:1].upper()}{item.reason[1:]}.")
    if report.credentials:
        echo("Credentials in the source were replaced by secret references. Store each value")
        echo("with `stelle secrets set <name>` and allow its hosts with `stelle api hosts set`:")
        for found in report.credentials:
            hosts = f" (sent to {', '.join(found.hosts)})" if found.hosts else ""
            echo(f"  secret:{found.name}{hosts}, from {'; '.join(found.where)}")


@app.command("export")
@handle_errors
def export_command(
    request: Annotated[str, typer.Argument(help="The request, as <collection>/<path>, or its id.")],
    as_format: Annotated[
        str,
        typer.Option("--as", help="curl, curl-ps, httpx, requests, fetch or go."),
    ] = "curl",
    env: Annotated[
        str | None, typer.Option("--env", "-e", help="The environment to fill variables from.")
    ] = None,
    workspace: WorkspaceOption = HERE,
    as_json: JsonOption = False,
) -> None:
    """Print a saved request as a curl command or as code. Secrets are never filled in."""
    ws = open_workspace(workspace)
    _require_extra()
    from stelle.api.transfer import ExportOut

    args: dict[str, JsonValue] = {"request": request, "format": as_format}
    if env:
        args["environment"] = env
    out = ExportOut.model_validate(_call(ws, "api_export_code", args))
    if as_json:
        print_json(out)
        return
    typer.echo(out.code, nl=False)
    for note in out.notes:
        echo(note, err=True)
