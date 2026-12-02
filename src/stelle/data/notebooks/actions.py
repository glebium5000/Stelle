"""The notebook actions MCP clients, the CLI and the web UI share.

Reading is free. Proposing a cell writes the notebook's file, so it's a
`write` action and its approval shows the diff. Anything that puts Python
into a notebook or runs it is `destructive`: Python cells run arbitrary code
as the user, so those always ask, whatever the session allows.

The web UI's own plumbing (the open copy, saving, creating and deleting
notebooks) lives in `server/notebook_routes.py` and isn't offered to MCP
clients.
"""

from stelle.core.actions import ActionContext, AuditResult, action
from stelle.core.errors import StelleError
from stelle.data.notebooks.models import (
    ListNotebooksIn,
    ListNotebooksOut,
    NotebookView,
    ProposeCellIn,
    ProposeCellOut,
    ProposePythonCellIn,
    ReadNotebookIn,
    RunCellIn,
    RunCellOut,
    RunPythonCellIn,
)
from stelle.data.notebooks.runtime import NotebookSession, Ticket, manager_for


def _mcp(ctx: ActionContext) -> bool:
    return ctx.actor.kind == "mcp"


@action(
    "data_list_notebooks",
    action_class="read",
    input=ListNotebooksIn,
    output=ListNotebooksOut,
    summary=lambda a: "List notebooks",
    audit=lambda a, out: AuditResult(summary={"notebooks": len(out.notebooks)}),
)
def data_list_notebooks(ctx: ActionContext, args: ListNotebooksIn) -> ListNotebooksOut:
    """List the notebooks in the workspace: Markdown files in notebooks/ that mix prose, SQL
    cells, Python cells and charts. Read-only. Returns each notebook's name, path, size, when it
    last changed, how many cells it has and whether the web UI holds unsaved edits to it.
    """
    return ListNotebooksOut(notebooks=manager_for(ctx).list())


@action(
    "data_read_notebook",
    action_class="read",
    input=ReadNotebookIn,
    output=NotebookView,
    summary=lambda a: f"Read notebook {a.notebook}",
    audit=lambda a, out: AuditResult(summary={"notebook": out.name, "cells": len(out.cells)}),
)
def data_read_notebook(ctx: ActionContext, args: ReadNotebookIn) -> NotebookView:
    """Read a notebook before you propose a change to it. Read-only, and it runs nothing. Returns
    its cells in order: prose, and each SQL, Python and chart cell with its id, source, state
    (fresh, stale, running or error), the cells it reads, and a summary of its cached output
    (row count, columns and the first rows, or printed text, or the error). A SQL cell with an
    id is also a view you can query with data_query as <sql_schema>.<id>.
    """
    return manager_for(ctx).session(args.notebook).view(mcp=_mcp(ctx))


def _propose_audit(args: object, out: ProposeCellOut) -> AuditResult:
    return AuditResult(
        summary={"notebook": out.notebook, "cell": out.cell, "change": out.change},
        hashes={out.path: out.sha256},
    )


def _propose_summary(notebook: str, cell: str | None, language: str) -> str:
    kind = {"sql": "SQL cell", "python": "Python cell", "vega-lite": "chart", "markdown": "text"}
    what = f"{kind[language]} {cell}" if cell else f"a {kind[language]}"
    if language == "markdown":
        what = "text"
    return f"Add or change {what} in notebook {notebook}"


@action(
    "data_propose_cell",
    action_class="write",
    input=ProposeCellIn,
    output=ProposeCellOut,
    summary=lambda a: _propose_summary(a.notebook, a.cell, a.language),
    audit=_propose_audit,
)
def data_propose_cell(ctx: ActionContext, args: ProposeCellIn) -> ProposeCellOut:
    """Add or change one SQL cell, chart or block of prose in a notebook's file. Needs the
    user's approval, and they see the change as a diff. Pass the cell's full new source; an id
    the notebook already has changes that cell, a new id adds one, and a notebook that doesn't
    exist is created. Returns the diff and the file's SHA-256. It doesn't run the cell: call
    data_run_notebook_cell afterwards. For Python cells use data_propose_python_cell.
    """
    return manager_for(ctx).propose(
        args.notebook,
        cell=args.cell,
        language=args.language,
        source=args.source,
        after=args.after,
        data=args.data,
    )


@action(
    "data_propose_python_cell",
    action_class="destructive",
    input=ProposePythonCellIn,
    output=ProposeCellOut,
    summary=lambda a: _propose_summary(a.notebook, a.cell, "python"),
    audit=_propose_audit,
)
def data_propose_python_cell(ctx: ActionContext, args: ProposePythonCellIn) -> ProposeCellOut:
    """Add or change one Python cell in a notebook's file. Always needs the user's approval,
    because the user may run it later and Python cells run arbitrary code; they see the change
    as a diff. In a cell, stelle.sql("...") runs a read-only query and stelle.cell("id") reads
    another cell's result, both as pandas DataFrames, and a DataFrame on the last line becomes
    the cell's table. Returns the diff and the file's SHA-256. It doesn't run the cell.
    """
    return manager_for(ctx).propose(
        args.notebook,
        cell=args.cell,
        language="python",
        source=args.source,
        after=args.after,
        data=None,
    )


def _wait(
    session: NotebookSession, ticket: Ticket, wait_seconds: float, *, mcp: bool
) -> RunCellOut:
    finished = ticket.done.wait(wait_seconds)
    out = RunCellOut(
        status="done" if finished else "running",
        notebook=session.name,
        run_id=ticket.id,
        ran=ticket.labels,
        cells=session.cell_views(ticket.plan, mcp=mcp),
    )
    if ticket.cancelled:
        out.status = "cancelled"
    elif not finished:
        out.note = (
            "The cells are still running. Call data_read_notebook to see each cell's state "
            "and output once they finish."
        )
    return out


def _run_audit(args: object, out: RunCellOut) -> AuditResult:
    failed = sum(1 for c in out.cells if c.state == "error")
    return AuditResult(
        summary={
            "notebook": out.notebook,
            "status": out.status,
            "cells": len(out.ran),
            "failed": failed,
        }
    )


@action(
    "data_run_notebook_cell",
    action_class="write",
    input=RunCellIn,
    output=RunCellOut,
    # The cell's kind isn't known until the action runs, so the summary doesn't claim one.
    summary=lambda a: (
        f"Run every cell of notebook {a.notebook}"
        if a.scope == "all"
        else f"Run cell {a.cell} in notebook {a.notebook}"
        + (" and the cells after it" if a.scope == "below" else ", and the SQL cells that read it")
    ),
    audit=_run_audit,
)
def data_run_notebook_cell(ctx: ActionContext, args: RunCellIn) -> RunCellOut:
    """Run one SQL cell of a notebook, by id, as it stands in the file. Needs the user's
    approval, because it remakes the cell's view and refreshes its cached output; the SQL itself
    is read-only. SQL cells that read from it run again after it, in order. Returns each of
    those cells with its state and an output summary, or status "running" if they're still
    going after wait_seconds. It refuses Python cells: use data_run_python_cell.
    """
    session = manager_for(ctx).session(args.notebook)
    ticket = session.run(args.cell, args.scope, mcp=_mcp(ctx))
    return _wait(session, ticket, args.wait_seconds, mcp=_mcp(ctx))


@action(
    "data_run_python_cell",
    action_class="destructive",
    input=RunPythonCellIn,
    output=RunCellOut,
    summary=lambda a: f"Run Python cell {a.cell} in notebook {a.notebook}",
    audit=_run_audit,
)
def data_run_python_cell(ctx: ActionContext, args: RunPythonCellIn) -> RunCellOut:
    """Run one Python cell of a notebook, by id, as it stands in the file when the user approves.
    Always needs the user's approval, even when they've allowed write actions, because Python
    cells run arbitrary code as the user. Returns the cell with its state, printed output and a
    summary of its table, or status "running" if it's still going after wait_seconds.
    """
    session = manager_for(ctx).session(args.notebook)
    graph = session.graph()
    node = session.find(graph, args.cell)
    if node.language != "python":
        raise StelleError(
            "cell_not_runnable",
            f"`{node.label}` isn't a Python cell. Use data_run_notebook_cell for SQL cells.",
        )
    ticket = session.run(args.cell, "cell", mcp=_mcp(ctx), python=True)
    return _wait(session, ticket, args.wait_seconds, mcp=_mcp(ctx))
