"""The first read-only guard: parse the statement and accept only reads.

sqlglot parses the SQL in the DuckDB dialect. One statement is allowed, and
it has to be `SELECT`, `WITH ... SELECT`, `VALUES`, a set operation of those,
`DESCRIBE`, `SUMMARIZE`, `EXPLAIN` or `SHOW`. The second guard is the
read-only DuckDB instance the query runs in (see `database.py`).
"""

import logging
import re

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError

from stelle.core.errors import StelleError

# sqlglot warns each time it parses EXPLAIN or SHOW as a generic command. That's
# expected here, so keep it out of the server log.
logging.getLogger("sqlglot").setLevel(logging.ERROR)

# Functions that change state or run SQL hidden in a string, where the parse
# tree can't see it.
_DENIED_FUNCTIONS = frozenset(
    {
        "checkpoint",
        "force_checkpoint",
        "copy_database",
        "import_database",
        "json_execute_serialized_sql",
        "query",
        "query_table",
        "write_log",
        "truncate_duckdb_logs",
        "create_external_resource",
        "destroy_external_resource",
        "register_external_resource",
        "register_external_resource_type",
        "deregister_external_resource",
        "add_grammar_extension",
        "remove_grammar_extension",
        "add_parquet_key",
        "set_variable",
        "setseed",
        # Attach credentials live in DuckDB secrets. DuckDB redacts them, but there's
        # no reason for a query to list them at all.
        "duckdb_secrets",
        "which_secret",
        # SQL in a string, run by the remote database itself. Its read-only
        # transaction doesn't stop server-side functions that read files or write elsewhere.
        "postgres_query",
        "postgres_execute",
        "mysql_query",
        "mysql_execute",
        "sqlite_query",
    }
)
_DENIED_PREFIXES = ("enable_", "disable_")

_WRITE_NODES: tuple[type[exp.Expr], ...] = (
    exp.Insert,
    exp.Update,
    exp.Delete,
    exp.Merge,
    exp.Create,
    exp.Drop,
    exp.Alter,
    exp.Copy,
    exp.Attach,
    exp.Detach,
    exp.Install,
    exp.Set,
    exp.Pragma,
    exp.Command,
    exp.Into,
    exp.TruncateTable,
    exp.Use,
)

_EXPLAIN = re.compile(
    r"^\s*EXPLAIN\s+(?:ANALY[SZ]E\s+)?(?:\((?P<opts>[^()]*)\)\s*)?(?P<rest>.+)$",
    re.IGNORECASE | re.DOTALL,
)
_SHOW_ARGS = re.compile(
    r"^\s*(?:ALL\s+TABLES|TABLES|DATABASES|[A-Za-z_][\w$]*(?:\.[A-Za-z_][\w$]*){0,2}"
    r'|"[^"]+"(?:\."[^"]+"){0,2})\s*;?\s*$',
    re.IGNORECASE,
)


def not_read_only(reason: str) -> StelleError:
    return StelleError(
        "query_not_read_only",
        f"data_query only runs statements that read data, and {reason}. "
        "To save a result as a table, use data_create_table.",
    )


_ONE_STATEMENT = "data_query runs one statement per call"
_CELL_WORDING = (
    ("data_query only runs statements", "SQL cells only run statements"),
    (_ONE_STATEMENT, "A SQL cell holds one statement"),
    ("Send them one at a time.", "Put each in its own cell."),
)


def check_read_only(sql: str, *, in_cell: bool = False) -> None:
    """Raise `query_not_read_only` unless `sql` is one read-only statement.

    With `in_cell` the message talks about notebook cells instead of data_query.
    """
    try:
        statement = _single_statement(sql)
        _check_statement(statement)
    except StelleError as exc:
        if not in_cell:
            raise
        message = exc.message
        for said, instead in _CELL_WORDING:
            message = message.replace(said, instead)
        raise StelleError(exc.code, message) from None


def statement_kind(sql: str) -> str:
    """A short name for the kind of statement, for history and messages."""
    try:
        statement = _single_statement(sql)
    except StelleError:
        return "unknown"
    if isinstance(statement, exp.Command):
        return str(statement.this).lower()
    return statement.key


def _single_statement(sql: str) -> exp.Expr:
    try:
        parsed = sqlglot.parse(sql, read="duckdb")
    except ParseError as exc:
        first = exc.errors[0]["description"] if exc.errors else str(exc)
        raise not_read_only(f"Stelle couldn't parse this statement to check it ({first})") from None
    statements = [s for s in parsed if s is not None]
    if not statements:
        raise not_read_only("there's no statement in it")
    if len(statements) > 1:
        raise StelleError(
            "query_not_read_only",
            f"{_ONE_STATEMENT}, and this has {len(statements)}. Send them one at a time.",
        )
    return statements[0]


def _check_statement(statement: exp.Expr) -> None:
    if isinstance(statement, exp.Command):
        _check_command(statement)
        return
    if isinstance(statement, exp.Show):
        return
    if isinstance(statement, exp.Describe | exp.Summarize):
        inner = statement.this
        if not isinstance(inner, exp.Table):
            _check_query(inner)
        else:
            _check_tree(inner)
        return
    _check_query(statement)


def _check_query(node: exp.Expr | None) -> None:
    if node is None:
        raise not_read_only("the statement is incomplete")
    if isinstance(node, exp.Subquery):
        _check_query(node.this)
        return
    if not isinstance(node, exp.Select | exp.SetOperation | exp.Values):
        raise not_read_only(f"this is a {node.key.upper()} statement")
    _check_tree(node)


def _check_tree(node: exp.Expr) -> None:
    for child in node.walk():
        if isinstance(child, _WRITE_NODES):
            raise not_read_only(f"it contains {child.key.upper()}")
        name = _function_name(child)
        if name is not None and (name in _DENIED_FUNCTIONS or name.startswith(_DENIED_PREFIXES)):
            raise not_read_only(f"it calls {name}(), which can change state")


def _function_name(node: exp.Expr) -> str | None:
    if isinstance(node, exp.Anonymous):
        return str(node.name).lower()
    if isinstance(node, exp.Func):
        return node.sql_name().lower()
    return None


def _check_command(command: exp.Command) -> None:
    keyword = str(command.this).upper()
    text = command.sql(dialect="duckdb")
    if keyword == "EXPLAIN":
        match = _EXPLAIN.match(text)
        if match is None:
            raise not_read_only("Stelle couldn't read the statement after EXPLAIN")
        check_read_only(match.group("rest"))
        return
    if keyword == "SHOW":
        rest = text[len("SHOW") :]
        if _SHOW_ARGS.match(rest):
            return
        raise not_read_only("this SHOW form isn't one Stelle can check")
    raise not_read_only(f"this is a {keyword} statement")
