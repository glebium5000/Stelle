"""Actions every Stelle install has: `stelle_ping`, `approval_status` and `stelle_note`.

Importing this module registers them on the default registry.
"""

from datetime import UTC, datetime

from pydantic import BaseModel, Field, JsonValue

from stelle import __version__
from stelle.core.actions import ActionContext, ActionRegistry, AuditResult
from stelle.core.actions import registry as default_registry
from stelle.core.approvals import ApprovalStatus, read_approval
from stelle.core.errors import ErrorInfo


class PingIn(BaseModel):
    pass


class PingOut(BaseModel):
    workspace: str
    """The workspace folder's name."""
    version: str
    uptime_seconds: int
    """How long the server has been running."""


def stelle_ping(ctx: ActionContext, args: PingIn) -> PingOut:
    """Check that Stelle is running. Returns the workspace name, the Stelle
    version and how many seconds the server has been up."""
    uptime = datetime.now(UTC) - ctx.started_at
    return PingOut(
        workspace=ctx.workspace.root.name,
        version=__version__,
        uptime_seconds=int(uptime.total_seconds()),
    )


class ApprovalStatusIn(BaseModel):
    approval_id: str = Field(
        description="The approval_id a pending call returned, like ap_3f9c0a12be47."
    )


class ApprovalStatusOut(BaseModel):
    approval_id: str
    action: str
    summary: str
    status: ApprovalStatus
    decided_by: str | None = None
    decided_at: datetime | None = None
    result: dict[str, JsonValue] | None = None
    """The action's output, once approved and run."""
    error: ErrorInfo | None = None
    """What went wrong, if the approved action failed."""


def approval_status(ctx: ActionContext, args: ApprovalStatusIn) -> ApprovalStatusOut:
    """Check on a call that waited for the user's approval. Returns its status
    (pending, approved or rejected) and, once it has run, the action's result or error."""
    approval = read_approval(ctx.workspace.approvals_dir, args.approval_id)
    return ApprovalStatusOut(
        approval_id=approval.id,
        action=approval.action,
        summary=approval.summary,
        status=approval.status,
        decided_by=approval.decided_by,
        decided_at=approval.decided_at,
        result=approval.result,
        error=approval.error,
    )


class NoteIn(BaseModel):
    text: str = Field(
        min_length=1,
        max_length=1000,
        pattern=r"^[^\r\n]*$",
        description="One line of text to add.",
    )


class NoteOut(BaseModel):
    file: str
    """The notes file, relative to the workspace."""
    lines: int
    """How many lines the file has now."""


def stelle_note(ctx: ActionContext, args: NoteIn) -> NoteOut:
    """Add one line of text to .stelle/notes.txt in the workspace. A demo of the
    approval flow: it writes a file, so it waits for the user's approval."""
    path = ctx.workspace.notes_file
    with path.open("a", encoding="utf-8") as fh:
        fh.write(args.text + "\n")
    with path.open(encoding="utf-8") as fh:
        lines = sum(1 for _ in fh)
    return NoteOut(file=path.relative_to(ctx.workspace.root).as_posix(), lines=lines)


def register(registry: ActionRegistry) -> None:
    """Add the built-in actions to a registry."""
    registry.action(
        "stelle_ping",
        action_class="read",
        input=PingIn,
        output=PingOut,
        summary=lambda _: "Check that Stelle is running",
    )(stelle_ping)
    registry.action(
        "approval_status",
        action_class="read",
        input=ApprovalStatusIn,
        output=ApprovalStatusOut,
        summary=lambda a: f"Check approval {a.approval_id}",
    )(approval_status)
    registry.action(
        "stelle_note",
        action_class="write",
        input=NoteIn,
        output=NoteOut,
        summary=lambda a: f"Add a line to .stelle/notes.txt: {a.text[:80]}",
        audit=lambda a, out: AuditResult(summary={"chars": len(a.text), "lines": out.lines}),
    )(stelle_note)


register(default_registry)
