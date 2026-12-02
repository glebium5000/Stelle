"""The data actions, registered with the core action registry.

Each function's docstring says when to use the action and what it returns;
the MCP layer shows it to the model as the tool description.
"""

from typing import cast

from stelle.core.actions import ActionContext, AuditResult, action
from stelle.core.jobs import JobStatus
from stelle.data.engine import ProfileResult, engine_for, job_error
from stelle.data.explain import explain_sql
from stelle.data.formatting import format_sql
from stelle.data.models import (
    MCP_MAX_CHARS,
    MCP_MAX_ROWS,
    AttachDatabaseIn,
    AttachDatabaseOut,
    CreateTableIn,
    CreateTableOut,
    DescribeTableIn,
    DescribeTableOut,
    ExplainIn,
    ExplainOut,
    ExportResultIn,
    ExportResultOut,
    FormatSqlIn,
    FormatSqlOut,
    GetPageIn,
    GetPageOut,
    HistoryIn,
    HistoryItem,
    HistoryOut,
    ImportFileIn,
    ImportFileOut,
    JobIn,
    JobOut,
    ListSourcesIn,
    ListSourcesOut,
    ProfileIn,
    ProfileOut,
    QueryIn,
    QueryOut,
    RemoveSourceIn,
    RemoveSourceOut,
    SchemaIn,
    SchemaOut,
    TableProfile,
)
from stelle.data.results import ResultInfo


def _mcp(ctx: ActionContext) -> bool:
    return ctx.actor.kind == "mcp"


@action(
    "data_list_sources",
    action_class="read",
    input=ListSourcesIn,
    output=ListSourcesOut,
    summary=lambda a: "List data sources",
    audit=lambda a, out: AuditResult(summary={"sources": len(out.sources)}),
)
def data_list_sources(ctx: ActionContext, args: ListSourcesIn) -> ListSourcesOut:
    """List the workspace's data sources and their tables, with row counts. Read-only.

    Use it first, to see which tables you can query. Returns each source's name,
    kind (csv, parquet, postgres and so on), whether it's linked or imported, its
    tables and any error that makes it unavailable. Tables in attached databases
    are qualified as database.schema.table.
    """
    return engine_for(ctx).list_sources()


@action(
    "data_describe_table",
    action_class="read",
    input=DescribeTableIn,
    output=DescribeTableOut,
    summary=lambda a: f"Describe {a.table}",
    audit=lambda a, out: AuditResult(summary={"columns": len(out.columns), "rows": out.row_count}),
)
def data_describe_table(ctx: ActionContext, args: DescribeTableIn) -> DescribeTableOut:
    """Describe one table or view: columns, types, nullability, row count and 10 sample rows.

    Read-only. Use it before writing a query against a table you haven't seen.
    """
    return engine_for(ctx).describe_table(args.table, mcp=_mcp(ctx))


@action(
    "data_query",
    action_class="read",
    input=QueryIn,
    output=QueryOut,
    summary=lambda a: f"Run: {a.sql[:80]}",
    audit=lambda a, out: AuditResult(
        summary={"status": out.status, "rows": out.total_rows, "result_id": out.result_id}
    ),
)
def data_query(ctx: ActionContext, args: QueryIn) -> QueryOut:
    """Run one read-only SQL statement in DuckDB's dialect and return the first page of rows.

    Allowed: SELECT, WITH ... SELECT, DESCRIBE, SUMMARIZE, EXPLAIN and SHOW. Anything
    that writes is refused with query_not_read_only; use data_create_table to save a
    result. Returns the total row count, a result_id for data_get_page and
    data_export_result, and up to 200 rows (20,000 characters) per call. If the
    query takes longer than wait_seconds it keeps running and you get status
    "running" with a job_id for data_job_status and data_cancel_job.
    """
    engine = engine_for(ctx)
    job = engine.start_query(args.sql, ctx.actor)
    job = engine.jobs.wait(job.id, args.wait_seconds)
    if job.status == JobStatus.FAILED:
        raise job_error(job)
    if job.status == JobStatus.CANCELLED:
        return QueryOut(status="cancelled", job_id=job.id, elapsed_seconds=job.elapsed)
    if job.status != JobStatus.DONE:
        return QueryOut(
            status="running",
            job_id=job.id,
            elapsed_seconds=job.elapsed,
            note=f"The query is still running. Call data_job_status with job_id {job.id} "
            "to check on it, or data_cancel_job to stop it.",
        )
    info = cast(ResultInfo, job.result)
    _, rows = engine.page(info.id, 0, args.limit, mcp=_mcp(ctx))
    return QueryOut(
        status="done",
        job_id=job.id,
        result_id=info.id,
        total_rows=info.total_rows,
        elapsed_seconds=job.elapsed,
        page=rows,
        note=rows.note,
    )


@action(
    "data_get_page",
    action_class="read",
    input=GetPageIn,
    output=GetPageOut,
    summary=lambda a: f"Read rows {a.offset}+ of {a.result_id}",
    audit=lambda a, out: AuditResult(summary={"rows": len(out.page.rows), "offset": a.offset}),
)
def data_get_page(ctx: ActionContext, args: GetPageIn) -> GetPageOut:
    """Read more rows of a finished query result, starting at offset. Read-only.

    Use the result_id from data_query or data_job_status. Returns up to 200 rows
    (20,000 characters) per call, with a note giving the next offset.
    """
    info, rows = engine_for(ctx).page(args.result_id, args.offset, args.limit, mcp=_mcp(ctx))
    return GetPageOut(result_id=info.id, total_rows=info.total_rows, page=rows)


def _job_out(ctx: ActionContext, job_id: str, *, cancel: bool) -> JobOut:
    engine = engine_for(ctx)
    if cancel:
        engine.jobs.cancel(job_id)
        job = engine.jobs.wait(job_id, 2.0)
    else:
        job = engine.jobs.get(job_id)
    out = JobOut(
        job_id=job.id,
        kind=job.kind,
        status=job.status.value,
        elapsed_seconds=job.elapsed,
        error=job.error,
    )
    if job.status == JobStatus.DONE and isinstance(job.result, ResultInfo):
        out.result_id = job.result.id
        out.total_rows = job.result.total_rows
    return out


@action(
    "data_job_status",
    action_class="read",
    input=JobIn,
    output=JobOut,
    summary=lambda a: f"Check job {a.job_id}",
    audit=lambda a, out: AuditResult(summary={"status": out.status}),
)
def data_job_status(ctx: ActionContext, args: JobIn) -> JobOut:
    """Check a running query: its status, elapsed time, and when done its result_id.

    Read-only. Use it after data_query returned status "running".
    """
    return _job_out(ctx, args.job_id, cancel=False)


@action(
    "data_cancel_job",
    action_class="read",
    input=JobIn,
    output=JobOut,
    summary=lambda a: f"Cancel job {a.job_id}",
    audit=lambda a, out: AuditResult(summary={"status": out.status}),
)
def data_cancel_job(ctx: ActionContext, args: JobIn) -> JobOut:
    """Stop a running query. Returns the job's status, normally "cancelled".

    Changes no data, so it needs no approval.
    """
    return _job_out(ctx, args.job_id, cancel=True)


@action(
    "data_history",
    action_class="read",
    input=HistoryIn,
    output=HistoryOut,
    summary=lambda a: "Search query history",
    audit=lambda a, out: AuditResult(summary={"entries": len(out.entries)}),
)
def data_history(ctx: ActionContext, args: HistoryIn) -> HistoryOut:
    """Search past queries by text, status and date, newest first. Read-only.

    Returns each query's SQL, who ran it, when, how long it took, its row count,
    status and error code.
    """
    limit = min(args.limit, MCP_MAX_ROWS) if _mcp(ctx) else args.limit
    total, entries = engine_for(ctx).history.search(
        text=args.text,
        status=args.status,
        since=args.since,
        until=args.until,
        limit=limit,
        offset=args.offset,
    )
    items = [HistoryItem.model_validate(e.model_dump()) for e in entries]
    if _mcp(ctx):
        size = 0
        kept: list[HistoryItem] = []
        for item in items:
            size += len(item.model_dump_json())
            if size > MCP_MAX_CHARS:
                break
            kept.append(item)
        items = kept
    return HistoryOut(total=total, entries=items)


@action(
    "data_import_file",
    action_class="write",
    input=ImportFileIn,
    output=ImportFileOut,
    summary=lambda a: (
        f"{(a.mode or 'load').capitalize()} {a.path}" + (f" as {a.name}" if a.name else "")
    ),
    audit=lambda a, out: AuditResult(
        summary={
            "sources": ",".join(s.name for s in out.sources),
            "rows": sum(s.row_count for s in out.sources),
            "skipped_rows": sum(s.skipped_rows for s in out.sources),
        }
    ),
)
def data_import_file(ctx: ActionContext, args: ImportFileIn) -> ImportFileOut:
    """Add a CSV, TSV, Excel, Parquet, JSON or NDJSON file as a source. Needs approval.

    link queries the file where it is; import copies it into the workspace
    database. Each Excel sheet becomes its own source unless you pick one. Rows
    that can't be read fail the import with their line numbers, unless
    skip_bad_rows is set. Returns each new source with its row count and columns.
    """
    return engine_for(ctx).import_file(args, ctx.actor)


@action(
    "data_create_table",
    action_class="write",
    input=CreateTableIn,
    output=CreateTableOut,
    summary=lambda a: f"Create table {a.name} from: {a.sql[:80]}",
    audit=lambda a, out: AuditResult(summary={"table": out.name, "rows": out.row_count}),
)
def data_create_table(ctx: ActionContext, args: CreateTableIn) -> CreateTableOut:
    """Save the result of a query as a new table in the workspace. Needs approval.

    The SQL isn't limited to reads, since the user approves it. The table is
    recorded in sources.yaml with its query. Returns the table's row count and columns.
    """
    return engine_for(ctx).create_table(args.name, args.sql, ctx.actor)


@action(
    "data_export_result",
    action_class="write",
    input=ExportResultIn,
    output=ExportResultOut,
    summary=lambda a: f"Export {a.result_id} to {a.path}",
    audit=lambda a, out: AuditResult(
        summary={"path": out.path, "format": out.format, "rows": out.rows},
        hashes={out.path: out.sha256},
    ),
)
def data_export_result(ctx: ActionContext, args: ExportResultIn) -> ExportResultOut:
    """Write a whole query result to a CSV, Parquet or Excel file in the workspace. Needs approval.

    Never overwrites an existing file. Returns the path, row count, size and SHA-256.
    """
    return engine_for(ctx).export_result(args)


@action(
    "data_attach_database",
    action_class="network",
    input=AttachDatabaseIn,
    output=AttachDatabaseOut,
    summary=lambda a: (
        f"Attach {a.kind} database {a.name}"
        + (f" at {a.host}" if a.host else f" from {a.path}" if a.path else "")
    ),
    audit=lambda a, out: AuditResult(summary={"name": out.name, "tables": len(out.tables)}),
)
def data_attach_database(ctx: ActionContext, args: AttachDatabaseIn) -> AttachDatabaseOut:
    """Attach a Postgres, MySQL or SQLite database as a read-only source. Needs approval.

    The password must be a secret:<name> reference. Returns the attached tables,
    which you then query as name.schema.table.
    """
    return engine_for(ctx).attach_database(args, ctx.actor)


@action(
    "data_remove_source",
    action_class="destructive",
    input=RemoveSourceIn,
    output=RemoveSourceOut,
    summary=lambda a: f"Remove source {a.name} and drop its table",
    audit=lambda a, out: AuditResult(summary={"name": out.name, "removed": len(out.removed)}),
)
def data_remove_source(ctx: ActionContext, args: RemoveSourceIn) -> RemoveSourceOut:
    """Remove a source: drop its view or table, detach it, delete cached copies.

    Always needs approval.

    Linked and imported files on disk are never deleted. Returns what was removed.
    """
    return engine_for(ctx).remove_source(args.name)


@action(
    "data_schema",
    action_class="read",
    input=SchemaIn,
    output=SchemaOut,
    summary=lambda a: "Read the workspace schema",
    audit=lambda a, out: AuditResult(
        summary={"sources": len(out.sources), "truncated": out.truncated}
    ),
)
def data_schema(ctx: ActionContext, args: SchemaIn) -> SchemaOut:
    """Every source, table and column in the workspace, with types and row counts. Read-only.

    One call gives the whole schema, so use it before writing SQL across several
    tables. For MCP clients the result stays under 20,000 characters: if it would
    be bigger, columns are left out for some tables and the note says which call
    gets them.
    """
    return engine_for(ctx).schema(mcp=_mcp(ctx))


@action(
    "data_format_sql",
    action_class="read",
    input=FormatSqlIn,
    output=FormatSqlOut,
    summary=lambda a: "Format SQL",
    audit=lambda a, out: AuditResult(summary={"changed": out.changed}),
)
def data_format_sql(ctx: ActionContext, args: FormatSqlIn) -> FormatSqlOut:
    """Pretty-print SQL in DuckDB's dialect. Read-only; runs nothing.

    Returns the formatted SQL. If formatting would drop a comment or change the
    statement, or the SQL doesn't parse, the SQL comes back unchanged with a note
    saying why.
    """
    return format_sql(args.sql)


@action(
    "data_explain_sql",
    action_class="read",
    input=ExplainIn,
    output=ExplainOut,
    summary=lambda a: f"Explain: {a.sql[:80]}",
    audit=lambda a, out: AuditResult(
        summary={
            "ok": out.ok,
            "type": out.statement.type if out.statement else None,
            "warnings": len(out.warnings),
        }
    ),
)
def data_explain_sql(ctx: ActionContext, args: ExplainIn) -> ExplainOut:
    """Break a SQL statement into its parts without running it. Read-only, for any statement.

    Returns the statement type and, for queries, the CTEs, tables read (with the
    source each comes from), columns read per table, joins with their keys,
    filters, grouping, aggregates, window functions, ordering, limits, set
    operations, subqueries and output columns with the input columns they come
    from. Each part has its start and end offset in the SQL and a plain-English
    sentence. Unknown tables or columns come back as warnings; SQL that doesn't
    parse comes back with ok false and the parser's message and position.
    """
    return explain_sql(args.sql, engine_for(ctx).catalog())


@action(
    "data_profile_table",
    action_class="read",
    input=ProfileIn,
    output=ProfileOut,
    summary=lambda a: f"Profile {a.table}",
    audit=lambda a, out: AuditResult(
        summary={
            "status": out.status,
            "from_cache": out.from_cache,
            "columns": len(out.profile.columns) if out.profile else None,
        }
    ),
)
def data_profile_table(ctx: ActionContext, args: ProfileIn) -> ProfileOut:
    """Profile a table: what's in each column before you query it. Read-only.

    For every column: type, null count and rate, distinct count, min, max, mean,
    standard deviation, quartiles, the 10 most common values, a 20-bin histogram
    for number and date columns, and flags for likely problems (mostly null, a
    single value, numbers or dates stored as text, outliers, id-like text), each
    with a reason. Profiles are cached until the table or file changes; pass
    refresh to profile again. Tables over 10 million rows are profiled on a
    sample, and the result says so. If it takes longer than wait_seconds you get
    status "running" and a job_id: call data_profile_table again later, or stop it
    with data_cancel_job.
    """
    engine = engine_for(ctx)
    job = engine.start_profile(
        args.table,
        refresh=args.refresh,
        sample_above=args.sample_above,
        sample_rows=args.sample_rows,
    )
    job = engine.jobs.wait(job.id, args.wait_seconds)
    if job.status == JobStatus.FAILED:
        raise job_error(job)
    if job.status == JobStatus.CANCELLED:
        return ProfileOut(status="cancelled", job_id=job.id)
    if job.status != JobStatus.DONE:
        return ProfileOut(
            status="running",
            job_id=job.id,
            note=f"The profile is still running. Call data_profile_table again in a while "
            f"to get it, or data_cancel_job with job_id {job.id} to stop it.",
        )
    result = cast(ProfileResult, job.result)
    profile, notes = _shape_profile(result.profile, args.columns, mcp=_mcp(ctx))
    if profile.sampled:
        notes.insert(
            0,
            f"Profiled on a reservoir sample of {profile.profiled_rows:,} of "
            f"{profile.row_count:,} rows.",
        )
    return ProfileOut(
        status="done",
        job_id=job.id,
        from_cache=result.from_cache,
        profile=profile,
        note=" ".join(notes) or None,
    )


def _shape_profile(
    profile: TableProfile, columns: list[str] | None, *, mcp: bool
) -> tuple[TableProfile, list[str]]:
    """Pick the asked-for columns, and for MCP callers keep the result under the size cap."""
    notes: list[str] = []
    shaped = profile.model_copy(deep=True)
    if columns:
        wanted = {c.lower() for c in columns}
        shaped.columns = [c for c in shaped.columns if c.name.lower() in wanted]
        missing = sorted(wanted - {c.name.lower() for c in shaped.columns})
        if missing:
            notes.append(f"{profile.table} has no column {', '.join(missing)}.")
    if not mcp or len(shaped.model_dump_json()) <= MCP_MAX_CHARS:
        return shaped, notes
    for column in shaped.columns:
        column.histogram = None
    total = len(shaped.columns)
    while len(shaped.model_dump_json()) > MCP_MAX_CHARS and len(shaped.columns) > 1:
        shaped.columns.pop()
    notes.append(
        f"Histograms are left out to keep this under {MCP_MAX_CHARS:,} characters"
        + (
            f", and so are {total - len(shaped.columns)} of {total} columns. Pass columns to "
            "get the others."
            if len(shaped.columns) < total
            else "."
        )
        + " Pass columns to get the histograms of a few columns."
    )
    return shaped, notes
