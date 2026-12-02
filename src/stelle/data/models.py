"""Inputs and outputs of the data actions.

These models are the single definition the HTTP API, CLI output and MCP tool
schemas use, so field descriptions are written for whoever calls the action.
"""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from stelle.core.errors import ErrorInfo
from stelle.data.sources import DatabaseKind, FileKind, Mode

MCP_MAX_ROWS = 200
MCP_MAX_CHARS = 20_000
MAX_PAGE_ROWS = 10_000


class Column(BaseModel):
    name: str
    type: str


class Rows(BaseModel):
    """A slice of a result. `rows` holds one list per row, in `columns` order."""

    columns: list[Column]
    rows: list[list[Any]]
    offset: int = 0
    truncated: bool = False
    """True when fewer rows came back than asked for because of a size cap."""

    note: str | None = None


# Sources


class TableInfo(BaseModel):
    name: str
    """The name to use in SQL, qualified for attached databases (`crm.public.users`)."""

    type: Literal["table", "view"]
    row_count: int | None
    """Exact for workspace tables and linked files. Null when it isn't known without a scan."""


class SourceInfo(BaseModel):
    name: str
    kind: str
    mode: Mode | None = None
    path: str | None = None
    sheet: str | None = None
    read_only: bool | None = None
    status: Literal["ok", "unavailable"] = "ok"
    error: str | None = None
    skipped_rows: int | None = None
    tables: list[TableInfo] = []


class ListSourcesIn(BaseModel):
    pass


class ListSourcesOut(BaseModel):
    sources: list[SourceInfo]
    other_tables: list[TableInfo] = []
    """Tables in the workspace database that no source owns."""


class DescribeTableIn(BaseModel):
    table: str = Field(
        min_length=1,
        max_length=300,
        description="Table or view name, qualified for attached databases, e.g. crm.public.users.",
    )


class ColumnInfo(BaseModel):
    name: str
    type: str
    nullable: bool


class DescribeTableOut(BaseModel):
    table: str
    type: Literal["table", "view"]
    columns: list[ColumnInfo]
    row_count: int | None
    sample: Rows
    """Up to 10 rows."""


# Queries


class QueryIn(BaseModel):
    sql: str = Field(min_length=1, max_length=200_000, description="One read-only statement.")
    limit: int = Field(
        default=50, ge=0, le=MAX_PAGE_ROWS, description="Rows to return in the first page."
    )
    wait_seconds: float = Field(
        default=10,
        ge=0,
        le=60,
        description="How long to wait for the query before returning its job id instead.",
    )


class QueryOut(BaseModel):
    status: Literal["done", "running", "cancelled"]
    job_id: str
    result_id: str | None = None
    total_rows: int | None = None
    elapsed_seconds: float
    page: Rows | None = None
    note: str | None = None


class GetPageIn(BaseModel):
    result_id: str = Field(min_length=1, max_length=40)
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=100, ge=1, le=MAX_PAGE_ROWS)


class GetPageOut(BaseModel):
    result_id: str
    total_rows: int
    page: Rows


class JobIn(BaseModel):
    job_id: str = Field(min_length=1, max_length=40)


class JobOut(BaseModel):
    job_id: str
    kind: str
    status: Literal["queued", "running", "done", "failed", "cancelled"]
    elapsed_seconds: float
    result_id: str | None = None
    total_rows: int | None = None
    error: ErrorInfo | None = None


class HistoryIn(BaseModel):
    text: str | None = Field(default=None, max_length=1000, description="Text the SQL contains.")
    status: Literal["done", "failed", "cancelled", "refused"] | None = None
    since: datetime | None = None
    until: datetime | None = None
    limit: int = Field(default=50, ge=1, le=500)
    offset: int = Field(default=0, ge=0)


class HistoryItem(BaseModel):
    id: int
    kind: str
    sql: str
    actor: str
    started_at: datetime
    duration_ms: float
    row_count: int | None
    status: str
    error_code: str | None
    result_id: str | None


class HistoryOut(BaseModel):
    total: int
    entries: list[HistoryItem]


# Writes


class ImportFileIn(BaseModel):
    path: str = Field(
        min_length=1,
        max_length=4096,
        description="File path, relative to the workspace or inside an allowed folder.",
    )
    name: str | None = Field(
        default=None, description="Source name. Defaults to the file name (and sheet for Excel)."
    )
    mode: Mode | None = Field(
        default=None,
        description="link queries the file in place; import copies it into the workspace. "
        "Defaults to link for Parquet and CSV over 100 MB, import otherwise.",
    )
    kind: FileKind | None = Field(default=None, description="Defaults from the file extension.")
    sheet: str | None = Field(
        default=None, description="Excel only. Without it, every sheet becomes its own source."
    )
    header_row: int = Field(default=1, ge=1, description="Excel only. The row with column names.")
    header_rows: int = Field(
        default=1, ge=1, le=10, description="Excel only. Stacked header rows to join into names."
    )
    delimiter: str | None = Field(
        default=None, max_length=4, description="CSV only. Overrides detection."
    )
    header: bool | None = Field(default=None, description="CSV only. Overrides detection.")
    skip_bad_rows: bool = Field(
        default=False,
        description="CSV only. Load the file even if some rows can't be read; they're counted "
        "and reported instead of failing the import.",
    )


class BadRowOut(BaseModel):
    line: int
    reason: str
    column: str | None = None


class ImportedSource(BaseModel):
    name: str
    kind: FileKind
    mode: Mode
    sheet: str | None = None
    row_count: int
    columns: list[Column]
    skipped_rows: int = 0
    bad_rows: list[BadRowOut] = []


class ImportFileOut(BaseModel):
    sources: list[ImportedSource]


class CreateTableIn(BaseModel):
    name: str = Field(min_length=1, max_length=63)
    sql: str = Field(
        min_length=1, max_length=200_000, description="The query whose result to save."
    )


class CreateTableOut(BaseModel):
    name: str
    row_count: int
    columns: list[Column]


class ExportResultIn(BaseModel):
    result_id: str = Field(min_length=1, max_length=40)
    path: str = Field(
        min_length=1, max_length=4096, description="Where to write, inside the workspace."
    )
    format: Literal["csv", "parquet", "xlsx"] | None = Field(
        default=None, description="Defaults from the file extension."
    )


class ExportResultOut(BaseModel):
    path: str
    format: Literal["csv", "parquet", "xlsx"]
    rows: int
    bytes: int
    sha256: str


class AttachDatabaseIn(BaseModel):
    name: str = Field(min_length=1, max_length=63, description="Name to use in SQL.")
    kind: DatabaseKind
    path: str | None = Field(default=None, description="SQLite only. The database file.")
    host: str | None = None
    port: int | None = Field(default=None, ge=1, le=65535)
    database: str | None = None
    user: str | None = None
    password: str | None = Field(
        default=None, description="A secret:<name> reference. Plain passwords are refused."
    )
    read_only: bool = Field(
        default=True, description="Keep true. Only the UI or CLI can attach a database writable."
    )


class AttachDatabaseOut(BaseModel):
    name: str
    kind: DatabaseKind
    read_only: bool
    tables: list[TableInfo]


class RemoveSourceIn(BaseModel):
    name: str = Field(min_length=1, max_length=63)


class RemoveSourceOut(BaseModel):
    name: str
    removed: list[str]
    """What was dropped: the view or table, cached copies, the attachment."""
