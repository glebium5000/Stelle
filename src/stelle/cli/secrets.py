"""`stelle secrets`: set, list and delete secrets in the workspace's secret store.

Values come from a hidden prompt or stdin, never from an argument: arguments
end up in shell history and process lists.
"""

import json
import sys
from contextlib import AbstractContextManager
from typing import Annotated

import typer

from stelle.cli.common import (
    HERE,
    JsonOption,
    WorkspaceOption,
    fail,
    handle_errors,
    open_workspace,
    passphrase_for,
    stdin_is_tty,
)
from stelle.core.audit import AuditLog, ChangeRecord, user_change
from stelle.core.redact import SECRET_REF_PREFIX, Redactor
from stelle.core.secrets import SecretStore, check_name, open_store
from stelle.core.workspace import Workspace

app = typer.Typer(help="Set, list and delete secrets. Refer to them as secret:<name>.")

NameArgument = Annotated[str, typer.Argument(help="The secret's name, like db_pass.")]


def store_for(workspace: Workspace) -> SecretStore:
    """The workspace's secret store. Tests replace it."""
    settings = workspace.load_settings()
    return open_store(workspace, settings, passphrase=passphrase_for(settings))


def _audited(
    workspace: Workspace, tool: str, name: str, value: str | None = None
) -> AbstractContextManager[ChangeRecord]:
    """Audit entry naming the secret, when `log_ui_and_cli` is on. The value is never in it,
    and the redactor knows it in case an error message carries it."""
    known = {value: f"{SECRET_REF_PREFIX}{name}"} if value else {}
    return user_change(
        AuditLog(workspace, Redactor(lambda: known)),
        enabled=workspace.load_settings().audit.log_ui_and_cli,
        actor="cli",
        tool=tool,
        args={"name": name},
        action_class="write" if tool == "secret_set" else "destructive",
    )


@app.command("set")
@handle_errors
def set_command(name: NameArgument, workspace: WorkspaceOption = HERE) -> None:
    """Save a secret. Asks for the value, or reads it from stdin."""
    check_name(name)
    ws = open_workspace(workspace)
    store = store_for(ws)
    if stdin_is_tty():
        value: str = typer.prompt(
            f"Value for {name}", hide_input=True, confirmation_prompt=True, err=True
        )
    else:
        value = sys.stdin.read().removesuffix("\n").removesuffix("\r")
    if not value:
        fail("The value is empty. Nothing was saved.")
    with _audited(ws, "secret_set", name, value):
        store.set(name, value)
    typer.echo(f"Saved {name}. Refer to it as secret:{name}.")


@app.command("list")
@handle_errors
def list_command(workspace: WorkspaceOption = HERE, as_json: JsonOption = False) -> None:
    """List secret names. Values are never shown."""
    names = store_for(open_workspace(workspace)).list()
    if as_json:
        typer.echo(json.dumps({"names": names}, indent=2))
    elif names:
        for name in names:
            typer.echo(name)
    else:
        typer.echo("No secrets yet. Add one with `stelle secrets set <name>`.")


@app.command("delete")
@handle_errors
def delete_command(name: NameArgument, workspace: WorkspaceOption = HERE) -> None:
    """Delete a secret."""
    ws = open_workspace(workspace)
    store = store_for(ws)
    with _audited(ws, "secret_delete", name):
        store.delete(name)
    typer.echo(f"Deleted {name}.")
