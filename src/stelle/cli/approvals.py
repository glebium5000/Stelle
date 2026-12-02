"""`stelle approvals`: list, show, approve and reject pending changes.

When a server is running for the workspace, these go through it, so arguments
it holds in memory and its session allowances apply. Otherwise they work on
the files in `.stelle/approvals` directly.
"""

import json
from typing import Annotated, Literal, Protocol

import typer
from pydantic import TypeAdapter

from stelle.cli.common import (
    HERE,
    JsonOption,
    ServerClient,
    WorkspaceOption,
    fail,
    handle_errors,
    open_workspace,
    passphrase_for,
    print_json,
    stdin_is_tty,
)
from stelle.core.approvals import Approval, ApprovalStatus, list_approvals, read_approval
from stelle.core.dispatcher import Dispatcher
from stelle.core.workspace import Workspace
from stelle.server.runtime import open_dispatcher, running_cli

app = typer.Typer(help="List, approve and reject changes that wait for your approval.")

StatusFilter = Literal["pending", "approved", "rejected", "all"]
_APPROVALS = TypeAdapter(list[Approval])


class Approvals(Protocol):
    def list(self, status: ApprovalStatus | None) -> list[Approval]: ...
    def get(self, approval_id: str) -> Approval: ...
    def approve(self, approval_id: str) -> Approval: ...
    def reject(self, approval_id: str) -> Approval: ...


class RemoteApprovals:
    """Through the running server."""

    def __init__(self, client: ServerClient) -> None:
        self._client = client

    def list(self, status: ApprovalStatus | None) -> list[Approval]:
        params = {"status": status.value} if status else {}
        return _APPROVALS.validate_python(
            self._client.request("GET", "/api/approvals", params=params)
        )

    def get(self, approval_id: str) -> Approval:
        return Approval.model_validate(self._client.request("GET", f"/api/approvals/{approval_id}"))

    def approve(self, approval_id: str) -> Approval:
        return Approval.model_validate(
            self._client.request("POST", f"/api/approvals/{approval_id}/approve")
        )

    def reject(self, approval_id: str) -> Approval:
        return Approval.model_validate(
            self._client.request("POST", f"/api/approvals/{approval_id}/reject")
        )


class LocalApprovals:
    """On the files, when no server is running. Opens the secret store only to decide."""

    def __init__(self, workspace: Workspace) -> None:
        self._workspace = workspace
        self._dispatcher: Dispatcher | None = None

    def list(self, status: ApprovalStatus | None) -> list[Approval]:
        return list_approvals(self._workspace.approvals_dir, status)

    def get(self, approval_id: str) -> Approval:
        return read_approval(self._workspace.approvals_dir, approval_id)

    def approve(self, approval_id: str) -> Approval:
        return self._decider().approve(approval_id, "cli")

    def reject(self, approval_id: str) -> Approval:
        return self._decider().reject(approval_id, "cli")

    def _decider(self) -> Dispatcher:
        if self._dispatcher is None:
            settings = self._workspace.load_settings()
            self._dispatcher = make_dispatcher(self._workspace, passphrase_for(settings))
        return self._dispatcher


def make_dispatcher(workspace: Workspace, passphrase: str | None) -> Dispatcher:
    """The dispatcher used when no server is running. Tests replace it."""
    return open_dispatcher(workspace, passphrase)


def approvals_for(workspace: Workspace) -> Approvals:
    info = running_cli(workspace)
    if info is not None:
        return RemoteApprovals(ServerClient(info))
    return LocalApprovals(workspace)


@app.command("list")
@handle_errors
def list_command(
    workspace: WorkspaceOption = HERE,
    status: Annotated[StatusFilter, typer.Option(help="Which approvals to list.")] = "pending",
    as_json: JsonOption = False,
) -> None:
    """List approvals, pending ones by default."""
    ws = open_workspace(workspace)
    wanted = None if status == "all" else ApprovalStatus(status)
    approvals = approvals_for(ws).list(wanted)
    if as_json:
        print_json(approvals)
        return
    if not approvals:
        typer.echo("No pending approvals." if status == "pending" else "No approvals.")
        return
    for a in approvals:
        when = a.created_at.strftime("%Y-%m-%d %H:%M")
        typer.echo(f"{a.id}  {a.status.value:<8}  {when}  {a.actor:<20}  {a.action}: {a.summary}")


@app.command("show")
@handle_errors
def show_command(
    approval_id: Annotated[str, typer.Argument(help="The approval id, like ap_3f9c0a12be47.")],
    workspace: WorkspaceOption = HERE,
    as_json: JsonOption = False,
) -> None:
    """Show one approval: what it runs, with which arguments, and what came of it."""
    approval = approvals_for(open_workspace(workspace)).get(approval_id)
    if as_json:
        print_json(approval)
    else:
        _describe(approval, err=False)


@app.command("approve")
@handle_errors
def approve_command(
    approval_id: Annotated[str, typer.Argument(help="The approval id, like ap_3f9c0a12be47.")],
    workspace: WorkspaceOption = HERE,
    as_json: JsonOption = False,
) -> None:
    """Run a pending change after you confirm it. Needs a terminal: there's no --yes."""
    if not stdin_is_tty():
        fail(
            "Approving needs you at a terminal to confirm. Run `stelle approvals approve` "
            "yourself, or approve in the Stelle UI."
        )
    approvals = approvals_for(open_workspace(workspace))
    approval = approvals.get(approval_id)
    if approval.status != ApprovalStatus.PENDING:
        fail(f"Approval {approval.id} was already {approval.status.value}. Nothing was changed.")
    # With --json, stdout carries only the result.
    _describe(approval, err=as_json)
    if not typer.confirm("Approve and run it?", default=False, err=as_json):
        typer.echo("Nothing was changed.", err=as_json)
        raise typer.Exit(1)
    decided = approvals.approve(approval_id)
    if as_json:
        print_json(decided)
    elif decided.error is not None:
        typer.echo(f"Approved {decided.id}, but it failed: {decided.error.message}")
    else:
        typer.echo(f"Approved {decided.id}. It ran.")
        if decided.result:
            typer.echo(json.dumps(decided.result, indent=2, ensure_ascii=False))
    if decided.error is not None:
        raise typer.Exit(1)


@app.command("reject")
@handle_errors
def reject_command(
    approval_id: Annotated[str, typer.Argument(help="The approval id, like ap_3f9c0a12be47.")],
    workspace: WorkspaceOption = HERE,
    as_json: JsonOption = False,
) -> None:
    """Reject a pending change. It won't run."""
    decided = approvals_for(open_workspace(workspace)).reject(approval_id)
    if as_json:
        print_json(decided)
    else:
        typer.echo(f"Rejected {decided.id}. It won't run.")


def _describe(a: Approval, *, err: bool) -> None:
    def line(text: str = "") -> None:
        typer.echo(text, err=err)

    line(f"{a.id}: {a.summary}")
    line(f"  Action:       {a.action} ({a.action_class.value})")
    line(f"  Asked by:     {a.actor} at {a.created_at:%Y-%m-%d %H:%M:%S} UTC")
    line(f"  Status:       {a.status.value}")
    if a.decided_by:
        line(f"  Decided by:   {a.decided_by} at {a.decided_at:%Y-%m-%d %H:%M:%S} UTC")
    line("  Arguments:")
    for text in json.dumps(a.args, indent=2, ensure_ascii=False).splitlines():
        line(f"    {text}")
    if a.args_held_in_memory:
        line("  Some values are hidden here and held only by the server that took the call.")
    if a.result is not None:
        line("  Result:")
        for text in json.dumps(a.result, indent=2, ensure_ascii=False).splitlines():
            line(f"    {text}")
    if a.error is not None:
        line(f"  Error:        {a.error.code}: {a.error.message}")
