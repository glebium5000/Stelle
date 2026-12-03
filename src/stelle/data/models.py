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
    profile_job_id: str | None = None
    """The background job profiling the new source. Its failure doesn't affect the import."""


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


# Schema


class SchemaIn(BaseModel):
    pass


class SchemaTable(BaseModel):
    name: str
    """The name to use in SQL, qualified for attached databases (`crm.public.users`)."""

    type: Literal["table", "view"]
    row_count: int | None
    columns: list[Column] | None = None
    """Null when the size cap for MCP callers left them out; use data_describe_table."""


class SchemaSource(BaseModel):
    name: str
    kind: str
    mode: Mode | None = None
    """`link` or `import` for files. Null for attached databases."""

    status: Literal["ok", "unavailable"] = "ok"
    error: str | None = None
    tables: list[SchemaTable] = []


class SchemaOut(BaseModel):
    sources: list[SchemaSource]
    other_tables: list[SchemaTable] = []
    """Tables in the workspace database that no source owns."""

    truncated: bool = False
    note: str | None = None


# Formatting


class FormatSqlIn(BaseModel):
    sql: str = Field(min_length=1, max_length=200_000)


class FormatSqlOut(BaseModel):
    sql: str
    """The formatted SQL, or the original when it couldn't be formatted safely."""

    changed: bool
    note: str | None = None
    """Why the SQL is unchanged, when it is."""


# Explain


class ExplainIn(BaseModel):
    sql: str = Field(min_length=1, max_length=200_000, description="The SQL to explain.")


class ExplainItem(BaseModel):
    """One part of a statement. `sql[start:end]` of the original SQL is `text`."""

    start: int | None
    """Offset of the first character in the original SQL.

    Null only in a result capped for an MCP client, which leaves positions out.
    """

    end: int | None
    """Offset just past the last character, so `sql[start:end]` is the part. Null as `start`."""

    text: str
    """The part of the SQL this item covers."""

    sentence: str
    """What the part does, in plain English."""


class Span(BaseModel):
    start: int
    end: int


class TableRead(ExplainItem):
    name: str
    """The table as written in the SQL."""

    alias: str | None = None
    qualified: str | None = None
    """The catalog name it resolves to, such as `transactions` or `crm.public.users`."""

    source: str | None = None
    """The workspace source it comes from."""

    source_kind: str | None = None
    columns: list[str] = []
    """Columns the statement reads from it."""


class ColumnRead(ExplainItem):
    table: str
    """The table the column belongs to, as `qualified` in `tables`."""

    column: str
    references: list[Span]
    """Every place the column is mentioned. `start`, `end` and `text` are the first."""


class JoinKey(BaseModel):
    left: str
    right: str


class JoinItem(ExplainItem):
    join_type: str
    """inner, left, right, full, cross, semi, anti, asof, positional or natural."""

    left: list[str]
    """Tables joined before this one."""

    right: str
    """The table this join adds, by alias if it has one."""

    condition: str | None = None
    using: list[str] = []
    keys: list[JoinKey] = []
    """Pairs of columns compared with `=` in the condition."""


class FilterItem(ExplainItem):
    clause: Literal["where", "having", "qualify"]


class GroupItem(ExplainItem):
    columns: list[str] = []
    """For GROUP BY ALL, the expressions it groups by."""


class AggregateItem(ExplainItem):
    function: str
    distinct: bool = False
    arguments: list[str] = []


class WindowItem(ExplainItem):
    function: str
    partition_by: list[str] = []
    order_by: list[str] = []
    frame: str | None = None


class OrderItem(ExplainItem):
    expression: str
    descending: bool = False


class LimitItem(ExplainItem):
    value: str


class SetOperationItem(ExplainItem):
    operator: str
    """union, union all, intersect, except, and so on."""

    by_name: bool = False


class OutputItem(ExplainItem):
    name: str
    expression: str
    sources: list[str] = []
    """The input columns the output comes from, as table.column (sqlglot lineage)."""


class SubqueryItem(ExplainItem):
    location: str
    """Where it sits: select, from, join, where, having, qualify or another clause."""

    kind: Literal["scalar", "exists", "in", "table", "other"]
    correlated: bool = False
    """True when it refers to columns of the outer query, so it runs once per outer row."""

    query: "QueryExplain"


class CTEItem(ExplainItem):
    name: str
    recursive: bool = False
    query: "QueryExplain"


class QueryExplain(BaseModel):
    """The breakdown of one query: a SELECT, a set operation, or the body of a CTE."""

    kind: str
    """select, union, intersect, except or values."""

    start: int | None
    end: int | None
    """Null only in a result capped for an MCP client."""

    sentence: str
    distinct: bool = False
    ctes: list[CTEItem] = []
    tables: list[TableRead] = []
    columns: list[ColumnRead] = []
    joins: list[JoinItem] = []
    filters: list[FilterItem] = []
    group_by: list[GroupItem] = []
    aggregates: list[AggregateItem] = []
    windows: list[WindowItem] = []
    order_by: list[OrderItem] = []
    limit: LimitItem | None = None
    offset: LimitItem | None = None
    set_operations: list[SetOperationItem] = []
    branches: list["QueryExplain"] = []
    """The queries a set operation combines, in order."""

    subqueries: list[SubqueryItem] = []
    outputs: list[OutputItem] = []


class StatementExplain(BaseModel):
    type: str
    """select, insert, update, delete, create_table, create_view, drop, describe and so on."""

    start: int | None
    end: int | None
    """Null only in a result capped for an MCP client."""

    sentence: str
    target: str | None = None
    """The table or view the statement creates, changes or drops."""

    query: QueryExplain | None = None
    """The query inside the statement, if it has one."""


class ExplainProblem(BaseModel):
    message: str
    start: int | None = None
    end: int | None = None
    line: int | None = None
    column: int | None = None


class ExplainOut(BaseModel):
    ok: bool
    """False when the SQL doesn't parse; `error` says why."""

    statement: StatementExplain | None = None
    error: ExplainProblem | None = None
    warnings: list[ExplainProblem] = []
    """Unknown tables and columns, and anything else that kept a name from resolving."""

    note: str | None = None
    """What was left out to keep a result for an MCP client under the size cap."""


SubqueryItem.model_rebuild()
CTEItem.model_rebuild()


# Profiling

EXACT_DISTINCT_UP_TO = 1_000_000


class ProfileIn(BaseModel):
    table: str = Field(
        min_length=1,
        max_length=300,
        description="Table or view name, qualified for attached databases, e.g. crm.public.users.",
    )
    refresh: bool = Field(default=False, description="Profile again even if a cached one fits.")
    columns: list[str] | None = Field(
        default=None, max_length=1000, description="Only return these columns."
    )
    sample_above: int | None = Field(
        default=None,
        ge=1,
        description="Tables with more rows than this are profiled on a sample. Default: the "
        "[data] sample_above setting, 10,000,000 unless changed.",
    )
    sample_rows: int | None = Field(
        default=None,
        ge=1_000,
        le=50_000_000,
        description="Size of that sample. Default: the [data] sample_rows setting, "
        "1,000,000 unless changed.",
    )
    wait_seconds: float = Field(
        default=30,
        ge=0,
        le=60,
        description="How long to wait for the profile before returning its job id instead.",
    )


class ValueCount(BaseModel):
    value: Any
    count: int


class HistogramBin(BaseModel):
    start: Any
    """Lower edge: a number, or an ISO date or timestamp for date columns."""

    end: Any
    """Upper edge. Every bin but the last excludes it."""

    count: int


class ProfileFlag(BaseModel):
    code: Literal[
        "mostly_null",
        "single_value",
        "numbers_as_text",
        "dates_as_text",
        "outliers",
        "looks_like_id",
    ]
    reason: str


class ColumnProfile(BaseModel):
    name: str
    type: str
    category: Literal["number", "date", "text", "boolean", "other"]
    null_count: int
    null_rate: float
    """Between 0 and 1."""

    distinct_count: int | None
    distinct_approximate: bool = False
    """True above 1,000,000 profiled rows, where DuckDB's HyperLogLog estimate is used."""

    min: Any = None
    max: Any = None
    mean: float | None = None
    std: float | None = None
    quartiles: list[Any] | None = None
    """The 25th, 50th and 75th percentiles, approximate, from SUMMARIZE."""

    top_values: list[ValueCount] = []
    """Up to 10 most common non-null values, most common first."""

    histogram: list[HistogramBin] | None = None
    """20 equal-width bins, for number and date columns."""

    outliers: int | None = None
    """Values outside 1.5 times the interquartile range, for number columns."""

    flags: list[ProfileFlag] = []


class TableProfile(BaseModel):
    table: str
    row_count: int
    profiled_rows: int
    sampled: bool
    """True when the profile was computed on a random sample of `profiled_rows` rows."""

    fingerprint: str
    created_at: datetime
    elapsed_seconds: float
    columns: list[ColumnProfile]


class ProfileOut(BaseModel):
    status: Literal["done", "running", "cancelled"]
    job_id: str | None = None
    """The profile's job. Null when the profile came from the cache."""

    from_cache: bool = False
    profile: TableProfile | None = None
    note: str | None = None
