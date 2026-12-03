"""SQL cells in DuckDB: one schema per notebook, one view per cell with an id.

A cell called `monthly_revenue` in `demo.md` becomes the view
`nb_demo.monthly_revenue`. While a cell of that notebook runs, `nb_demo` is
first on the search path, so cells read each other by bare name and two
notebooks can use the same ids.

Views are defined in the workspace database's read-write instance, with file
access switched off. Cells run in the read-only instance, like `data_query`.
"""

import hashlib
import logging
import re
import threading
import time
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass

import duckdb
import pyarrow as pa

from stelle.core.errors import StelleError
from stelle.data.engine import BATCH_ROWS, DataEngine
from stelle.data.files import sql_ident, sql_str
from stelle.data.guard import check_read_only
from stelle.data.notebooks.cache import OutputCache, OutputTable
from stelle.data.results import ResultColumn

log = logging.getLogger(__name__)

SCHEMA_PREFIX = "nb_"
_PLAIN = re.compile(r"^[a-z0-9_]+\Z")
_MISSING_TABLE = re.compile(r"Table with name (\S+) does not exist", re.IGNORECASE)
_KNOWN_TTL = 2.0


def schema_for(notebook: str) -> str:
    """The DuckDB schema for a notebook: `nb_demo` for `demo`.

    A name that isn't already lower-case letters, digits and underscores gets
    a short hash on the end, so `Q3 report` and `q3_report` don't share one.
    """
    if _PLAIN.match(notebook) and len(notebook) <= 48:
        return SCHEMA_PREFIX + notebook
    slug = re.sub(r"[^a-z0-9]+", "_", notebook.lower()).strip("_")[:40] or "notebook"
    digest = hashlib.sha256(notebook.encode("utf-8", errors="surrogatepass")).hexdigest()[:8]
    return f"{SCHEMA_PREFIX}{slug}_{digest}"


@dataclass(frozen=True)
class ViewDef:
    """A SQL cell to keep as a view."""

    name: str
    sql: str
    content_key: str
    reads: tuple[str, ...] = ()
    """Names of the other cells' views this one reads."""


class NotebookSql:
    """Defines notebook views and runs cell queries for one workspace."""

    def __init__(self, engine: DataEngine) -> None:
        self.engine = engine
        self._parser = duckdb.connect(":memory:")
        self._parser_lock = threading.Lock()
        self._known: frozenset[str] | None = None
        self._known_at = 0.0
        self._known_lock = threading.Lock()

    def close(self) -> None:
        with self._parser_lock:
            self._parser.close()

    # What exists

    def known_tables(self) -> frozenset[str]:
        """Every table and view name DuckDB can resolve, lower case. Cached for two seconds.

        While a write is running or waiting, the last answer is given again, so
        showing a notebook never queues behind it.
        """
        with self._known_lock:
            fresh = time.monotonic() - self._known_at < _KNOWN_TTL
            if self._known is not None and (fresh or self.engine.db.write_pending):
                return self._known
        with self.engine.db.read() as cur:
            # Other notebooks' views only resolve with their schema in front, so a bare
            # name can't mean one of them.
            rows = cur.execute(
                "SELECT lower(table_name) FROM duckdb_tables() "
                f"WHERE NOT starts_with(lower(schema_name), '{SCHEMA_PREFIX}') "
                "UNION SELECT lower(view_name) FROM duckdb_views() "
                f"WHERE NOT starts_with(lower(schema_name), '{SCHEMA_PREFIX}')"
            ).fetchall()
        known = frozenset(str(r[0]) for r in rows)
        with self._known_lock:
            self._known, self._known_at = known, time.monotonic()
        return known

    def views(self, schema: str) -> dict[str, str | None]:
        """The notebook's views by lower-case name, each with the content key it was made from."""
        with self.engine.db.read() as cur:
            return _views(cur, schema)

    def is_query(self, sql: str) -> bool:
        """Whether DuckDB reads `sql` as one SELECT-like statement, which a view can hold."""
        with self._parser_lock:
            try:
                statements = self._parser.extract_statements(sql)
            except duckdb.Error:
                return False
        return len(statements) == 1 and statements[0].type == duckdb.StatementType.SELECT

    # Defining views

    def define(
        self, schema: str, views: Sequence[ViewDef], keep: Collection[str]
    ) -> dict[str, StelleError]:
        """Make the notebook's views match `views`, which come in running order.

        Views whose names aren't in `keep` are dropped. Returns the cells whose
        views couldn't be made, with why. Nothing is written when every view
        is already there with the same content key.
        """
        errors: dict[str, StelleError] = {}
        checked: list[ViewDef] = []
        not_queries: set[str] = set()
        for view in views:
            unreadable = next((r for r in view.reads if r.lower() in not_queries), None)
            if unreadable is not None:
                errors[view.name.lower()] = _not_a_query(unreadable)
                continue
            try:
                check_read_only(view.sql, in_cell=True)
            except StelleError as exc:
                errors[view.name.lower()] = exc
                continue
            if not self.is_query(view.sql):
                # EXPLAIN and the like run fine, but there's nothing for a view to hold.
                not_queries.add(view.name.lower())
                continue
            checked.append(view)
        wanted = {name.lower() for name in keep}
        current = self.views(schema)
        stale = [name for name in current if name not in wanted]
        missing = [v for v in checked if current.get(v.name.lower()) != v.content_key]
        if not stale and not missing:
            return self._with_upstream_errors(views, errors)
        with self.engine.db.write(external_access=False) as con:
            con.execute(f"CREATE SCHEMA IF NOT EXISTS {sql_ident(schema)}")
            current = _views(con, schema)
            for name in current:
                if name not in wanted:
                    con.execute(f"DROP VIEW IF EXISTS {sql_ident(schema)}.{sql_ident(name)}")
            for view in checked:
                lowered = view.name.lower()
                if any(r.lower() in errors for r in view.reads):
                    continue
                if current.get(lowered) == view.content_key:
                    continue
                target = f"{sql_ident(schema)}.{sql_ident(view.name)}"
                body = view.sql.strip().rstrip(";").rstrip()
                try:
                    con.execute(f"CREATE OR REPLACE VIEW {target} AS {body}")
                    con.execute(f"COMMENT ON VIEW {target} IS {sql_str(view.content_key)}")
                except duckdb.Error as exc:
                    errors[lowered] = self.error(exc)
                    con.execute(f"DROP VIEW IF EXISTS {target}")
        with self._known_lock:
            self._known = None
        return self._with_upstream_errors(views, errors)

    @staticmethod
    def _with_upstream_errors(
        views: Sequence[ViewDef], errors: dict[str, StelleError]
    ) -> dict[str, StelleError]:
        for view in views:
            if view.name.lower() in errors:
                continue
            broken = next((r for r in view.reads if r.lower() in errors), None)
            if broken is not None:
                errors[view.name.lower()] = StelleError(
                    "query_failed",
                    f"This reads `{broken}`, which failed. Fix `{broken}` and run it again.",
                )
        return errors

    def drop_schema(self, schema: str) -> None:
        """Remove a notebook's schema and its views. Fine if it isn't there."""
        if not self.views(schema) and not self._schema_exists(schema):
            return
        with self.engine.db.write(external_access=False) as con:
            con.execute(f"DROP SCHEMA IF EXISTS {sql_ident(schema)} CASCADE")
        with self._known_lock:
            self._known = None

    def _schema_exists(self, schema: str) -> bool:
        with self.engine.db.read() as cur:
            return _schema_exists(cur, schema)

    # Running

    def run[T](
        self,
        sql: str,
        schema: str,
        *,
        write: Callable[[pa.RecordBatchReader, list[ResultColumn]], T],
        on_cursor: Callable[[Callable[[], None]], None] = lambda interrupt: None,
    ) -> T:
        """Run one read-only statement with the notebook's schema first on the search path.

        `write` stores the rows. `on_cursor` gets a function that interrupts the query.
        """
        check_read_only(sql, in_cell=True)
        with self.engine.db.read() as cur:
            on_cursor(lambda: _interrupt(cur))
            try:
                if _schema_exists(cur, schema):
                    cur.execute(f"SET search_path = {sql_str(schema + ',main')}")
                relation = cur.sql(sql)
                columns = [
                    ResultColumn(name=n, type=str(t))
                    for n, t in zip(relation.columns, relation.types, strict=True)
                ]
                return write(relation.to_arrow_reader(BATCH_ROWS), columns)
            except (duckdb.Error, pa.ArrowException) as exc:
                raise self.error(exc) from None

    def run_to_cache(
        self,
        sql: str,
        schema: str,
        cache: OutputCache,
        key: str,
        *,
        check: Callable[[], None] = lambda: None,
        on_cursor: Callable[[Callable[[], None]], None] = lambda interrupt: None,
    ) -> OutputTable:
        return self.run(
            sql,
            schema,
            write=lambda reader, columns: cache.write_table(key, reader, columns, check),
            on_cursor=on_cursor,
        )

    def error(self, exc: BaseException) -> StelleError:
        """A DuckDB error as the cell shows it."""
        if isinstance(exc, duckdb.InterruptException):
            return StelleError("query_cancelled", "The cell was cancelled.")
        missing = _MISSING_TABLE.search(str(exc))
        if missing:
            name = missing[1].strip("\"'!")
            return StelleError(
                "query_failed",
                f"There's no cell or table called `{name}`. Check the name against this "
                "notebook's cell ids and the tables in Sources. SQL cells can't read Python "
                "cells.",
            )
        return self.engine.query_error(exc)


def _not_a_query(name: str) -> StelleError:
    return StelleError(
        "query_failed",
        f"`{name}` isn't a SELECT, so other cells can't read it. Read a cell that selects "
        "rows instead.",
    )


def _views(con: duckdb.DuckDBPyConnection, schema: str) -> dict[str, str | None]:
    rows = con.execute(
        "SELECT lower(view_name), comment FROM duckdb_views() "
        "WHERE database_name = current_database() AND lower(schema_name) = lower(?) "
        "AND NOT internal AND NOT temporary",
        [schema],
    ).fetchall()
    return {str(name): (None if comment is None else str(comment)) for name, comment in rows}


def _schema_exists(con: duckdb.DuckDBPyConnection, schema: str) -> bool:
    row = con.execute(
        "SELECT 1 FROM duckdb_schemas() "
        "WHERE database_name = current_database() AND lower(schema_name) = lower(?)",
        [schema],
    ).fetchone()
    return row is not None


def _interrupt(cur: duckdb.DuckDBPyConnection) -> None:
    try:
        cur.interrupt()
    except duckdb.Error:
        log.debug("couldn't interrupt a cell's query", exc_info=True)
