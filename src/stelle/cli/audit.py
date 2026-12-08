"""`stelle audit`: read and check the audit log. Works on the file directly."""

from datetime import datetime
from typing import Annotated

import typer

from stelle.cli.common import (
    HERE,
    JsonOption,
    WorkspaceOption,
    handle_errors,
    open_workspace,
    print_json,
)
from stelle.core.audit import AuditFilter, AuditLog

app = typer.Typer(help="Read the audit log and check it hasn't been changed.")

_DATES = ["%Y-%m-%d", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%d %H:%M:%S"]


@app.command("show")
@handle_errors
def show_command(
    workspace: WorkspaceOption = HERE,
    since: Annotated[
        datetime | None, typer.Option(help="Entries from this time, UTC.", formats=_DATES)
    ] = None,
    until: Annotated[
        datetime | None, typer.Option(help="Entries up to this time, UTC.", formats=_DATES)
    ] = None,
    tool: Annotated[str | None, typer.Option(help="Only this tool, like stelle_note.")] = None,
    actor: Annotated[
        str | None, typer.Option(help="Only this caller: ui, cli, mcp:<client>, or mcp for all.")
    ] = None,
    limit: Annotated[int | None, typer.Option(min=1, help="Only the last N entries.")] = None,
    as_json: JsonOption = False,
) -> None:
    """Show audit entries, oldest first."""
    log = AuditLog(open_workspace(workspace))
    entries = log.read(AuditFilter(since=since, until=until, tool=tool, actor=actor))
    if limit:
        entries = entries[-limit:]
    if as_json:
        print_json(entries)
        return
    if not entries:
        typer.echo("No audit entries match.")
        return
    for e in entries:
        if isinstance(e.approval, str):
            decision = e.approval
        else:
            # The id ties a change's pending line to the line where it was decided.
            approval_id = e.approval.get("id")
            decision = e.approval.get("decision")
            decision = f"{decision} {approval_id}" if approval_id else decision
        status = e.result.get("status", "")
        typer.echo(f"{e.ts}  {e.actor:<20}  {e.tool:<20}  {e.action_class or '-':<11}  "
                   f"approval: {decision}  result: {status}")  # fmt: skip


@app.command("verify")
@handle_errors
def verify_command(workspace: WorkspaceOption = HERE, as_json: JsonOption = False) -> None:
    """Check the hash chain. Exits 1 and names the first broken line if it's been changed."""
    result = AuditLog(open_workspace(workspace)).verify()
    if as_json:
        print_json(result)
    elif result.ok:
        typer.echo(f"The audit log is intact: {result.entries} entries.")
    else:
        typer.echo(f"The audit log is broken at line {result.line}: {result.reason}.")
    if not result.ok:
        raise typer.Exit(1)
