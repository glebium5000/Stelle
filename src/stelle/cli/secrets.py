"""`stelle secrets`: set, list and delete secrets in the workspace's secret store.

Values come from a hidden prompt or stdin, never from an argument: arguments
end up in shell history and process lists.
"""

import json
import sys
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
from stelle.core.secrets import SecretStore, check_name, open_store
from stelle.core.workspace import Workspace

app = typer.Typer(help="Set, list and delete secrets. Refer to them as secret:<name>.")

NameArgument = Annotated[str, typer.Argument(help="The secret's name, like db_pass.")]


def store_for(workspace: Workspace) -> SecretStore:
    """The workspace's secret store. Tests replace it."""
    settings = workspace.load_settings()
    return open_store(workspace, settings, passphrase=passphrase_for(settings))


@app.command("set")
@handle_errors
def set_command(name: NameArgument, workspace: WorkspaceOption = HERE) -> None:
    """Save a secret. Asks for the value, or reads it from stdin."""
    check_name(name)
    store = store_for(open_workspace(workspace))
    if stdin_is_tty():
        value: str = typer.prompt(
            f"Value for {name}", hide_input=True, confirmation_prompt=True, err=True
        )
    else:
        value = sys.stdin.read().removesuffix("\n").removesuffix("\r")
    if not value:
        fail("The value is empty. Nothing was saved.")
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
    store_for(open_workspace(workspace)).delete(name)
    typer.echo(f"Deleted {name}.")
