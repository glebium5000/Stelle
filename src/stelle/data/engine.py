"""The data engine: one per open workspace.

It owns the workspace database, the sources from `sources.yaml`, query jobs,
the result cache and the history. Actions in `actions.py` call it. The only
other code that builds SQL against the workspace database is `notebooks/sql.py`,
which defines and reads the views behind notebook cells.
"""

import base64
import contextlib
import datetime as dt
import decimal
import hashlib
import json
import logging
import math
import re
import threading
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

import duckdb
import pyarrow as pa
from pydantic import BaseModel, Field
from sqlglot import exp
from sqlglot.errors import ParseError

from stelle.core.actions import ActionContext, Actor
from stelle.core.errors import ErrorCode, StelleError
from stelle.core.jobs import Job, JobCancelled, JobHandle, JobRunner, JobStatus
from stelle.core.redact import Redactor, is_secret_ref
from stelle.core.secrets import Secrets
from stelle.core.settings import Settings
from stelle.core.workspace import Workspace
from stelle.data import files
from stelle.data.catalog import Catalog, CatalogTable, read_catalog
from stelle.data.database import Database
from stelle.data.export import format_for, write_export
from stelle.data.files import first_row, sql_ident, sql_str
from stelle.data.guard import check_read_only, statement_kind
from stelle.data.history import History, HistoryStatus
from stelle.data.models import (
    MCP_MAX_CHARS,
    MCP_MAX_ROWS,
    AttachDatabaseIn,
    AttachDatabaseOut,
    BadRowOut,
    Column,
    ColumnInfo,
    CreateTableOut,
    DescribeTableOut,
    ExportResultIn,
    ExportResultOut,
    ImportedSource,
    ImportFileIn,
    ImportFileOut,
    ListSourcesOut,
    RemoveSourceOut,
    Rows,
    SchemaOut,
    SchemaSource,
    SchemaTable,
    SourceInfo,
    TableInfo,
    TableProfile,
)
from stelle.data.profile import PROFILE_VERSION, profile_relation
from stelle.data.results import ResultColumn, ResultInfo, ResultStore
from stelle.data.sources import (
    Connection,
    FileKind,
    Mode,
    Source,
    SourcesFile,
    check_source_name,
    load_sources,
    name_from,
    resolve_path,
    save_sources,
    source_not_found,
    stored_path,
)

log = logging.getLogger(__name__)

BATCH_ROWS = 65_536
MCP_MAX_CELL_CHARS = 2_000

_EXTENSIONS = {"sqlite": "sqlite", "postgres": "postgres", "mysql": "mysql"}
_READ_ONLY_HINTS = (
    "read-only mode",
    "read only mode",
    "configuration has been locked",
    "external access is disabled",
    "file system operations are disabled",
    "loading external extensions is disabled",
    "in read-only mode",
)


class SourceState(BaseModel):
    """Machine state for one source, kept in `.stelle/data/state.json`."""

    fingerprint: str | None = None
    row_count: int | None = None
    skipped_rows: int = 0
    cache_file: str | None = None


class EngineState(BaseModel):
    sources: dict[str, SourceState] = Field(default_factory=dict[str, SourceState])


class ProfileResult(BaseModel):
    """What a profile job returns: the profile, and whether it came from the cache."""

    profile: TableProfile
    from_cache: bool


class _CachedProfile(BaseModel):
    table: str
    fingerprint: str
    settings: str
    profile: TableProfile


_KIND_NAMES = {
    "csv": "CSV",
    "tsv": "TSV",
    "excel": "Excel",
    "parquet": "Parquet",
    "json": "JSON",
    "ndjson": "NDJSON",
    "postgres": "Postgres",
    "mysql": "MySQL",
    "sqlite": "SQLite",
}


class DataEngine:
    def __init__(self, workspace: Workspace, settings: Settings, secrets: Secrets) -> None:
        self.workspace = workspace
        self.settings = settings
        self.secrets = secrets
        self.redactor = Redactor(secrets.resolved)
        self.data_dir = workspace.state / "data"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.source_cache = workspace.cache_dir / "sources"
        self.source_cache.mkdir(parents=True, exist_ok=True)
        self.results = ResultStore(
            workspace.cache_dir / "results",
            max_results=settings.data.max_results,
            max_age_hours=settings.data.max_result_age_hours,
            max_bytes=settings.data.max_result_mb * 1024**2,
        )
        self.results.prune()
        self.history = History(self.data_dir / "history.sqlite")
        self.jobs = JobRunner()
        self.profiles_dir = workspace.cache_dir / "profiles"
        self.profiles_dir.mkdir(parents=True, exist_ok=True)
        self.profile_on_import = True
        """Start a background profile after each import. Tests switch it off."""
        self._profile_jobs: dict[str, str] = {}
        self._profile_lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._on_close: list[Callable[[], None]] = []
        self._state = self._load_state()
        self._sources = SourcesFile()
        self._errors: dict[str, str] = {}
        self.db = Database(
            workspace, settings, setup=self._setup_instance, allowed_paths=self._readable_paths
        )
        self.reload()

    # Lifecycle

    def reload(self) -> None:
        """Read sources.yaml and recreate every view, table and attachment from it."""
        self._sources = load_sources(self.workspace)
        self._errors = {}
        with self.db.write() as con:
            for source in self._sources.sources:
                if source.is_database:
                    continue
                try:
                    self._materialize(con, source)
                except StelleError as exc:
                    self._errors[source.name] = exc.message
                except duckdb.Error as exc:
                    self._errors[source.name] = self._scrub(_first_line(exc))
        self._save_state()

    def close(self) -> None:
        for callback in reversed(self._on_close):
            try:
                callback()
            except Exception:
                log.exception("a close callback failed")
        self._on_close.clear()
        self.jobs.shutdown()
        self.db.close()

    def on_close(self, callback: Callable[[], None]) -> None:
        """Run `callback` when the engine closes, before its database does."""
        self._on_close.append(callback)

    # Instance setup

    def _setup_instance(self, con: duckdb.DuckDBPyConnection, read_only: bool) -> None:
        for source in self._sources.sources:
            if not source.is_database:
                continue
            try:
                self._attach(con, source, read_only=read_only or source.read_only, install=False)
            except StelleError as exc:
                self._errors[source.name] = exc.message
            else:
                self._errors.pop(source.name, None)

    def _readable_paths(self) -> list[Path]:
        """Files the read-only instance may read: what linked sources point at."""
        paths: list[Path] = []
        for source in self._sources.sources:
            if source.kind == "sqlite" and source.path:
                paths.append(self._path(source.path))
            elif source.is_file and source.mode == "link":
                state = self._state.sources.get(source.name)
                if state and state.cache_file:
                    paths.append(self.source_cache / state.cache_file)
                elif source.path:
                    paths.append(self._path(source.path))
        return paths

    def _attach(
        self, con: duckdb.DuckDBPyConnection, source: Source, *, read_only: bool, install: bool
    ) -> None:
        extension = _EXTENSIONS[source.kind]
        self._load_extension(con, extension, install=install)
        options = [f"TYPE {source.kind}"]
        password: str | None = None
        if source.kind == "sqlite":
            assert source.path is not None
            target = sql_str(str(self._path(source.path)))
        else:
            assert source.connection is not None
            secret_name = f"stelle_{source.name}"
            password = self._create_secret(con, source.kind, secret_name, source.connection)
            target = "''"
            options.append(f"SECRET {sql_ident(secret_name)}")
        if read_only:
            options.append("READ_ONLY")
        try:
            con.execute(f"DETACH DATABASE IF EXISTS {sql_ident(source.name)}")
            con.execute(f"ATTACH {target} AS {sql_ident(source.name)} ({', '.join(options)})")
        except duckdb.Error as exc:
            raise StelleError(
                "attach_failed",
                f"Stelle couldn't attach {source.name}: {self._scrub(_first_line(exc), password)}. "
                "Check the connection details and that the database is running.",
            ) from None

    def _create_secret(
        self, con: duckdb.DuckDBPyConnection, kind: str, name: str, connection: Connection
    ) -> str | None:
        """A temporary DuckDB secret, so the password never appears in an ATTACH string."""
        parts = [f"TYPE {kind}", f"HOST {sql_str(connection.host)}"]
        if connection.port is not None:
            parts.append(f"PORT {int(connection.port)}")
        parts.append(f"DATABASE {sql_str(connection.database)}")
        if connection.user is not None:
            parts.append(f"USER {sql_str(connection.user)}")
        password: str | None = None
        if connection.password is not None:
            # Resolved here, at the moment of use, and nowhere else.
            password = self.secrets.resolve(connection.password)
            parts.append(f"PASSWORD {sql_str(password)}")
        try:
            con.execute(
                f"CREATE OR REPLACE TEMPORARY SECRET {sql_ident(name)} ({', '.join(parts)})"
            )
        except duckdb.Error as exc:
            raise StelleError(
                "attach_failed",
                f"Stelle couldn't set up the connection for {name}: "
                f"{self._scrub(_first_line(exc), password)}.",
            ) from None
        return password

    def _load_extension(
        self, con: duckdb.DuckDBPyConnection, extension: str, *, install: bool
    ) -> None:
        try:
            if install:
                con.execute(f"INSTALL {extension}")
            con.execute(f"LOAD {extension}")
        except duckdb.Error as exc:
            raise StelleError(
                "attach_failed",
                f"DuckDB's {extension} extension isn't available ({_first_line(exc)}). "
                "DuckDB downloads it the first time you attach this kind of database, so "
                "connect to the internet once and attach it again.",
            ) from None

    # Materialising sources

    def _materialize(self, con: duckdb.DuckDBPyConnection, source: Source) -> None:
        if source.kind == "table":
            if _object_type(con, source.name) is None:
                assert source.sql is not None
                _check_table_query(source.sql)
                con.execute(f"CREATE TABLE {sql_ident(source.name)} AS {source.sql}")
            return
        path = self._path(cast(str, source.path))
        if source.mode == "import":
            if _object_type(con, source.name) is not None:
                return
            if not path.is_file():
                raise _missing_file(source.path or "")
            self._load_file(con, source, path)
            return
        if not path.is_file():
            raise _missing_file(source.path or "")
        reader = self._linked_reader(con, source, path)
        con.execute(f"CREATE OR REPLACE VIEW {sql_ident(source.name)} AS SELECT * FROM {reader}")

    def _linked_reader(self, con: duckdb.DuckDBPyConnection, source: Source, path: Path) -> str:
        """The reader for a linked file, rebuilding any cached copy if the file changed."""
        kind = cast(FileKind, source.kind)
        state = self._state.sources.setdefault(source.name, SourceState())
        current = files.fingerprint(path)
        if kind == "excel":
            cache = self.source_cache / f"{source.name}.parquet"
            if state.fingerprint != current or not cache.exists():
                state.row_count = files.excel_to_parquet(
                    path,
                    cast(str, source.sheet),
                    cache,
                    header_row=int(cast(int, source.options.get("header_row", 1))),
                    header_rows=int(cast(int, source.options.get("header_rows", 1))),
                )
            state.fingerprint, state.cache_file = current, cache.name
            return files.parquet_reader(cache)
        if kind in ("csv", "tsv"):
            encoding = str(source.options.get("encoding") or "utf-8")
            read_path = path
            if encoding not in ("utf-8", "utf-8-sig"):
                read_path = self.source_cache / f"{source.name}.csv"
                if state.fingerprint != current or not read_path.exists():
                    files.transcode(path, encoding, read_path)
                state.cache_file = read_path.name
            dialect = files.sniff_csv(
                con,
                read_path,
                delimiter=_opt_str(source.options, "delimiter"),
                quote=_opt_str(source.options, "quote"),
                escape=_opt_str(source.options, "escape"),
                header=_opt_bool(source.options, "header"),
                skip=_opt_int(source.options, "skip"),
                full_sample=path.stat().st_size <= files.LINK_THRESHOLD_BYTES,
            )
            if state.fingerprint != current:
                state.row_count = None
            state.fingerprint = current
            skip = bool(source.options.get("skip_bad_rows", False))
            return files.csv_reader(read_path, dialect, skip_bad_rows=skip)
        if state.fingerprint != current:
            state.row_count = None
        state.fingerprint = current
        if kind == "parquet":
            return files.parquet_reader(path)
        return files.json_reader(path, kind)

    def _load_file(
        self, con: duckdb.DuckDBPyConnection, source: Source, path: Path
    ) -> tuple[int, files.BadRowReport | None]:
        """Create the view or table for a file source. Returns rows and any bad-row report."""
        kind = cast(FileKind, source.kind)
        name = sql_ident(source.name)
        state = self._state.sources.setdefault(source.name, SourceState())
        report: files.BadRowReport | None = None
        temp_files: list[Path] = []
        try:
            if kind == "excel":
                cache = self.source_cache / f"{source.name}.parquet"
                rows = files.excel_to_parquet(
                    path,
                    cast(str, source.sheet),
                    cache,
                    header_row=int(cast(int, source.options.get("header_row", 1))),
                    header_rows=int(cast(int, source.options.get("header_rows", 1))),
                )
                reader = files.parquet_reader(cache)
                if source.mode == "import":
                    temp_files.append(cache)
                else:
                    state.fingerprint, state.cache_file = files.fingerprint(path), cache.name
            elif kind in ("csv", "tsv"):
                reader, rows, report = self._prepare_csv(con, source, path, state, temp_files)
            else:
                reader = (
                    files.parquet_reader(path)
                    if kind == "parquet"
                    else files.json_reader(path, kind)
                )
                rows = -1
                if source.mode == "link":
                    state.fingerprint = files.fingerprint(path)
            verb = "VIEW" if source.mode == "link" else "TABLE"
            try:
                con.execute(f"CREATE {verb} {name} AS SELECT * FROM {reader}")
                if rows < 0 or source.mode == "import":
                    counted = first_row(con, f"SELECT count(*) FROM {name}")
                    rows = int(counted[0]) if counted else 0
            except duckdb.Error as exc:
                raise StelleError(
                    "file_has_bad_rows",
                    f"Stelle couldn't read {path.name}: {_first_line(exc)}. "
                    "Check the file and try again.",
                ) from None
        finally:
            for temp in temp_files:
                temp.unlink(missing_ok=True)
        state.row_count = rows
        state.skipped_rows = report.count if report else 0
        return rows, report

    def _prepare_csv(
        self,
        con: duckdb.DuckDBPyConnection,
        source: Source,
        path: Path,
        state: SourceState,
        temp_files: list[Path],
    ) -> tuple[str, int, files.BadRowReport]:
        opts = source.options
        encoding = _opt_str(opts, "encoding") or files.detect_encoding(path)
        read_path = path
        if encoding not in ("utf-8", "utf-8-sig"):
            read_path = files.transcode(path, encoding, self.source_cache / f"{source.name}.csv")
            if source.mode == "import":
                temp_files.append(read_path)
            else:
                state.cache_file = read_path.name
        size = path.stat().st_size
        dialect = files.sniff_csv(
            con,
            read_path,
            delimiter=_opt_str(opts, "delimiter") or ("\t" if source.kind == "tsv" else None),
            quote=_opt_str(opts, "quote"),
            escape=_opt_str(opts, "escape"),
            header=_opt_bool(opts, "header"),
            skip=_opt_int(opts, "skip"),
            full_sample=size <= files.LINK_THRESHOLD_BYTES,
        )
        good, report = files.scan_bad_rows(con, read_path, dialect)
        skip_bad = bool(opts.get("skip_bad_rows", False))
        if report.count and not skip_bad:
            raise StelleError(
                "file_has_bad_rows",
                f"{report.describe(path.name)}. Fix those lines, or import again with "
                "skip_bad_rows to load the rest and keep a count of what was skipped.",
            )
        source.options.update(dialect.options())
        source.options["encoding"] = encoding
        if source.mode == "link":
            state.fingerprint = files.fingerprint(path)
        reader = files.csv_reader(read_path, dialect, skip_bad_rows=bool(report.count))
        return reader, good, report

    # Sources: list, describe

    def list_sources(self) -> ListSourcesOut:
        with self.db.read() as cur:
            objects = _main_objects(cur)
            attached: dict[str, list[tuple[str, str, str]]] = {}
            for db_name, schema, table, kind in cur.execute(
                "SELECT database_name, schema_name, table_name, 'table' FROM duckdb_tables() "
                "WHERE database_name <> current_database() AND NOT temporary "
                "UNION ALL SELECT database_name, schema_name, view_name, 'view' "
                "FROM duckdb_views() "
                "WHERE database_name <> current_database() AND NOT internal AND NOT temporary "
                "ORDER BY 1, 2, 3"
            ).fetchall():
                attached.setdefault(str(db_name).lower(), []).append(
                    (str(schema), str(table), str(kind))
                )
            infos: list[SourceInfo] = []
            owned: set[str] = set()
            for source in self._sources.sources:
                info = SourceInfo(
                    name=source.name,
                    kind=source.kind,
                    mode=source.mode,
                    path=source.path,
                    sheet=source.sheet,
                    read_only=source.read_only if source.is_database else None,
                )
                error = self._errors.get(source.name)
                if error:
                    info.status, info.error = "unavailable", error
                state = self._state.sources.get(source.name)
                if state and state.skipped_rows:
                    info.skipped_rows = state.skipped_rows
                if source.is_database:
                    for schema, table, kind in attached.get(source.name.lower(), []):
                        qualified = f"{source.name}.{schema}.{table}"
                        count = _count(cur, qualified) if source.kind == "sqlite" else None
                        info.tables.append(
                            TableInfo(name=qualified, type=_table_type(kind), row_count=count)
                        )
                else:
                    kind = objects.get(source.name.lower())
                    owned.add(source.name.lower())
                    if kind is not None:
                        count = state.row_count if state and state.row_count is not None else None
                        if count is None and (kind == "table" or source.kind == "parquet"):
                            count = _count(cur, source.name)
                        info.tables.append(TableInfo(name=source.name, type=kind, row_count=count))
                infos.append(info)
            other = [
                TableInfo(
                    name=name, type=kind, row_count=_count(cur, name) if kind == "table" else None
                )
                for name, kind in sorted(objects.items())
                if name not in owned
            ]
        return ListSourcesOut(sources=infos, other_tables=other)

    def describe_table(self, table: str, *, mcp: bool) -> DescribeTableOut:
        qualified = _qualify(table)
        with self.db.read() as cur:
            try:
                described = cur.execute(f"DESCRIBE {qualified}").fetchall()
            except duckdb.Error:
                raise source_not_found(table) from None
            kind = _object_kind(cur, table)
            count_row = first_row(cur, f"SELECT count(*) FROM {qualified}")
            sample = cur.sql(f"SELECT * FROM {qualified} LIMIT 10")
            sample_table = sample.to_arrow_table()
            columns = [
                Column(name=n, type=str(t))
                for n, t in zip(sample.columns, sample.types, strict=True)
            ]
        return DescribeTableOut(
            table=table,
            type=kind,
            columns=[
                ColumnInfo(name=str(r[0]), type=str(r[1]), nullable=str(r[2]).upper() != "NO")
                for r in described
            ],
            row_count=int(count_row[0]) if count_row else None,
            sample=to_rows(sample_table, columns, offset=0, mcp=mcp),
        )

    # Sources: change

    def import_file(self, args: ImportFileIn, actor: Actor) -> ImportFileOut:
        path = resolve_path(self.workspace, self.settings, args.path)
        if not path.is_file():
            raise _missing_file(args.path)
        kind: FileKind = args.kind or files.detect_kind(path)
        mode: Mode = args.mode or cast(Mode, files.default_mode(kind, path.stat().st_size))
        if kind == "excel":
            sheets = [args.sheet] if args.sheet else files.excel_sheets(path)
            base = args.name or name_from(path.stem)
            if args.sheet or len(sheets) == 1:
                names = [base]
            else:
                names = [f"{base}_{name_from(s)}"[:63] for s in sheets]
        else:
            sheets = [None]
            names = [args.name or name_from(path.stem)]
        for name in names:
            check_source_name(name)
        planned: list[Source] = []
        for name, sheet in zip(names, sheets, strict=True):
            options: dict[str, Any] = {}
            if kind == "excel":
                options = {"header_row": args.header_row, "header_rows": args.header_rows}
            elif kind in ("csv", "tsv"):
                if args.delimiter is not None:
                    options["delimiter"] = args.delimiter
                if args.header is not None:
                    options["header"] = args.header
                if args.skip_bad_rows:
                    options["skip_bad_rows"] = True
            planned.append(
                Source(
                    name=name,
                    kind=kind,
                    path=stored_path(self.workspace, path),
                    mode=mode,
                    sheet=sheet,
                    options=options,
                )
            )
        results: list[ImportedSource] = []
        with self.db.write() as con:
            self._sources = load_sources(self.workspace)
            for source in planned:
                self._check_free(con, source.name)
            con.begin()
            try:
                for source in planned:
                    rows, report = self._load_file(con, source, path)
                    described = con.execute(f"DESCRIBE {sql_ident(source.name)}").fetchall()
                    results.append(
                        ImportedSource(
                            name=source.name,
                            kind=kind,
                            mode=mode,
                            sheet=source.sheet,
                            row_count=rows,
                            columns=[Column(name=str(r[0]), type=str(r[1])) for r in described],
                            skipped_rows=report.count if report else 0,
                            bad_rows=[
                                BadRowOut(line=b.line, reason=b.reason, column=b.column)
                                for b in (report.rows if report else [])
                            ],
                        )
                    )
                con.commit()
            except BaseException:
                con.rollback()
                for source in planned:
                    self._forget(source.name)
                raise
            self._sources.sources.extend(planned)
            save_sources(self.workspace, self._sources)
            self._save_state()
        for imported in results:
            imported.profile_job_id = self._background_profile(imported.name)
        return ImportFileOut(sources=results)

    def create_table(self, name: str, sql: str, actor: Actor) -> CreateTableOut:
        check_source_name(name)
        _check_table_query(sql)
        started = dt.datetime.now(dt.UTC)
        t0 = time.monotonic()
        # External access off: the query reads sources, not other files, and can't
        # write files, attach or load anything.
        with self.db.write(external_access=False) as con:
            self._sources = load_sources(self.workspace)
            self._check_free(con, name)
            _check_one_select(con, sql)
            try:
                con.execute(f"CREATE TABLE {sql_ident(name)} AS {sql.strip().rstrip(';')}")
                counted = first_row(con, f"SELECT count(*) FROM {sql_ident(name)}")
                described = con.execute(f"DESCRIBE {sql_ident(name)}").fetchall()
            except duckdb.Error as exc:
                error = self._query_error(exc)
                self._record(
                    sql, actor, started, t0, "failed", kind="create_table", error=error.code
                )
                raise error from None
            rows = int(counted[0]) if counted else 0
            self._sources.sources.append(
                Source(name=name, kind="table", sql=sql.strip().rstrip(";"))
            )
            save_sources(self.workspace, self._sources)
            self._state.sources[name] = SourceState(row_count=rows)
            self._save_state()
        self._record(sql, actor, started, t0, "done", kind="create_table", rows=rows)
        return CreateTableOut(
            name=name,
            row_count=rows,
            columns=[Column(name=str(r[0]), type=str(r[1])) for r in described],
        )

    def attach_database(self, args: AttachDatabaseIn, actor: Actor) -> AttachDatabaseOut:
        check_source_name(args.name)
        if not args.read_only and not actor.is_user:
            raise StelleError(
                "attach_failed",
                "MCP clients can only attach databases read-only. Attach it writable from "
                "the Stelle UI or CLI if you need to.",
            )
        if args.password is not None and not is_secret_ref(args.password):
            raise StelleError(
                "plain_text_secret",
                "Pass the password as a secret:<name> reference, not the password itself. "
                "Save it first with `stelle secrets set <name>`.",
            )
        if args.kind == "sqlite":
            if not args.path:
                raise StelleError(
                    "invalid_arguments", "A SQLite database needs a path to the file."
                )
            path = resolve_path(self.workspace, self.settings, args.path)
            if not path.is_file():
                raise _missing_file(args.path)
            source = Source(
                name=args.name,
                kind="sqlite",
                path=stored_path(self.workspace, path),
                read_only=args.read_only,
            )
        else:
            if not args.database:
                raise StelleError(
                    "invalid_arguments", f"A {args.kind} database needs the database name."
                )
            source = Source(
                name=args.name,
                kind=args.kind,
                read_only=args.read_only,
                connection=Connection(
                    host=args.host or "localhost",
                    port=args.port,
                    database=args.database,
                    user=args.user,
                    password=args.password,
                ),
            )
        with self.db.write() as con:
            self._sources = load_sources(self.workspace)
            self._check_free(con, source.name)
            self._attach(con, source, read_only=source.read_only, install=True)
            tables = [
                TableInfo(name=f"{source.name}.{r[0]}.{r[1]}", type="table", row_count=None)
                for r in con.execute(
                    "SELECT schema_name, table_name FROM duckdb_tables() WHERE database_name = ? "
                    "ORDER BY 1, 2",
                    [source.name],
                ).fetchall()
            ]
            self._sources.sources.append(source)
            save_sources(self.workspace, self._sources)
            self._errors.pop(source.name, None)
        return AttachDatabaseOut(
            name=source.name, kind=args.kind, read_only=source.read_only, tables=tables
        )

    def remove_source(self, name: str) -> RemoveSourceOut:
        removed: list[str] = []
        with self.db.write() as con:
            self._sources = load_sources(self.workspace)
            source = self._sources.get(name)
            if source.is_database:
                con.execute(f"DETACH DATABASE IF EXISTS {sql_ident(source.name)}")
                removed.append(f"attachment {source.name}")
            else:
                kind = _object_type(con, source.name)
                if kind is not None:
                    con.execute(f"DROP {kind.upper()} IF EXISTS {sql_ident(source.name)}")
                    removed.append(f"{kind} {source.name}")
            for cached in self._forget(source.name):
                removed.append(f"cached copy {cached}")
            self._sources.sources = [s for s in self._sources.sources if s.name != source.name]
            save_sources(self.workspace, self._sources)
            self._errors.pop(source.name, None)
        return RemoveSourceOut(name=source.name, removed=removed)

    def _check_free(self, con: duckdb.DuckDBPyConnection, name: str) -> None:
        taken = {n.lower() for n in self._sources.names()}
        if name.lower() in taken or _object_type(con, name) is not None:
            raise StelleError(
                "source_exists",
                f"There's already a source or table called {name!r}. Pick another name, or "
                "remove the old one first with data_remove_source.",
            )

    def _forget(self, name: str) -> list[str]:
        """Drop a source's machine state and cached copies. Returns the files removed."""
        removed: list[str] = []
        with self._state_lock:
            self._state.sources.pop(name, None)
        for suffix in (".parquet", ".csv"):
            cached = self.source_cache / f"{name}{suffix}"
            if cached.exists():
                cached.unlink()
                removed.append(cached.name)
        profile = self._profile_path(name)
        if profile.exists():
            profile.unlink()
            removed.append(f"profiles/{profile.name}")
        self._save_state()
        return removed

    # Queries

    def start_query(
        self,
        sql: str,
        actor: Actor,
        *,
        parse_guard: bool = True,
        instance_guard: bool = True,
    ) -> Job:
        """Start a query job. Both guards are always on for actions; tests switch one off."""
        started = dt.datetime.now(dt.UTC)
        t0 = time.monotonic()
        if parse_guard:
            try:
                check_read_only(sql)
            except StelleError as exc:
                self._record(sql, actor, started, t0, "refused", error=exc.code)
                raise

        def run(handle: JobHandle) -> ResultInfo:
            try:
                info = self._run_query(sql, handle, instance_guard)
            except (JobCancelled, duckdb.InterruptException):
                self._record(sql, actor, started, t0, "cancelled", job_id=handle.id)
                raise JobCancelled from None
            except StelleError as exc:
                status: HistoryStatus = "cancelled" if handle.cancelled else "failed"
                self._record(sql, actor, started, t0, status, error=exc.code, job_id=handle.id)
                raise
            except (duckdb.Error, pa.ArrowException) as exc:
                if handle.cancelled:
                    self._record(sql, actor, started, t0, "cancelled", job_id=handle.id)
                    raise JobCancelled from None
                error = self._query_error(exc)
                self._record(sql, actor, started, t0, "failed", error=error.code, job_id=handle.id)
                raise error from None
            self._record(
                sql,
                actor,
                started,
                t0,
                "done",
                rows=info.total_rows,
                job_id=handle.id,
                result_id=info.id,
            )
            return info

        return self.jobs.submit("query", run)

    def _run_query(self, sql: str, handle: JobHandle, instance_guard: bool) -> ResultInfo:
        opener = self.db.read() if instance_guard else self.db.write()
        with opener as cur:
            handle.on_cancel(_interrupter(cur))
            handle.check()
            relation = cur.sql(sql)
            columns = [
                ResultColumn(name=n, type=str(t))
                for n, t in zip(relation.columns, relation.types, strict=True)
            ]
            reader = relation.to_arrow_reader(BATCH_ROWS)
            return self.results.write(reader, columns, check=handle.check)

    def page(
        self, result_id: str, offset: int, limit: int, *, mcp: bool
    ) -> tuple[ResultInfo, Rows]:
        info = self.results.info(result_id)
        wanted = min(limit, max(info.total_rows - offset, 0))
        if mcp:
            limit = min(limit, MCP_MAX_ROWS)
        table = self.results.page(result_id, offset, limit)
        columns = [Column(name=c.name, type=c.type) for c in info.columns]
        rows = to_rows(table, columns, offset=offset, mcp=mcp)
        shown_end = offset + len(rows.rows)
        if len(rows.rows) < wanted:
            rows.truncated = True
        if shown_end < info.total_rows and (mcp or rows.truncated):
            rows.note = (
                f"Showing rows {offset} to {shown_end - 1} of {info.total_rows}. "
                f"Call data_get_page with result_id {result_id} and offset {shown_end} for more."
            )
        return info, rows

    def page_ipc(self, result_id: str, offset: int, limit: int) -> bytes:
        """A page as Arrow IPC stream bytes, for the HTTP API."""
        return self.results.page_ipc(result_id, offset, limit)

    def export_result(self, args: ExportResultIn) -> ExportResultOut:
        info = self.results.info(args.result_id)
        target = resolve_path(self.workspace, self.settings, args.path)
        if target.exists():
            raise StelleError(
                "file_exists",
                f"{args.path} already exists. Pick a new file name; exports never overwrite.",
            )
        fmt = format_for(target, args.format)
        write_export(
            target,
            fmt,
            self.results.schema(info.id),
            self.results.batches(info.id),
            info.total_rows,
        )
        return ExportResultOut(
            path=stored_path(self.workspace, target),
            format=fmt,
            rows=info.total_rows,
            bytes=target.stat().st_size,
            sha256=files.sha256_file(target),
        )

    # Schema and catalog

    def catalog(self) -> Catalog:
        """Every table and view queries can see, with columns and where each comes from."""
        with self.db.read() as cur:
            catalog = read_catalog(cur)
        by_name = {s.name.lower(): s for s in self._sources.sources}
        for table in catalog.tables:
            if table.attached:
                source = by_name.get(table.database.lower())
                if source is not None and source.is_database:
                    table.source, table.source_kind = source.name, source.kind
                    table.description = (
                        f"in the attached {_KIND_NAMES.get(source.kind, source.kind)} "
                        f"database {source.name}"
                    )
                continue
            source = by_name.get(table.name.lower()) if table.schema == "main" else None
            if source is None or source.is_database:
                continue
            _describe_source(table, source)
        return catalog

    def schema(self, *, mcp: bool) -> SchemaOut:
        listed = self.list_sources()
        catalog = self.catalog()
        columns: dict[str, list[Column]] = {}
        for table in catalog.tables:
            columns[table.sql_name.lower()] = [Column(name=n, type=t) for n, t in table.columns]

        def schema_table(info: TableInfo) -> SchemaTable:
            return SchemaTable(
                name=info.name,
                type=info.type,
                row_count=info.row_count,
                columns=columns.get(info.name.lower(), []),
            )

        out = SchemaOut(
            sources=[
                SchemaSource(
                    name=s.name,
                    kind=s.kind,
                    mode=s.mode,
                    status=s.status,
                    error=s.error,
                    tables=[schema_table(t) for t in s.tables],
                )
                for s in listed.sources
            ],
            other_tables=[schema_table(t) for t in listed.other_tables],
        )
        if mcp:
            _cap_schema(out)
        return out

    # Profiles

    def start_profile(
        self,
        table: str,
        *,
        refresh: bool = False,
        sample_above: int | None = None,
        sample_rows: int | None = None,
    ) -> Job:
        """Start a profile job, or return the one already running for this table.

        Sampling limits left out come from the `[data]` settings.
        """
        above = self.settings.data.sample_above if sample_above is None else sample_above
        rows = self.settings.data.sample_rows if sample_rows is None else sample_rows
        qualified = _qualify(table)
        key = ".".join(_parts(table)).lower()
        with self._profile_lock:
            running = self._profile_jobs.get(key)
            if running is not None and not refresh:
                with contextlib.suppress(StelleError):
                    job = self.jobs.get(running)
                    if job.status in (JobStatus.QUEUED, JobStatus.RUNNING):
                        return job

            def run(handle: JobHandle) -> ProfileResult:
                return self._profile(table, qualified, key, handle, refresh, above, rows)

            job = self.jobs.submit("profile", run)
            self._profile_jobs[key] = job.id
            return job

    def _background_profile(self, name: str) -> str | None:
        if not self.profile_on_import:
            return None
        try:
            job = self.start_profile(name)
        except Exception:
            log.exception("couldn't start the profile of %s", name)
            return None
        return job.id

    def _profile(
        self,
        table: str,
        qualified: str,
        key: str,
        handle: JobHandle,
        refresh: bool,
        sample_above: int,
        sample_rows: int,
    ) -> ProfileResult:
        started = time.monotonic()
        settings = f"v{PROFILE_VERSION}:{sample_above}:{sample_rows}"
        try:
            with self.db.read() as cur:
                handle.on_cancel(_interrupter(cur))
                handle.check()
                try:
                    described = cur.execute(f"DESCRIBE {qualified}").fetchall()
                except duckdb.Error:
                    raise source_not_found(table) from None
                fingerprint, rows = self._fingerprint(cur, table, qualified, described)
                if not refresh:
                    cached = self._cached_profile(key, fingerprint, settings)
                    if cached is not None:
                        return ProfileResult(profile=cached, from_cache=True)
                if rows is None:
                    counted = first_row(cur, f"SELECT count(*) FROM {qualified}")
                    rows = int(counted[0]) if counted else 0
                handle.check()
                profiled = profile_relation(
                    cur,
                    qualified,
                    rows,
                    sample_above=sample_above,
                    sample_rows=sample_rows,
                    check=handle.check,
                )
        except (JobCancelled, duckdb.InterruptException):
            raise JobCancelled from None
        except duckdb.Error as exc:
            if handle.cancelled:
                raise JobCancelled from None
            raise StelleError(
                "query_failed",
                f"Stelle couldn't profile {table}: {self._scrub(_first_line(exc))}. "
                "Check that the table can be queried, then try again.",
            ) from None
        profile = TableProfile(
            table=table,
            row_count=rows,
            profiled_rows=profiled.profiled_rows,
            sampled=profiled.sampled,
            fingerprint=fingerprint,
            created_at=dt.datetime.now(dt.UTC),
            elapsed_seconds=round(time.monotonic() - started, 3),
            columns=profiled.columns,
        )
        self._save_profile(key, fingerprint, settings, profile)
        return ProfileResult(profile=profile, from_cache=False)

    def cached_profile(self, table: str) -> TableProfile | None:
        """The profile last kept for a table, if there is one. Nothing runs.

        It isn't checked against the table as it is now, so it suits hints such
        as how many distinct values a column has, and nothing that must be exact.
        """
        try:
            key = ".".join(_parts(table)).lower()
            path = self._profile_path(key)
            cached = _CachedProfile.model_validate_json(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, StelleError):
            return None
        return cached.profile if cached.table == key else None

    def _fingerprint(
        self,
        cur: duckdb.DuckDBPyConnection,
        table: str,
        qualified: str,
        described: list[tuple[Any, ...]],
    ) -> tuple[str, int | None]:
        """File size and modification time for linked files; rows and schema for tables.

        Returns the fingerprint and the row count when it had to count them.
        """
        parts = _parts(table)
        if len(parts) == 1:
            for source in self._sources.sources:
                if (
                    source.name.lower() == parts[0].lower()
                    and source.is_file
                    and source.mode == "link"
                    and source.path
                ):
                    path = self._path(source.path)
                    if path.is_file():
                        return f"file:{files.fingerprint(path)}", None
        counted = first_row(cur, f"SELECT count(*) FROM {qualified}")
        rows = int(counted[0]) if counted else 0
        schema = json.dumps([[str(r[0]), str(r[1])] for r in described])
        digest = hashlib.sha256(schema.encode("utf-8")).hexdigest()[:16]
        return f"table:{rows}:{digest}", rows

    def _profile_path(self, key: str) -> Path:
        digest = hashlib.sha256(key.lower().encode("utf-8")).hexdigest()[:24]
        return self.profiles_dir / f"{digest}.json"

    def _cached_profile(self, key: str, fingerprint: str, settings: str) -> TableProfile | None:
        path = self._profile_path(key)
        if not path.exists():
            return None
        try:
            cached = _CachedProfile.model_validate_json(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if cached.table != key or cached.fingerprint != fingerprint or cached.settings != settings:
            return None
        return cached.profile

    def _save_profile(
        self, key: str, fingerprint: str, settings: str, profile: TableProfile
    ) -> None:
        path = self._profile_path(key)
        record = _CachedProfile(
            table=key, fingerprint=fingerprint, settings=settings, profile=profile
        )
        tmp = path.with_suffix(f".{uuid.uuid4().hex}.tmp")
        try:
            tmp.write_text(record.model_dump_json(), encoding="utf-8")
            tmp.replace(path)
        except OSError:
            log.exception("couldn't cache the profile of %s", key)
            tmp.unlink(missing_ok=True)

    # Helpers

    def _path(self, value: str) -> Path:
        return resolve_path(self.workspace, self.settings, value)

    def _record(
        self,
        sql: str,
        actor: Actor,
        started: dt.datetime,
        t0: float,
        status: HistoryStatus,
        *,
        kind: str = "query",
        rows: int | None = None,
        error: str | None = None,
        job_id: str | None = None,
        result_id: str | None = None,
    ) -> None:
        try:
            self.history.record(
                sql=self.redactor.redact_text(sql),
                actor=str(actor),
                started_at=started,
                duration_ms=(time.monotonic() - t0) * 1000,
                status=status,
                kind=kind if kind != "query" else f"query:{statement_kind(sql)}",
                row_count=rows,
                error_code=error,
                job_id=job_id,
                result_id=result_id,
            )
        except Exception:
            log.exception("couldn't write query history")

    def query_error(self, exc: BaseException) -> StelleError:
        """A DuckDB error as a `StelleError`, with secrets scrubbed from its message."""
        return self._query_error(exc)

    def _query_error(self, exc: BaseException) -> StelleError:
        message = self._scrub(_first_line(exc))
        lowered = str(exc).lower()
        if isinstance(exc, duckdb.PermissionException) or any(
            h in lowered for h in _READ_ONLY_HINTS
        ):
            return StelleError(
                "query_not_read_only",
                f"The read-only query engine refused this statement: {message}. "
                "To save a result as a table, use data_create_table.",
            )
        return StelleError(
            "query_failed", f"The query failed: {message}. Fix the SQL and run it again."
        )

    def _scrub(self, text: str, extra: str | None = None) -> str:
        if extra:
            text = text.replace(extra, "[redacted]")
        return self.redactor.redact_text(text)

    def _load_state(self) -> EngineState:
        path = self.data_dir / "state.json"
        if not path.exists():
            return EngineState()
        try:
            return EngineState.model_validate_json(path.read_text(encoding="utf-8"))
        except ValueError:
            log.warning("ignoring unreadable %s", path)
            return EngineState()

    def _save_state(self) -> None:
        with self._state_lock:
            text = self._state.model_dump_json(indent=2)
        path = self.data_dir / "state.json"
        tmp = path.with_suffix(".tmp")
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(path)


# Engines per workspace

_engines: dict[Path, DataEngine] = {}
_engines_lock = threading.Lock()


def engine_for(ctx: ActionContext) -> DataEngine:
    """The engine for the action's workspace, created on first use."""
    root = ctx.workspace.root
    with _engines_lock:
        engine = _engines.get(root)
        if engine is None:
            engine = DataEngine(ctx.workspace, ctx.settings, ctx.secrets)
            _engines[root] = engine
        return engine


def close_engine(workspace: Workspace) -> None:
    with _engines_lock:
        engine = _engines.pop(workspace.root, None)
    if engine is not None:
        engine.close()


def close_all() -> None:
    with _engines_lock:
        engines = list(_engines.values())
        _engines.clear()
    for engine in engines:
        engine.close()


# Rows for callers


def to_rows(table: pa.Table, columns: list[Column], *, offset: int, mcp: bool) -> Rows:
    """Turn an Arrow table into JSON-ready rows, capped for MCP callers."""
    values = [table.column(i).to_pylist() for i in range(table.num_columns)]
    rows = [[_json_value(col[r], mcp) for col in values] for r in range(table.num_rows)]
    truncated = False
    if mcp:
        if len(rows) > MCP_MAX_ROWS:
            rows, truncated = rows[:MCP_MAX_ROWS], True
        if _size(rows) > MCP_MAX_CHARS:
            low, high = 0, len(rows)
            while low < high:
                mid = (low + high + 1) // 2
                if _size(rows[:mid]) <= MCP_MAX_CHARS:
                    low = mid
                else:
                    high = mid - 1
            rows, truncated = rows[:low], True
    return Rows(columns=columns, rows=rows, offset=offset, truncated=truncated)


def _size(rows: list[list[Any]]) -> int:
    return len(json.dumps(rows, ensure_ascii=False, separators=(",", ":")))


def _json_value(value: Any, mcp: bool) -> Any:
    if value is None or isinstance(value, bool | int):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else str(value)
    if isinstance(value, str):
        if mcp and len(value) > MCP_MAX_CELL_CHARS:
            return value[:MCP_MAX_CELL_CHARS] + "…"
        return value
    if isinstance(value, dt.datetime | dt.date | dt.time):
        return value.isoformat()
    if isinstance(value, decimal.Decimal | uuid.UUID | dt.timedelta):
        return str(value)
    if isinstance(value, bytes):
        return "base64:" + base64.b64encode(value).decode("ascii")
    if isinstance(value, dict):
        mapping = cast(dict[Any, Any], value)
        return {str(k): _json_value(v, mcp) for k, v in mapping.items()}
    if isinstance(value, list | tuple):
        items = cast(list[Any], value)
        return [_json_value(v, mcp) for v in items]
    return str(value)


# SQL helpers


def _interrupter(cur: duckdb.DuckDBPyConnection) -> Callable[[], None]:
    def interrupt() -> None:
        with contextlib.suppress(duckdb.Error):
            cur.interrupt()

    return interrupt


def _object_type(con: duckdb.DuckDBPyConnection, name: str) -> str | None:
    return _main_objects(con).get(name.lower())


def _main_objects(con: duckdb.DuckDBPyConnection) -> dict[str, Any]:
    rows = con.execute(
        "SELECT lower(table_name), 'table' FROM duckdb_tables() "
        "WHERE database_name = current_database() AND schema_name = 'main' AND NOT temporary "
        "UNION ALL SELECT lower(view_name), 'view' FROM duckdb_views() "
        "WHERE database_name = current_database() AND schema_name = 'main' "
        "AND NOT internal AND NOT temporary"
    ).fetchall()
    return {str(r[0]): r[1] for r in rows}


def _object_kind(con: duckdb.DuckDBPyConnection, table: str) -> Any:
    parts = _parts(table)
    name = parts[-1]
    rows = con.execute(
        "SELECT 'view' FROM duckdb_views() WHERE lower(view_name) = lower(?) AND NOT internal",
        [name],
    ).fetchall()
    return "view" if rows else "table"


def _table_type(kind: str) -> Any:
    return "view" if kind == "view" else "table"


def _count(con: duckdb.DuckDBPyConnection, table: str) -> int | None:
    try:
        row = first_row(con, f"SELECT count(*) FROM {_qualify(table)}")
    except duckdb.Error:
        return None
    return int(row[0]) if row else None


def _parts(table: str) -> list[str]:
    try:
        parsed = exp.to_table(table, dialect="duckdb")
    except (ParseError, ValueError):
        raise source_not_found(table) from None
    parts = [p for p in (parsed.catalog, parsed.db, parsed.name) if p]
    if not parts or any(not re.match(r"^[^\x00]{1,128}$", p) for p in parts):
        raise source_not_found(table)
    return parts


def _qualify(table: str) -> str:
    return ".".join(sql_ident(p) for p in _parts(table))


def _first_line(exc: BaseException) -> str:
    lines = str(exc).strip().splitlines()
    return lines[0] if lines else type(exc).__name__


def _missing_file(path: str) -> StelleError:
    return StelleError(
        "file_not_found",
        f"There's no file at {path}. Check the path; relative paths start at the workspace folder.",
    )


def _opt_str(options: dict[str, Any], key: str) -> str | None:
    value = options.get(key)
    return None if value is None else str(value)


def _opt_bool(options: dict[str, Any], key: str) -> bool | None:
    value = options.get(key)
    return None if value is None else bool(value)


def _opt_int(options: dict[str, Any], key: str) -> int | None:
    value = options.get(key)
    return None if value is None else int(value)


def _describe_source(table: CatalogTable, source: Source) -> None:
    table.source, table.source_kind = source.name, source.kind
    if source.kind == "table":
        table.description = "a table made from a query"
        return
    kind = _KIND_NAMES.get(source.kind, source.kind)
    what = f"the {kind} file {source.path}"
    if source.sheet:
        what = f"sheet {source.sheet} of {what}"
    table.description = f"linked to {what}" if source.mode == "link" else f"imported from {what}"


def _cap_schema(out: SchemaOut) -> None:
    """Leave out columns, table by table from the end, until the result fits for MCP."""
    tables = [t for s in out.sources for t in s.tables] + out.other_tables
    dropped = 0
    for table in reversed(tables):
        if len(out.model_dump_json()) <= MCP_MAX_CHARS:
            break
        if table.columns is not None:
            table.columns = None
            dropped += 1
    if dropped:
        out.truncated = True
        out.note = (
            f"Columns are left out for {dropped} of {len(tables)} tables to keep this under "
            f"{MCP_MAX_CHARS:,} characters. Call data_describe_table for those tables."
        )


def job_error(job: Job) -> StelleError:
    assert job.error is not None
    return StelleError(cast(ErrorCode, job.error.code), job.error.message)


def _check_table_query(sql: str) -> None:
    """A table's query passes the same guard as data_query: one read-only statement."""
    try:
        check_read_only(sql)
    except StelleError as exc:
        raise StelleError(
            exc.code,
            "data_create_table takes one read-only SELECT whose result becomes the table. "
            + exc.message,
        ) from None


def _check_one_select(con: duckdb.DuckDBPyConnection, sql: str) -> None:
    """DuckDB's own parser agrees it's one SELECT, so nothing else rides along."""
    try:
        statements = con.extract_statements(sql.strip().rstrip(";"))
    except duckdb.Error:
        statements = []
    if len(statements) != 1 or statements[0].type != duckdb.StatementType.SELECT:
        raise StelleError(
            "query_not_read_only",
            "data_create_table takes one SELECT whose result becomes the table. "
            "Send a single SELECT.",
        )
