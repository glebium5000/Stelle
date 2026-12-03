"""Inputs and outputs of the notebook actions and routes."""

from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field

from stelle.core.errors import ErrorInfo
from stelle.data.models import Column

CellKind = Literal["prose", "sql", "python", "vega-lite"]
CellState = Literal["fresh", "stale", "running", "error"]
NOTEBOOK_NAME = Field(
    min_length=1,
    max_length=80,
    description="The notebook's name: its file in notebooks/ without the .md.",
)


class NotebookInfo(BaseModel):
    name: str
    path: str
    """Relative to the workspace: `notebooks/demo.md`."""

    modified_at: datetime
    size_bytes: int
    cells: int
    """How many SQL, Python and chart cells it has."""

    unsaved: bool = False
    """True when the web UI holds edits that aren't in the file yet."""


class ListNotebooksIn(BaseModel):
    pass


class ListNotebooksOut(BaseModel):
    notebooks: list[NotebookInfo]


class CellRef(BaseModel):
    key: str
    label: str
    """The cell's id, or `cell 3` for one without."""


class CellOutput(BaseModel):
    """What a cell produced the last time it ran with its current source and inputs."""

    key: str
    """Pass it to the output pages route to read the rows."""

    status: Literal["ok", "error"]
    stale: bool
    """True when a cell this one reads has changed or run again since."""

    row_count: int | None = None
    columns: list[Column] | None = None
    text: str | None = None
    text_truncated: bool = False
    error: ErrorInfo | None = None
    elapsed_seconds: float
    finished_at: datetime
    preview: list[list[Any]] | None = None
    """The first rows, for MCP clients only."""


class CellView(BaseModel):
    key: str
    """Names the cell while the notebook is open. It isn't stored in the file."""

    kind: CellKind
    id: str | None = None
    data: str | None = None
    """For a chart: the id of the cell it draws."""

    source: str
    """The code, or the Markdown of a prose cell."""

    state: CellState | None = None
    """Null for prose."""

    queued: bool = False
    """Running, but waiting for a cell ahead of it."""

    error: ErrorInfo | None = None
    """Why the cell can't run, or why its last run failed."""

    note: str | None = None
    reads: list[CellRef] = []
    read_by: list[CellRef] = []
    output: CellOutput | None = None


class DraftInfo(BaseModel):
    """Unsaved edits kept from before the server restarted, not yet restored or discarded."""

    written_at: datetime
    file_changed: bool
    """The file changed after the draft was written, so restoring it overwrites that change."""


class NotebookView(BaseModel):
    name: str
    path: str
    version: int
    """Goes up with every change to the open copy."""

    unsaved: bool
    conflict: bool
    """The file changed on disk while there were unsaved edits. Nothing is lost until you pick."""

    sql_schema: str
    """The DuckDB schema holding this notebook's cells as views."""

    kernel: Literal["not_started", "idle", "busy"]
    running: bool
    cells: list[CellView]
    note: str | None = None
    draft: DraftInfo | None = None
    """Unsaved edits found on disk when the notebook was opened. Restore or discard them."""


class ReadNotebookIn(BaseModel):
    notebook: str = NOTEBOOK_NAME


class SetSource(BaseModel):
    op: Literal["set_source"]
    cell: str
    source: str = Field(max_length=1_000_000)


class SetId(BaseModel):
    op: Literal["set_id"]
    cell: str
    id: str | None = Field(default=None, max_length=63)


class SetData(BaseModel):
    op: Literal["set_data"]
    cell: str
    data: str | None = Field(default=None, max_length=63)


class InsertCell(BaseModel):
    op: Literal["insert"]
    after: str | None = None
    """Key of the cell to put it after. Null puts it first."""

    kind: CellKind
    source: str = Field(default="", max_length=1_000_000)
    id: str | None = Field(default=None, max_length=63)
    """Left out, a code cell gets the next free `cell_N`."""

    data: str | None = Field(default=None, max_length=63)


class DeleteCell(BaseModel):
    op: Literal["delete"]
    cell: str


EditOp = Annotated[SetSource | SetId | SetData | InsertCell | DeleteCell, Field(discriminator="op")]


class EditNotebookIn(BaseModel):
    version: int | None = None
    """The version the edits were made against. A mismatch is refused."""

    ops: list[EditOp] = Field(min_length=1, max_length=200)


class EditNotebookOut(BaseModel):
    notebook: NotebookView
    created: list[str] = []
    """Keys of the cells the edits added, in order. Text added next to prose joins that
    prose cell, and its key is the one listed."""


class CreateNotebookIn(BaseModel):
    name: str = NOTEBOOK_NAME


class RenameNotebookIn(BaseModel):
    new_name: str = NOTEBOOK_NAME


class ResolveConflictIn(BaseModel):
    keep: Literal["mine", "disk"]


class RunCellIn(BaseModel):
    notebook: str = NOTEBOOK_NAME
    cell: str | None = Field(
        default=None,
        max_length=80,
        description="The cell's id. The web UI may pass a cell key instead.",
    )
    scope: Literal["cell", "below", "all"] = Field(
        default="cell",
        description=(
            "cell runs this cell, below runs it and every cell after it, all runs the "
            "whole notebook. MCP clients can only use cell."
        ),
    )
    wait_seconds: float = Field(
        default=10,
        ge=0,
        le=60,
        description="How long to wait for the run before returning with status running.",
    )


class RunPythonCellIn(BaseModel):
    notebook: str = NOTEBOOK_NAME
    cell: str = Field(min_length=1, max_length=80, description="The Python cell's id.")
    wait_seconds: float = Field(default=10, ge=0, le=60)


class RunCellOut(BaseModel):
    status: Literal["done", "running", "cancelled"]
    notebook: str
    run_id: str
    ran: list[str]
    """Labels of the cells this run covers, in running order: the cell and its dependants."""

    cells: list[CellView] = []
    """Those cells as they stand now."""

    note: str | None = None


class ProposeCellIn(BaseModel):
    notebook: str = Field(
        min_length=1,
        max_length=80,
        description="The notebook's name. One that doesn't exist yet is created.",
    )
    cell: str | None = Field(
        default=None,
        max_length=63,
        description=(
            "The cell's id. An id the notebook has changes that cell. A new id adds a "
            "cell with it. Left out, a new cell gets the next free cell_N."
        ),
    )
    language: Literal["sql", "vega-lite", "markdown"] = Field(
        description="sql for a query, vega-lite for a chart spec, markdown for prose."
    )
    source: str = Field(max_length=200_000, description="The cell's full new contents.")
    after: str | None = Field(
        default=None,
        max_length=63,
        description="For a new cell: the id of the cell to put it after. Left out, it goes last.",
    )
    data: str | None = Field(
        default=None,
        max_length=63,
        description="For a chart: the id of the cell whose result it draws.",
    )


class ProposePythonCellIn(BaseModel):
    notebook: str = Field(min_length=1, max_length=80)
    cell: str | None = Field(
        default=None,
        max_length=63,
        description="The cell's id: an existing one to change it, a new one to add it.",
    )
    source: str = Field(max_length=200_000, description="The cell's full new Python code.")
    after: str | None = Field(default=None, max_length=63)


class ProposeCellOut(BaseModel):
    notebook: str
    path: str
    cell: str | None
    """The id of the cell that was added or changed. Null for prose."""

    change: Literal["added", "changed", "unchanged"]
    created_notebook: bool = False
    diff: str
    """The change to the file as a unified diff."""

    sha256: str
    """Of the file after the change."""

    note: str | None = None


class ProposalDiff(BaseModel):
    """What a proposed cell would do to the file, without doing it."""

    notebook: str
    path: str
    change: Literal["added", "changed", "unchanged"]
    creates_notebook: bool
    diff: str
    error: ErrorInfo | None = None
    """Set when the proposal can't be applied as things stand."""
