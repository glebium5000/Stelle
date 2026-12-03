"""Routes the web UI uses to work on an open notebook.

The open copy of a notebook, with its unsaved edits, is UI state like the
editor tabs. These routes take the UI and CLI tokens only and call the
notebook manager in `stelle.data.notebooks`. MCP clients get 403: they read
notebooks and propose cells through actions, where approvals apply.
"""

import hashlib
from collections.abc import Callable
from contextlib import AbstractContextManager
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel

from stelle.core.actions import ActionClass, ActionContext
from stelle.core.audit import ChangeRecord
from stelle.core.dispatcher import Dispatcher
from stelle.core.errors import StelleError
from stelle.data.notebooks.cache import valid_key
from stelle.data.notebooks.models import (
    CreateNotebookIn,
    EditNotebookIn,
    EditNotebookOut,
    NotebookInfo,
    NotebookView,
    ProposalDiff,
    RenameNotebookIn,
    ResolveConflictIn,
)
from stelle.data.notebooks.runtime import NotebookManager, manager_for
from stelle.data.results import result_not_found
from stelle.server.auth import Caller

ARROW_STREAM = "application/vnd.apache.arrow.stream"
TOTAL_ROWS_HEADER = "X-Stelle-Total-Rows"
MAX_PAGE_ROWS = 10_000


class Deleted(BaseModel):
    deleted: str


class Closed(BaseModel):
    closed: str


class DraftChoice(BaseModel):
    keep: Literal["restore", "discard"]


class ProposalIn(BaseModel):
    """The arguments of a pending `data_propose_cell` or `data_propose_python_cell`."""

    notebook: str
    cell: str | None = None
    language: Literal["sql", "python", "vega-lite", "markdown"] = "python"
    source: str
    after: str | None = None
    data: str | None = None


def notebook_router(dispatcher: Dispatcher, user: Callable[[Request], Caller]) -> APIRouter:
    """`user` is the dependency that lets the UI and the CLI in and refuses MCP clients."""
    router = APIRouter(prefix="/api/data/notebooks")
    as_user = Depends(user)

    def manager(caller: Caller) -> NotebookManager:
        return manager_for(
            ActionContext(
                workspace=dispatcher.workspace,
                settings=dispatcher.settings,
                secrets=dispatcher.secrets,
                actor=caller.actor,
                started_at=dispatcher.started_at,
            )
        )

    def scrubbed[M: BaseModel](model: M) -> M:
        """Through the redactor, like everything else that leaves the core."""
        return type(model).model_validate(dispatcher.redactor.redact(model.model_dump(mode="json")))

    def audited(
        caller: Caller, tool: str, args: dict[str, str], action_class: ActionClass
    ) -> AbstractContextManager[ChangeRecord]:
        """Audit entry for a change, when `log_ui_and_cli` is on. These aren't MCP tools."""
        return dispatcher.user_change(caller.actor, tool, args, action_class)

    @router.post("")
    def create(body: CreateNotebookIn, caller: Caller = as_user) -> NotebookInfo:  # pyright: ignore[reportUnusedFunction]
        with audited(caller, "notebook_create", {"notebook": body.name}, ActionClass.WRITE) as rec:
            info = manager(caller).create(body.name)
            rec.result["path"] = info.path
        return info

    @router.post("/proposal-diff")
    def proposal_diff(body: ProposalIn, caller: Caller = as_user) -> ProposalDiff:  # pyright: ignore[reportUnusedFunction]
        """What a pending cell proposal would change, for the approvals screen. Writes nothing."""
        diff = manager(caller).proposal_diff(
            body.notebook,
            cell=body.cell,
            language=body.language,
            source=body.source,
            after=body.after,
            data=body.data,
        )
        return scrubbed(diff)

    @router.post("/{name}/rename")
    def rename(name: str, body: RenameNotebookIn, caller: Caller = as_user) -> NotebookInfo:  # pyright: ignore[reportUnusedFunction]
        args = {"notebook": name, "new_name": body.new_name}
        with audited(caller, "notebook_rename", args, ActionClass.WRITE) as rec:
            info = manager(caller).rename(name, body.new_name)
            rec.result["path"] = info.path
        return info

    @router.delete("/{name}")
    def delete(name: str, caller: Caller = as_user) -> Deleted:  # pyright: ignore[reportUnusedFunction]
        with audited(caller, "notebook_delete", {"notebook": name}, ActionClass.DESTRUCTIVE):
            manager(caller).delete(name)
        return Deleted(deleted=name)

    @router.post("/{name}/edit")
    def edit(name: str, body: EditNotebookIn, caller: Caller = as_user) -> EditNotebookOut:  # pyright: ignore[reportUnusedFunction]
        return scrubbed(manager(caller).session(name).edit(body))

    @router.post("/{name}/save")
    def save(name: str, caller: Caller = as_user) -> NotebookView:  # pyright: ignore[reportUnusedFunction]
        with audited(caller, "notebook_save", {"notebook": name}, ActionClass.WRITE) as rec:
            session = manager(caller).session(name)
            view = session.save()
            written = session.saved or b""
            rec.result["bytes"] = len(written)
            rec.hashes[view.path] = hashlib.sha256(written).hexdigest()
        return scrubbed(view)

    @router.post("/{name}/resolve")
    def resolve(name: str, body: ResolveConflictIn, caller: Caller = as_user) -> NotebookView:  # pyright: ignore[reportUnusedFunction]
        return scrubbed(manager(caller).session(name).resolve(body.keep))

    @router.post("/{name}/discard")
    def discard(name: str, caller: Caller = as_user) -> NotebookView:  # pyright: ignore[reportUnusedFunction]
        """Throw away unsaved edits and the draft, and go back to the file."""
        return scrubbed(manager(caller).session(name).discard())

    @router.post("/{name}/draft")
    def draft(name: str, body: DraftChoice, caller: Caller = as_user) -> NotebookView:  # pyright: ignore[reportUnusedFunction]
        """Restore or discard the draft found when the notebook was opened."""
        session = manager(caller).session(name)
        view = session.restore_draft() if body.keep == "restore" else session.discard_draft()
        return scrubbed(view)

    @router.post("/{name}/cancel")
    def cancel(name: str, caller: Caller = as_user) -> NotebookView:  # pyright: ignore[reportUnusedFunction]
        session = manager(caller).session(name)
        session.cancel()
        return scrubbed(session.view())

    @router.post("/{name}/close")
    def close(name: str, caller: Caller = as_user) -> Closed:  # pyright: ignore[reportUnusedFunction]
        """The notebook left the screen: stop its Python kernel. Unsaved edits are kept."""
        manager(caller).close_notebook(name)
        return Closed(closed=name)

    @router.get(
        "/{name}/outputs/{key}/pages",
        response_class=Response,
        responses={200: {"content": {ARROW_STREAM: {}}}},
    )
    def output_page(  # pyright: ignore[reportUnusedFunction]
        name: str,
        key: str,
        offset: Annotated[int, Query(ge=0)] = 0,
        limit: Annotated[int, Query(ge=1, le=MAX_PAGE_ROWS)] = 1000,
        caller: Caller = as_user,
    ) -> Response:
        """A slice of a cell's cached table as Arrow IPC stream bytes."""
        cache = manager(caller).session(name).cache
        output = cache.get(key) if valid_key(key) else None
        body = cache.page_ipc(key, offset, limit) if output is not None else None
        if output is None or output.table is None or body is None:
            raise _output_gone(key)
        return Response(
            body,
            media_type=ARROW_STREAM,
            headers={
                TOTAL_ROWS_HEADER: str(output.table.total_rows),
                "Cache-Control": "no-store",
            },
        )

    return router


def _output_gone(key: str) -> StelleError:
    error = result_not_found(key)
    return StelleError(
        error.code, "This cell's output isn't cached any more. Run the cell again to see it."
    )
