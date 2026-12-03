"""Break a SQL statement into its parts, each tied to its place in the SQL.

`explain_sql` parses with sqlglot in DuckDB's dialect and never runs anything.
It returns the statement type, the CTEs, the tables and columns read, joins,
filters, grouping, aggregates, window functions, ordering, limits, set
operations, subqueries and output columns. Every item carries its character
span in the original SQL and a sentence from a template.

Positions: sqlglot records positions on identifiers and literals only. Stelle
parses with a subclass of DuckDB's parser that also records, for every node a
`_parse_*` method returns, the tokens that method consumed. A node's span is
then the union of what it consumed and its children's spans, trimmed of
wrapping parentheses and widened until its brackets balance.

Names are resolved by qualifying a copy of the tree against the workspace
catalog. Original nodes keep an id in their metadata through the copy, so
items read their text and position from the original and their meaning from
the qualified copy.
"""

import bisect
import functools
import re
import threading
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass, field
from typing import Any, cast

from sqlglot import exp
from sqlglot.dialects.duckdb import DuckDB
from sqlglot.errors import ParseError, SqlglotError, TokenError
from sqlglot.lineage import to_node  # pyright: ignore[reportUnknownVariableType]
from sqlglot.optimizer.qualify import qualify
from sqlglot.optimizer.scope import Scope, build_scope
from sqlglot.parsers.duckdb import DuckDBParser
from sqlglot.schema import MappingSchema
from sqlglot.tokenizer_core import Token, TokenType

from stelle.core.errors import StelleError
from stelle.data.catalog import Catalog, CatalogTable
from stelle.data.models import (
    AggregateItem,
    ColumnRead,
    CTEItem,
    ExplainOut,
    ExplainProblem,
    FilterItem,
    GroupItem,
    JoinItem,
    JoinKey,
    LimitItem,
    OrderItem,
    OutputItem,
    QueryExplain,
    SetOperationItem,
    Span,
    StatementExplain,
    SubqueryItem,
    TableRead,
    WindowItem,
)

_RAW = "stelle_raw"
"""Inclusive character range a parse method consumed for the node."""

_SPAN = "stelle_span"
"""The node's final half-open span in the original SQL."""

_NID = "stelle_nid"
"""The node's id in the original tree, kept by copies."""

_SENTENCE_CHARS = 60

# Limits


@dataclass(frozen=True)
class ExplainLimits:
    """How big a statement explain takes and how long it may run. From `[data]` settings."""

    max_chars: int = 100_000
    max_depth: int = 500
    max_items: int = 10_000
    timeout_seconds: float = 10.0


class _OutOfTime(Exception):
    """Raised inside explain's own loops once the deadline has passed."""


_local = threading.local()


def _check_time() -> None:
    deadline = cast(float | None, getattr(_local, "deadline", None))
    if deadline is not None and time.monotonic() > deadline:
        raise _OutOfTime


def _too_complex(reason: str) -> StelleError:
    return StelleError(
        "explain_too_complex",
        f"This statement is too complex to explain: {reason}. "
        "Explain a smaller part of it, such as one CTE or subquery.",
    )


def _tree_size(root: exp.Expr) -> tuple[int, int]:
    """Node count and depth of a tree, walked without recursion."""
    count = depth = 0
    stack: list[tuple[exp.Expr, int]] = [(root, 1)]
    while stack:
        node, level = stack.pop()
        count += 1
        depth = max(depth, level)
        stack.extend((child, level + 1) for child in node.iter_expressions())
    return count, depth


_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="stelle-explain")
"""Explains run here so a caller can stop waiting. Two at a time; more wait their turn."""


def explain_within_limits(sql: str, catalog: Catalog | None, limits: ExplainLimits) -> ExplainOut:
    """`explain_sql` with input limits and a time limit.

    Over a limit, raises `explain_too_complex`. The work runs on a worker thread,
    so the caller stops waiting at the time limit. Explain checks the same deadline
    in its own loops and stops soon after; sqlglot's qualify step can't be
    interrupted, which is what the input limits are for.
    """
    if len(sql) > limits.max_chars:
        raise _too_complex(
            f"it is {len(sql):,} characters long and the limit is {limits.max_chars:,}"
        )
    deadline = time.monotonic() + limits.timeout_seconds
    future = _pool.submit(_explain_until, sql, catalog, limits, deadline)
    try:
        return future.result(timeout=limits.timeout_seconds)
    except FutureTimeout:
        raise _time_up(limits) from None


def _time_up(limits: ExplainLimits) -> StelleError:
    return _too_complex(f"it took longer than {limits.timeout_seconds:g} seconds")


def _explain_until(
    sql: str, catalog: Catalog | None, limits: ExplainLimits, deadline: float
) -> ExplainOut:
    _local.deadline = deadline
    try:
        return explain_sql(sql, catalog, limits)
    except _OutOfTime:
        raise _time_up(limits) from None
    finally:
        _local.deadline = None


# Parsing with positions


def _recording(method: Callable[..., Any]) -> Callable[..., Any]:
    @functools.wraps(method)
    def wrapper(self: DuckDBParser, *args: Any, **kwargs: Any) -> Any:
        _check_time()
        start = self._index  # pyright: ignore[reportPrivateUsage]
        result = method(self, *args, **kwargs)
        end = self._index  # pyright: ignore[reportPrivateUsage]
        tokens = self._tokens  # pyright: ignore[reportPrivateUsage]
        if isinstance(result, exp.Expr) and end > start and start < len(tokens):
            new = (tokens[start].start, tokens[end - 1].end)
            old = cast(tuple[int, int] | None, result.meta.get(_RAW))
            result.meta[_RAW] = new if old is None else (min(old[0], new[0]), max(old[1], new[1]))
        return result

    return wrapper


def _span_parser() -> type[DuckDBParser]:
    methods = {
        name: _recording(getattr(DuckDBParser, name))
        for name in dir(DuckDBParser)
        if name.startswith("_parse") and callable(getattr(DuckDBParser, name))
    }
    return cast(type[DuckDBParser], type("StelleSpanParser", (DuckDBParser,), methods))


_SpanParser = _span_parser()

_OPENERS = {TokenType.L_PAREN: TokenType.R_PAREN, TokenType.L_BRACKET: TokenType.R_BRACKET}
_OPENERS[TokenType.L_BRACE] = TokenType.R_BRACE
_CLOSERS = {v: k for k, v in _OPENERS.items()}


class _Tokens:
    def __init__(self, tokens: list[Token]) -> None:
        self.tokens = sorted(tokens, key=lambda t: t.start)
        self.starts = [t.start for t in self.tokens]

    def index_at(self, offset: int) -> int:
        """Index of the token that starts at or before `offset`."""
        return max(bisect.bisect_right(self.starts, offset) - 1, 0)

    def between(self, start: int, end: int) -> list[Token]:
        lo = bisect.bisect_left(self.starts, start)
        hi = bisect.bisect_left(self.starts, end)
        return self.tokens[lo:hi]


def _finalize_spans(root: exp.Expr, tokens: _Tokens) -> None:
    """Give every node a half-open span: its own range plus its children's, balanced."""
    for node in _post_order(root):
        lo: int | None = None
        hi: int | None = None
        raw = cast(tuple[int, int] | None, node.meta.get(_RAW))
        if raw is not None:
            lo, hi = raw[0], raw[1] + 1
        if "start" in node.meta and "end" in node.meta:
            s, e = int(node.meta["start"]), int(node.meta["end"]) + 1
            lo, hi = (s, e) if lo is None or hi is None else (min(lo, s), max(hi, e))
        for child in node.iter_expressions():
            span = _span(child)
            if span is None:
                continue
            lo, hi = span if lo is None or hi is None else (min(lo, span[0]), max(hi, span[1]))
        if lo is None or hi is None:
            continue
        if not isinstance(node, exp.Paren | exp.Subquery | exp.Tuple):
            lo, hi = _unwrap(tokens, lo, hi)
        node.meta[_SPAN] = _balance(tokens, lo, hi)


def _post_order(root: exp.Expr) -> Iterator[exp.Expr]:
    stack: list[tuple[exp.Expr, bool]] = [(root, False)]
    while stack:
        node, seen = stack.pop()
        if seen:
            yield node
            continue
        stack.append((node, True))
        for child in node.iter_expressions():
            stack.append((child, False))


def _unwrap(tokens: _Tokens, lo: int, hi: int) -> tuple[int, int]:
    """Drop parentheses that wrap the whole span, as in `(SELECT ...)` for a query."""
    while True:
        inside = tokens.between(lo, hi)
        if len(inside) < 2 or inside[0].token_type != TokenType.L_PAREN:
            return lo, hi
        if inside[-1].token_type != TokenType.R_PAREN or _match(inside, 0) != len(inside) - 1:
            return lo, hi
        lo, hi = inside[1].start, inside[-2].end + 1


def _match(tokens: list[Token], index: int) -> int | None:
    depth = 0
    for i in range(index, len(tokens)):
        kind = tokens[i].token_type
        if kind in _OPENERS:
            depth += 1
        elif kind in _CLOSERS:
            depth -= 1
            if depth == 0:
                return i
    return None


def _balance(tokens: _Tokens, lo: int, hi: int) -> tuple[int, int]:
    """Widen the span until every bracket in it is closed, as in `count(*` to `count(*)`."""
    for _ in range(50):
        inside = tokens.between(lo, hi)
        depth = 0
        lowest = 0
        for token in inside:
            if token.token_type in _OPENERS:
                depth += 1
            elif token.token_type in _CLOSERS:
                depth -= 1
                lowest = min(lowest, depth)
        if depth == lowest == 0:
            return lo, hi
        if lowest < 0:
            i = tokens.index_at(lo) - 1
            if i < 0 or tokens.tokens[i].start >= lo:
                return lo, hi
            lo = tokens.tokens[i].start
        elif depth > 0:
            i = tokens.index_at(hi - 1) + 1
            if i >= len(tokens.tokens):
                return lo, hi
            hi = tokens.tokens[i].end + 1
    return lo, hi


def _span(node: exp.Expr | None) -> tuple[int, int] | None:
    if node is None:
        return None
    return cast(tuple[int, int] | None, node.meta.get(_SPAN))


# Entry point


def explain_sql(
    sql: str, catalog: Catalog | None = None, limits: ExplainLimits | None = None
) -> ExplainOut:
    """Explain the first statement in `sql`. Nothing is run.

    With `limits`, a statement whose syntax tree is too deep or too big raises
    `explain_too_complex` before any work on it. Nesting deep enough to hit
    Python's recursion limit raises it with or without limits.
    """
    dialect = DuckDB()
    try:
        raw_tokens = dialect.tokenize(sql)
        statements = [s for s in _SpanParser(dialect=dialect).parse(raw_tokens, sql) if s]
    except ParseError as exc:
        return ExplainOut(ok=False, error=_parse_problem(sql, exc))
    except TokenError as exc:
        return ExplainOut(ok=False, error=ExplainProblem(message=_first_line(exc)))
    except RecursionError:
        raise _too_complex("its brackets or function calls are nested too deeply") from None
    if not statements:
        return ExplainOut(
            ok=False, error=ExplainProblem(message="There's no statement to explain.")
        )
    if limits is not None:
        items = depth = 0
        for statement in statements:
            count, levels = _tree_size(statement)
            items += count
            depth = max(depth, levels)
        if depth > limits.max_depth:
            raise _too_complex(
                f"its syntax tree is {depth:,} levels deep and the limit is {limits.max_depth:,}"
            )
        if items > limits.max_items:
            raise _too_complex(f"it has {items:,} parts and the limit is {limits.max_items:,}")
    explainer = _Explainer(sql, _Tokens(raw_tokens), catalog)
    try:
        out = explainer.statement(statements[0])
    except RecursionError:
        raise _too_complex("it is nested too deeply") from None
    if len(statements) > 1:
        explainer.warn(
            f"Only the first of {len(statements)} statements is explained. "
            "Explain the others one at a time."
        )
    return ExplainOut(ok=True, statement=out, warnings=explainer.warnings)


def _parse_problem(sql: str, exc: ParseError) -> ExplainProblem:
    if not exc.errors:
        return ExplainProblem(message=_first_line(exc))
    first = exc.errors[0]
    line = cast(int | None, first.get("line"))
    col = cast(int | None, first.get("col"))
    message = str(first.get("description") or _first_line(exc))
    start = end = None
    if line is not None and col is not None:
        lines = sql.split("\n")
        offset = sum(len(text) + 1 for text in lines[: line - 1]) + col
        highlight = str(first.get("highlight") or "")
        end = min(offset, len(sql))
        start = max(end - len(highlight), 0) if highlight else max(end - 1, 0)
    message = re.sub(r"<class '[\w.]*?(\w+)'>", r"\1", message).rstrip(".")
    where = f" at line {line}, column {col}" if line is not None and col is not None else ""
    return ExplainProblem(
        message=f"The SQL doesn't parse{where}: {message}.",
        start=start,
        end=end,
        line=line,
        column=col,
    )


def _first_line(exc: BaseException) -> str:
    lines = str(exc).strip().splitlines()
    return lines[0] if lines else type(exc).__name__


# Text helpers


def _squash(text: str, limit: int = _SENTENCE_CHARS) -> str:
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _code(text: str) -> str:
    return f"`{_squash(text)}`"


def _names(items: list[str]) -> str:
    quoted = [_code(i) for i in items]
    if len(quoted) <= 1:
        return "".join(quoted)
    return ", ".join(quoted[:-1]) + " and " + quoted[-1]


def _phrases(parts: list[str]) -> str:
    if len(parts) <= 1:
        return "".join(parts)
    return ", ".join(parts[:-1]) + " and " + parts[-1]


def _plural(n: int, word: str, plural: str | None = None) -> str:
    return f"{n} {word if n == 1 else (plural or word + 's')}"


@dataclass
class _Resolved:
    """The qualified copy of a statement and what sqlglot worked out from it."""

    tree: exp.Expr | None = None
    by_nid: dict[int, exp.Expr] = field(default_factory=dict[int, exp.Expr])
    scopes: dict[int, Scope] = field(default_factory=dict[int, Scope])
    schema: MappingSchema | None = None


class _Explainer:
    def __init__(self, sql: str, tokens: _Tokens, catalog: Catalog | None) -> None:
        self.sql = sql
        self.tokens = tokens
        self.catalog = catalog
        self.warnings: list[ExplainProblem] = []
        self.resolved = _Resolved()
        self.cte_names: set[str] = set()

    # Problems

    def warn(self, message: str, node: exp.Expr | None = None) -> None:
        span = _span(node)
        problem = ExplainProblem(
            message=message,
            start=span[0] if span else None,
            end=span[1] if span else None,
        )
        if problem not in self.warnings:
            self.warnings.append(problem)

    # Text of nodes

    def text(self, node: exp.Expr | None) -> str:
        if node is None:
            return ""
        span = _span(node)
        if span is not None:
            return self.sql[span[0] : span[1]]
        return node.sql(dialect="duckdb")

    def item(self, node: exp.Expr) -> dict[str, Any]:
        _check_time()
        span = _span(node) or (0, 0)
        return {"start": span[0], "end": span[1], "text": self.sql[span[0] : span[1]]}

    def operand(self, node: exp.Expr) -> str:
        if isinstance(node, exp.Literal):
            return _squash(self.text(node))
        if isinstance(node, exp.Null):
            return "null"
        if isinstance(node, exp.Boolean):
            return "true" if node.this else "false"
        return _code(self.text(node))

    # Statements

    def statement(self, root: exp.Expr) -> StatementExplain:
        _finalize_spans(root, self.tokens)
        for nid, node in enumerate(root.walk()):
            node.meta[_NID] = nid
        self.cte_names = {cte.alias_or_name.lower() for cte in root.find_all(exp.CTE)}
        span = _span(root) or (0, len(self.sql))
        base: dict[str, Any] = {"start": span[0], "end": span[1]}

        query = root.this if isinstance(root, exp.Subquery) else root
        if isinstance(query, exp.Query):
            self.resolve(query)
            explained = self.query(query)
            return StatementExplain(
                type="select", sentence=explained.sentence, query=explained, **base
            )
        self.check_tables(root)
        if isinstance(root, exp.Insert):
            return self.insert(root, base)
        if isinstance(root, exp.Create):
            return self.create(root, base)
        if isinstance(root, exp.Drop):
            return self.drop(root, base)
        if isinstance(root, exp.Update | exp.Delete):
            return self.change(root, base)
        if isinstance(root, exp.Describe | exp.Summarize):
            target = self.text(root.this)
            verb = (
                "Lists the columns and types of"
                if isinstance(root, exp.Describe)
                else ("Summarises every column of")
            )
            inner = root.this if isinstance(root.this, exp.Query) else None
            if inner is not None:
                self.resolve(inner)
            return StatementExplain(
                type=root.key,
                sentence=f"{verb} {_code(target)}.",
                target=None if inner is not None else target,
                query=self.query(inner) if inner is not None else None,
                **base,
            )
        name = str(root.this).upper() if isinstance(root, exp.Command) else root.key.upper()
        inner = _first_query(root)
        if inner is not None:
            self.resolve(inner)
        return StatementExplain(
            type=name.lower(),
            sentence=f"A {name} statement. Stelle doesn't break down {name} statements, "
            "only the queries inside them.",
            query=self.query(inner) if inner is not None else None,
            **base,
        )

    def insert(self, root: exp.Insert, base: dict[str, Any]) -> StatementExplain:
        target = root.this.this if isinstance(root.this, exp.Schema) else root.this
        name = self.text(target)
        inner = root.expression
        if isinstance(inner, exp.Values):
            rows = len(inner.expressions)
            sentence = f"Adds {_plural(rows, 'row')} of values to {_code(name)}."
        else:
            sentence = f"Adds the rows the query returns to {_code(name)}."
        query = None
        if isinstance(inner, exp.Query):
            self.resolve(inner)
            query = self.query(inner)
        return StatementExplain(type="insert", sentence=sentence, target=name, query=query, **base)

    def create(self, root: exp.Create, base: dict[str, Any]) -> StatementExplain:
        kind = str(root.args.get("kind") or "object").lower()
        target_node = root.this.this if isinstance(root.this, exp.Schema) else root.this
        name = self.text(target_node)
        verb = "Creates or replaces" if root.args.get("replace") else "Creates"
        sentence = f"{verb} the {kind} {_code(name)}"
        if root.args.get("exists"):
            sentence += " unless it already exists"
        inner = root.expression if isinstance(root.expression, exp.Query) else None
        if inner is not None:
            sentence += " from the query that follows"
        elif isinstance(root.this, exp.Schema):
            columns = [c for c in root.this.expressions if isinstance(c, exp.ColumnDef)]
            sentence += f" with {_plural(len(columns), 'column')}"
        query = None
        if inner is not None:
            self.resolve(inner)
            query = self.query(inner)
        return StatementExplain(
            type=f"create_{kind}", sentence=sentence + ".", target=name, query=query, **base
        )

    def drop(self, root: exp.Drop, base: dict[str, Any]) -> StatementExplain:
        kind = str(root.args.get("kind") or "object").lower()
        tables = cast(list[exp.Expr], root.args.get("tables") or [root.this])
        names = [self.text(t) for t in tables]
        what = f"the {kind} {_names(names)}" if len(names) <= 1 else f"the {kind}s {_names(names)}"
        sentence = f"Drops {what}"
        if root.args.get("exists"):
            sentence += " if it exists" if len(names) <= 1 else " if they exist"
        if root.args.get("cascade"):
            sentence += ", and everything that depends on it"
        sentence += "."
        if kind == "table":
            sentence += (
                " The data in it is gone for good."
                if len(names) <= 1
                else (" The data in them is gone for good.")
            )
        return StatementExplain(
            type="drop", sentence=sentence, target=", ".join(names) or None, **base
        )

    def change(self, root: exp.Update | exp.Delete, base: dict[str, Any]) -> StatementExplain:
        target = root.this
        name = self.text(target)
        where = root.args.get("where")
        verb = "Changes rows" if isinstance(root, exp.Update) else "Deletes rows"
        filters = self.filters(where, "where", verb) if isinstance(where, exp.Where) else []
        if isinstance(root, exp.Update):
            columns = [self.text(e.this) for e in root.expressions if isinstance(e, exp.EQ)]
            sentence = f"Changes {_names(columns)} in {_code(name)}"
        else:
            sentence = f"Deletes rows from {_code(name)}"
        sentence += (
            f" where {self.condition(where.this)}."
            if isinstance(where, exp.Where)
            else (", in every row." if isinstance(root, exp.Update) else ": every row.")
        )
        span = _span(root) or (0, len(self.sql))
        tables = [self.table_read(target, None)] if isinstance(target, exp.Table) else []
        for table in tables:
            table.sentence = (
                verb
                + (" in " if verb.startswith("Changes") else " from ")
                + (table.sentence.removeprefix("Reads "))
            )
        query = QueryExplain(
            kind=root.key,
            start=span[0],
            end=span[1],
            sentence=sentence,
            tables=tables,
            filters=filters,
            subqueries=self.subqueries_in(root, None),
        )
        return StatementExplain(type=root.key, sentence=sentence, target=name, query=query, **base)

    def check_tables(self, root: exp.Expr) -> None:
        """Warn about tables a non-query statement reads or changes that don't exist."""
        if self.catalog is None:
            return
        skip: set[int] = set()
        if isinstance(root, exp.Create):
            target = root.this.this if isinstance(root.this, exp.Schema) else root.this
            if target is not None:
                skip.add(id(target))
        for table in root.find_all(exp.Table):
            if id(table) in skip or not isinstance(table.this, exp.Identifier):
                continue
            if table.name.lower() in self.cte_names and not table.db:
                continue
            if self.catalog.find(table.name, table.db or None, table.catalog or None) is None:
                self.warn(f"There's no table or view called {_code(self.text(table))}.", table)

    # Resolving names

    def resolve(self, query: exp.Expr) -> None:
        """Qualify a copy of the query against the catalog and build its scopes."""
        schema_dict = self.catalog.sqlglot_schema() if self.catalog else {}
        try:
            schema = MappingSchema(schema_dict, dialect="duckdb")
        except SqlglotError:
            schema = MappingSchema({}, dialect="duckdb")
        options: dict[str, Any] = {
            "dialect": "duckdb",
            "schema": schema,
            "validate_qualify_columns": False,
            "allow_partial_qualification": True,
            "quote_identifiers": False,
            "identify": False,
        }
        if self.catalog is not None:
            options["catalog"] = self.catalog.default_database
            options["db"] = "main"
        tree: exp.Expr | None = None
        for expand in (True, False):
            try:
                tree = qualify(query.copy(), expand_stars=expand, **options)
                break
            except (SqlglotError, KeyError, ValueError, TypeError) as exc:
                if not expand:
                    self.warn(
                        "Stelle couldn't work out which table every column comes from "
                        f"({_first_line(exc)}), so some details are missing."
                    )
        if tree is None:
            tree = query.copy()
        try:
            root_scope = build_scope(tree)
        except (SqlglotError, KeyError, ValueError, TypeError):
            root_scope = None
        scopes: dict[int, Scope] = {}
        if root_scope is not None:
            for scope in root_scope.traverse():
                scopes[id(scope.expression)] = scope
        by_nid = {cast(int, n.meta[_NID]): n for n in tree.walk() if _NID in n.meta}
        self.resolved = _Resolved(tree=tree, by_nid=by_nid, scopes=scopes, schema=schema)
        if root_scope is not None:
            self.check_columns(root_scope)

    def qualified(self, node: exp.Expr | None) -> exp.Expr | None:
        if node is None or _NID not in node.meta:
            return None
        return self.resolved.by_nid.get(cast(int, node.meta[_NID]))

    def scope_of(self, node: exp.Expr) -> Scope | None:
        q = self.qualified(node)
        if q is None:
            return None
        scope = self.resolved.scopes.get(id(q))
        if scope is None and isinstance(q, exp.Subquery):
            scope = self.resolved.scopes.get(id(q.this))
        return scope

    def catalog_table(self, table: exp.Table) -> CatalogTable | None:
        if self.catalog is None or not isinstance(table.this, exp.Identifier):
            return None
        return self.catalog.find(table.name, table.db or None, table.catalog or None)

    def check_columns(self, root: Scope) -> None:
        if self.catalog is None:
            return
        for scope in root.traverse():
            unknown_sources = any(
                isinstance(s, exp.Table) and self._unknown_table(s) for s in scope.sources.values()
            )
            outputs = {
                s.alias_or_name.lower()
                for s in cast(exp.Query, scope.expression).selects
                if isinstance(scope.expression, exp.Query)
            }
            lambdas = {
                str(p.name).lower()
                for lam in scope.expression.find_all(exp.Lambda)
                for p in lam.expressions
            }
            for column in scope.columns:
                name = column.name
                if not name or name == "*" or name.lower() in lambdas:
                    continue
                if column.table:
                    source = scope.sources.get(column.table)
                    if isinstance(source, exp.Table):
                        table = self.catalog_table(source)
                        if table is not None and not table.has_column(name):
                            self.warn(
                                f"{_code(table.sql_name)} has no column {_code(name)}.", column
                            )
                    elif isinstance(source, Scope) and isinstance(source.expression, exp.Query):
                        selects = source.expression.selects
                        names = {s.alias_or_name.lower() for s in selects}
                        if "*" not in names and name.lower() not in names:
                            self.warn(f"{_code(column.table)} has no column {_code(name)}.", column)
                    elif (
                        source is None
                        and not _outer_source(scope, column.table)
                        and not _is_struct_access(column, scope)
                    ):
                        self.warn(
                            f"{_code(self.text(column))} refers to {_code(column.table)}, "
                            "which isn't a table in this query.",
                            column,
                        )
                elif not unknown_sources and scope.sources and name.lower() not in outputs:
                    self.warn(
                        f"Stelle couldn't find a column {_code(name)} in the tables this "
                        "query reads.",
                        column,
                    )

    def _unknown_table(self, table: exp.Table) -> bool:
        if not isinstance(table.this, exp.Identifier):
            return False
        if table.name.lower() in self.cte_names and not table.db:
            return False
        return self.catalog_table(table) is None

    # Queries

    def query(self, node: exp.Expr) -> QueryExplain:
        if isinstance(node, exp.Subquery):
            return self.query(node.this)
        if isinstance(node, exp.SetOperation):
            return self.set_operation(node)
        if isinstance(node, exp.Select):
            return self.select(node)
        span = _span(node) or (0, 0)
        if isinstance(node, exp.Values):
            rows = len(node.expressions)
            return QueryExplain(
                kind="values",
                start=span[0],
                end=span[1],
                sentence=f"Lists {_plural(rows, 'row')} of values written in the SQL.",
            )
        return QueryExplain(
            kind=node.key,
            start=span[0],
            end=span[1],
            sentence=f"A {node.key.upper()} query. Stelle doesn't break these down.",
        )

    def select(self, select: exp.Select) -> QueryExplain:
        scope = self.scope_of(select)
        span = _span(select) or (0, 0)
        ctes = self.ctes(select)
        sources = self.sources(select)
        tables = [self.table_read(s, scope) for s in sources if isinstance(s, exp.Table)]
        joins = self.joins(select, sources)
        where = select.args.get("where")
        having = select.args.get("having")
        qualify_ = select.args.get("qualify")
        filters = (
            self.filters(where, "where")
            + self.filters(having, "having")
            + self.filters(qualify_, "qualify")
        )
        grouped = select.args.get("group") is not None
        group_by = self.group_by(select)
        aggregates = self.aggregates(select, grouped)
        windows = self.windows(select)
        order_by = self.order_by(select.args.get("order"))
        limit, offset = self.limits(select)
        subqueries = self.subqueries_in(select, scope)
        outputs = self.outputs(select, grouped, scope)
        distinct = select.args.get("distinct") is not None
        explained = QueryExplain(
            kind="select",
            start=span[0],
            end=span[1],
            sentence="",
            distinct=distinct,
            ctes=ctes,
            tables=tables,
            columns=self.columns_read(select, scope, tables),
            joins=joins,
            filters=filters,
            group_by=group_by,
            aggregates=aggregates,
            windows=windows,
            order_by=order_by,
            limit=limit,
            offset=offset,
            subqueries=subqueries,
            outputs=outputs,
        )
        explained.sentence = self.summary(explained, sources)
        return explained

    def summary(self, q: QueryExplain, sources: list[exp.Expr] | None = None) -> str:
        parts: list[str] = []
        if q.ctes:
            parts.append(f"defines {_plural(len(q.ctes), 'named query', 'named queries')}")
        names = [self.source_title(s) for s in (sources or [])]
        if len(names) == 1:
            parts.append(f"reads {_code(names[0])}")
        elif 1 < len(names) <= 3:
            parts.append(f"reads {_names(names)}")
        elif names:
            parts.append(f"reads {len(names)} tables")
        if q.joins:
            parts.append("joins them")
        where = sum(1 for f in q.filters if f.clause == "where")
        if where:
            parts.append(f"keeps rows that pass {_plural(where, 'filter')}")
        if q.group_by:
            parts.append("groups them")
        elif q.aggregates:
            parts.append("aggregates all rows into one")
        having = sum(1 for f in q.filters if f.clause == "having")
        if having:
            parts.append(f"keeps groups that pass {_plural(having, 'filter')}")
        if q.windows:
            parts.append(f"computes {_plural(len(q.windows), 'window function')}")
        if any(f.clause == "qualify" for f in q.filters):
            parts.append("filters on window results")
        if q.distinct:
            parts.append("removes duplicate rows")
        if q.order_by:
            parts.append("sorts the result")
        if q.offset is not None:
            parts.append(f"skips the first {q.offset.value}")
        if q.limit is not None:
            parts.append(f"keeps at most {q.limit.value}")
        if q.outputs:
            returns = f"returns {_plural(len(q.outputs), 'column')}"
            if not names and q.kind == "select":
                returns += " without reading a table"
            parts.append(returns)
        text = _phrases(parts) or "returns nothing"
        return text[0].upper() + text[1:] + "."

    # FROM and JOIN

    def sources(self, select: exp.Select) -> list[exp.Expr]:
        out: list[exp.Expr] = []
        from_ = select.args.get("from_")
        if isinstance(from_, exp.From) and from_.this is not None:
            out.append(from_.this)
        for join in cast(list[exp.Join], select.args.get("joins") or []):
            out.append(join.this)
        return out

    def source_name(self, node: exp.Expr) -> str:
        """How the query refers to a source: its alias, or its name."""
        alias = node.alias if isinstance(node, exp.Table | exp.Subquery | exp.Unnest) else ""
        if alias:
            return alias
        if isinstance(node, exp.Table):
            return self.text(node)
        return _squash(self.text(node), 40)

    def source_title(self, node: exp.Expr) -> str:
        """A source as the summary names it: tables by name, subqueries by alias."""
        if isinstance(node, exp.Table):
            return (
                self.text(node.this)
                if not isinstance(node.this, exp.Identifier)
                else ".".join(p for p in (node.catalog, node.db, node.name) if p)
            )
        return self.source_name(node)

    def table_read(self, table: exp.Table, scope: Scope | None) -> TableRead:
        name = (
            self.text(table.this)
            if not isinstance(table.this, exp.Identifier)
            else ".".join(p for p in (table.catalog, table.db, table.name) if p)
        )
        alias = table.alias or None
        key = (table.alias or table.name).lower()
        columns = self.columns_of(scope, key)
        base: dict[str, Any] = {
            **self.item(table),
            "name": name,
            "alias": alias,
            "columns": columns,
        }
        shown = _code(name) + (f" as {_code(alias)}" if alias else "")
        if not isinstance(table.this, exp.Identifier):
            if isinstance(table.this, exp.Literal):
                sentence = f"Reads the file {shown} directly."
                kind = "file"
            else:
                sentence = f"Reads the rows the table function {_code(name)} returns" + (
                    f", as {_code(alias)}." if alias else "."
                )
                kind = "function"
            return TableRead(sentence=sentence, source_kind=kind, **base)
        if table.name.lower() in self.cte_names and not table.db:
            return TableRead(
                sentence=f"Reads {shown}, the named query defined in the WITH clause.",
                source_kind="cte",
                **base,
            )
        if re.search(r"\.(csv|tsv|parquet|json|ndjson|jsonl|xlsx)(\.gz)?$", table.name, re.I):
            return TableRead(
                sentence=f"Reads the file {shown} directly.", source_kind="file", **base
            )
        found = self.catalog_table(table)
        if found is None:
            if self.catalog is not None:
                self.warn(f"There's no table or view called {_code(name)}.", table)
            return TableRead(sentence=f"Reads {shown}.", **base)
        where = f", {found.description}" if found.description else ""
        return TableRead(
            sentence=f"Reads {shown}{where}.",
            qualified=found.sql_name,
            source=found.source,
            source_kind=found.source_kind,
            **base,
        )

    def columns_of(self, scope: Scope | None, key: str) -> list[str]:
        if scope is None:
            return []
        names: list[str] = []
        for column in scope.columns:
            if column.table.lower() == key and column.name and column.name not in names:
                names.append(column.name)
        source = scope.sources.get(key)
        if isinstance(source, exp.Table):
            star = (
                any(
                    isinstance(s, exp.Star)
                    or (isinstance(s, exp.Column) and isinstance(s.this, exp.Star))
                    for s in scope.expression.expressions
                )
                if isinstance(scope.expression, exp.Select)
                else False
            )
            if star and not names:
                names.append("*")
        return sorted(names, key=str.lower)

    def columns_read(
        self, select: exp.Select, scope: Scope | None, tables: list[TableRead]
    ) -> list[ColumnRead]:
        if scope is None:
            return []
        star_spans = [
            s
            for e in select.expressions
            for s in [e]
            if isinstance(e, exp.Star)
            or (isinstance(e, exp.Column) and isinstance(e.this, exp.Star))
        ]
        by_key: dict[tuple[str, str], list[tuple[int, int]]] = {}
        labels: dict[str, str] = {}
        table_spans: dict[str, tuple[int, int]] = {}
        for t in tables:
            key = (t.alias or t.name.split(".")[-1]).lower()
            labels[key] = t.alias or t.qualified or t.name
            table_spans[key] = (t.start or 0, t.end or 0)
        using = {
            u.name.lower(): u
            for join in cast(list[exp.Join], select.args.get("joins") or [])
            for u in cast(list[exp.Expr], join.args.get("using") or [])
        }
        for column in scope.columns:
            table_key = column.table.lower()
            if table_key not in labels or not column.name:
                continue
            span = _span(column)
            if span is None and column.name.lower() in using:
                span = _span(using[column.name.lower()])
            if span is None and star_spans:
                span = _span(star_spans[0])
            if span is None:
                # Columns sqlglot added itself, as for a NATURAL join.
                span = table_spans[table_key]
            entry = by_key.setdefault((table_key, column.name), [])
            if span not in entry:
                entry.append(span)
        out: list[ColumnRead] = []
        for (table_key, name), spans in by_key.items():
            spans.sort()
            first = spans[0] if spans else (0, 0)
            label = labels[table_key]
            out.append(
                ColumnRead(
                    start=first[0],
                    end=first[1],
                    text=self.sql[first[0] : first[1]],
                    sentence=f"Reads the column {_code(name)} of {_code(label)}.",
                    table=label,
                    column=name,
                    references=[Span(start=s, end=e) for s, e in spans],
                )
            )
        out.sort(key=lambda c: (c.start or 0, c.table.lower(), c.column.lower()))
        return out

    def joins(self, select: exp.Select, sources: list[exp.Expr]) -> list[JoinItem]:
        out: list[JoinItem] = []
        joined = [self.source_name(sources[0])] if sources else []
        for join in cast(list[exp.Join], select.args.get("joins") or []):
            right = self.source_name(join.this)
            kind = _join_type(join)
            on = join.args.get("on")
            using = [self.text(u) for u in cast(list[exp.Expr], join.args.get("using") or [])]
            condition = self.text(on) if isinstance(on, exp.Expr) else None
            keys = self.join_keys(on, right) if isinstance(on, exp.Expr) else []
            if using:
                keys = [JoinKey(left=f"{joined[-1]}.{u}", right=f"{right}.{u}") for u in using]
            left_text = _names(joined) if len(joined) <= 3 else "the tables before it"
            if using:
                cond = f"matching {_names(using)}"
            elif condition:
                cond = f"where {_code(condition)}"
            else:
                cond = ""
            sentence = _join_sentence(kind, left_text, _code(right), cond)
            out.append(
                JoinItem(
                    **self.item(join),
                    sentence=sentence,
                    join_type=kind,
                    left=list(joined),
                    right=right,
                    condition=condition,
                    using=using,
                    keys=keys,
                )
            )
            joined.append(right)
        return out

    def join_keys(self, on: exp.Expr, right: str) -> list[JoinKey]:
        keys: list[JoinKey] = []
        for part in _conjuncts(on):
            if not isinstance(part, exp.EQ):
                continue
            a, b = part.this, part.expression
            if not (isinstance(a, exp.Column) and isinstance(b, exp.Column)):
                continue
            if a.table and a.table.lower() == right.lower():
                a, b = b, a
            keys.append(JoinKey(left=self.text(a), right=self.text(b)))
        return keys

    # Filters

    def filters(
        self, clause: exp.Expr | None, kind: str, verb: str = "Keeps rows"
    ) -> list[FilterItem]:
        if not isinstance(clause, exp.Where | exp.Having | exp.Qualify):
            return []
        out: list[FilterItem] = []
        for part in _conjuncts(clause.this):
            phrase = self.condition(part)
            if kind == "where":
                sentence = f"{verb} where {phrase}."
            elif kind == "having":
                sentence = f"Keeps groups where {phrase}."
            else:
                sentence = f"Keeps rows where {phrase}, once window functions are worked out."
            out.append(FilterItem(**self.item(part), sentence=sentence, clause=kind))  # type: ignore[arg-type]
        return out

    def condition(self, node: exp.Expr) -> str:
        """A condition as words: `amount` is over 1000."""
        node = _unparen(node)
        compare = {
            exp.EQ: "is",
            exp.NEQ: "isn't",
            exp.GT: "is over",
            exp.GTE: "is at least",
            exp.LT: "is under",
            exp.LTE: "is at most",
            exp.NullSafeEQ: "is (counting nulls as equal)",
            exp.NullSafeNEQ: "is distinct from",
        }
        for klass, words in compare.items():
            if isinstance(node, klass):
                left, right = cast(exp.Binary, node).this, cast(exp.Binary, node).expression
                if isinstance(right, exp.Column) and klass in (exp.EQ, exp.NEQ):
                    words = "is the same as" if klass is exp.EQ else "differs from"
                return f"{self.operand(left)} {words} {self.operand(right)}"
        if isinstance(node, exp.Is):
            return f"{self.operand(node.this)} is {self.operand(node.expression)}"
        if isinstance(node, exp.Between):
            low, high = node.args.get("low"), node.args.get("high")
            if isinstance(low, exp.Expr) and isinstance(high, exp.Expr):
                return (
                    f"{self.operand(node.this)} is between {self.operand(low)} "
                    f"and {self.operand(high)}"
                )
        if isinstance(node, exp.In):
            return f"{self.operand(node.this)} is {self.in_list(node)}"
        if isinstance(node, exp.Like | exp.ILike):
            how = " ignoring case" if isinstance(node, exp.ILike) else ""
            verb = "doesn't match" if node.args.get("negate") else "matches"
            return (
                f"{self.operand(node.this)} {verb} the pattern {self.operand(node.expression)}{how}"
            )
        if isinstance(node, exp.RegexpLike):
            return (
                f"{self.operand(node.this)} matches the regular expression "
                f"{self.operand(node.expression)}"
            )
        if isinstance(node, exp.Exists):
            return "the subquery finds at least one row"
        if isinstance(node, exp.Not):
            inner = _unparen(node.this)
            if isinstance(inner, exp.Is):
                return f"{self.operand(inner.this)} isn't {self.operand(inner.expression)}"
            if isinstance(inner, exp.In):
                return f"{self.operand(inner.this)} isn't {self.in_list(inner)}"
            if isinstance(inner, exp.Between):
                return self.condition(inner).replace(" is between ", " isn't between ", 1)
            if isinstance(inner, exp.Like | exp.ILike | exp.RegexpLike):
                return self.condition(inner).replace(" matches ", " doesn't match ", 1)
            if isinstance(inner, exp.Exists):
                return "the subquery finds no rows"
            return f"{_code(self.text(inner))} isn't true"
        if isinstance(node, exp.Or):
            parts = _disjuncts(node)
            if len(parts) <= 3:
                return " or ".join(self.condition(p) for p in parts)
        if isinstance(node, exp.And):
            parts = _conjuncts(node)
            if len(parts) <= 3:
                return " and ".join(self.condition(p) for p in parts)
        if isinstance(node, exp.Column):
            return f"{_code(self.text(node))} is true"
        return f"{_code(self.text(node))} is true"

    def in_list(self, node: exp.In) -> str:
        if node.args.get("query") is not None:
            return "in the subquery's results"
        values = node.expressions
        if not values and node.args.get("unnest") is not None:
            return f"in {_code(self.text(node.args['unnest']))}"
        if len(values) <= 5:
            return "one of " + ", ".join(self.operand(v) for v in values)
        return f"one of {len(values)} values"

    # Grouping, aggregates and windows

    def group_by(self, select: exp.Select) -> list[GroupItem]:
        group = select.args.get("group")
        if not isinstance(group, exp.Group):
            return []
        out: list[GroupItem] = []
        if group.args.get("all"):
            columns = [
                self.text(e.this if isinstance(e, exp.Alias) else e)
                for e in select.expressions
                if not _has_aggregate(e)
                and not isinstance(e, exp.Star)
                and not any(isinstance(n, exp.Window) for n in e.walk())
            ]
            listed = _names(columns) if columns else "nothing"
            out.append(
                GroupItem(
                    **self.item(group),
                    sentence="Groups rows by every selected column that isn't an aggregate: "
                    f"{listed}.",
                    columns=columns,
                )
            )
            return out
        for expression in group.expressions:
            text = self.text(expression)
            sentence = f"Groups rows by {_code(text)}."
            if isinstance(expression, exp.Literal) and not expression.is_string:
                position = int(expression.this) - 1
                if 0 <= position < len(select.expressions):
                    output = select.expressions[position]
                    shown = self.text(output.this if isinstance(output, exp.Alias) else output)
                    sentence = f"Groups rows by output column {text}, {_code(shown)}."
            out.append(GroupItem(**self.item(expression), sentence=sentence))
        for key, words in (
            ("rollup", "with subtotals for each level (ROLLUP)"),
            ("cube", "with subtotals for every combination (CUBE)"),
            ("grouping_sets", "in several groupings at once (GROUPING SETS)"),
        ):
            for construct in cast(list[exp.Expr], group.args.get(key) or []):
                out.append(
                    GroupItem(
                        **self.item(construct),
                        sentence=f"Groups rows by {_code(self.text(construct))} {words}.",
                    )
                )
        return out

    def aggregates(self, select: exp.Select, grouped: bool) -> list[AggregateItem]:
        out: list[AggregateItem] = []
        for node in _own_nodes(select):
            if not isinstance(node, exp.AggFunc) or _in_window(node, select):
                continue
            function = _function_name(node)
            written = self.written_name(node, function)
            argument_nodes = _arguments(node)
            ordered_by: list[str] = []
            if argument_nodes and isinstance(argument_nodes[0], exp.Order):
                order = argument_nodes[0]
                ordered_by = [self.text(o) for o in order.expressions]
                argument_nodes = [order.this, *argument_nodes[1:]] if order.this else []
            arguments = [self.text(a) for a in argument_nodes]
            distinct = isinstance(node.this, exp.Distinct)
            phrase = _aggregate_phrase(function, arguments, distinct)
            phrase += " for each group" if grouped else " over all rows"
            if ordered_by:
                phrase += f", in order of {_names(ordered_by)}"
            filter_node = node.parent if isinstance(node.parent, exp.Filter) else None
            target = filter_node or node
            if filter_node is not None:
                where = filter_node.expression
                cond = where.this if isinstance(where, exp.Where) else where
                phrase += f", using only rows where {self.condition(cond)}"
            out.append(
                AggregateItem(
                    **self.item(target),
                    sentence=f"{phrase}.",
                    function=written,
                    distinct=distinct,
                    arguments=arguments,
                )
            )
        return out

    def written_name(self, node: exp.Expr, fallback: str) -> str:
        """A function's name as the SQL writes it: `list`, where sqlglot says ARRAY_AGG."""
        match = re.match(r"\s*([A-Za-z_][A-Za-z0-9_]*)\s*\(", self.text(node))
        return match.group(1).lower() if match else fallback

    def named_window(self, select: exp.Select, name: str) -> exp.Window | None:
        for window in cast(list[exp.Expr], select.args.get("windows") or []):
            if isinstance(window, exp.Window) and window.alias_or_name.lower() == name.lower():
                return window
        return None

    def windows(self, select: exp.Select) -> list[WindowItem]:
        out: list[WindowItem] = []
        for node in _own_nodes(select):
            if not isinstance(node, exp.Window) or node.find_ancestor(exp.Select) is not select:
                continue
            if node.parent is not None and node.arg_key == "windows":
                continue
            function_node = node.this
            if isinstance(function_node, exp.Filter | exp.IgnoreNulls | exp.RespectNulls):
                function_node = function_node.this
            function = _function_name(function_node)
            written = self.written_name(function_node, function)
            arguments = [self.text(a) for a in _arguments(function_node)]
            alias = node.args.get("alias")
            named = self.named_window(select, self.text(alias)) if alias is not None else None
            definition = named or node
            partition = [
                self.text(p)
                for p in cast(list[exp.Expr], definition.args.get("partition_by") or [])
            ]
            order_node = definition.args.get("order")
            order: list[str] = []
            if isinstance(order_node, exp.Order):
                order = [self.text(o) for o in order_node.expressions]
            spec = definition.args.get("spec")
            frame = self.text(spec) if isinstance(spec, exp.Expr) else None
            phrase = _window_phrase(function, arguments, bool(order))
            if partition:
                phrase += f" within each {_names(partition)}"
            elif not order:
                phrase += " across all rows"
            if order:
                phrase += f", ordered by {_names(order)}"
            if frame:
                phrase += f", over the frame {_code(frame)}"
            if alias is not None:
                phrase += f", using the window {_code(self.text(alias))}"
            out.append(
                WindowItem(
                    **self.item(node),
                    sentence=phrase + ".",
                    function=written,
                    partition_by=partition,
                    order_by=order,
                    frame=frame,
                )
            )
        return out

    # Ordering and limits

    def order_by(self, order: exp.Expr | None) -> list[OrderItem]:
        if not isinstance(order, exp.Order):
            return []
        out: list[OrderItem] = []
        for i, ordered in enumerate(order.expressions):
            if not isinstance(ordered, exp.Ordered):
                continue
            target = ordered.this
            descending = bool(ordered.args.get("desc"))
            if isinstance(target, exp.Var) and str(target.this).upper() == "ALL":
                text = "ALL"
                what = "every output column, left to right"
            else:
                text = self.text(target)
                what = _code(text)
            direction = "largest first" if descending else "smallest first"
            lead = "Sorts by" if i == 0 else "Then by"
            sentence = f"{lead} {what}, {direction}"
            written = self.text(ordered).upper()
            if "NULLS FIRST" in written:
                sentence += ", nulls first"
            elif "NULLS LAST" in written:
                sentence += ", nulls last"
            out.append(
                OrderItem(
                    **self.item(ordered),
                    sentence=sentence + ".",
                    expression=text,
                    descending=descending,
                )
            )
        return out

    def limits(self, query: exp.Expr) -> tuple[LimitItem | None, LimitItem | None]:
        limit = query.args.get("limit")
        offset = query.args.get("offset")
        limit_item = offset_item = None
        if isinstance(limit, exp.Limit | exp.Fetch):
            value_node = limit.args.get("expression") or limit.args.get("count")
            value = self.text(value_node) if isinstance(value_node, exp.Expr) else "all"
            options = limit.args.get("limit_options")
            percent = isinstance(options, exp.LimitOptions) and bool(options.args.get("percent"))
            if percent:
                sentence = f"Keeps {value}% of the rows."
                value += "%"
            else:
                sentence = f"Returns at most {value} {'row' if value == '1' else 'rows'}."
            limit_item = LimitItem(**self.item(limit), sentence=sentence, value=value)
        if isinstance(offset, exp.Offset):
            value_node = offset.args.get("expression")
            value = self.text(value_node) if isinstance(value_node, exp.Expr) else "0"
            noun = "row" if value == "1" else "rows"
            offset_item = LimitItem(
                **self.item(offset), sentence=f"Skips the first {value} {noun}.", value=value
            )
        return limit_item, offset_item

    # CTEs, subqueries and set operations

    def ctes(self, query: exp.Expr) -> list[CTEItem]:
        with_ = query.args.get("with_")
        if not isinstance(with_, exp.With):
            return []
        recursive = bool(with_.args.get("recursive"))
        out: list[CTEItem] = []
        for cte in with_.expressions:
            if not isinstance(cte, exp.CTE):
                continue
            name = cte.alias_or_name
            how = "a recursive named query" if recursive else "a named query"
            out.append(
                CTEItem(
                    **self.item(cte),
                    sentence=f"Defines {_code(name)}, {how} the rest of the statement reads "
                    "like a table.",
                    name=name,
                    recursive=recursive,
                    query=self.query(cte.this),
                )
            )
        return out

    def subqueries_in(self, query: exp.Expr, scope: Scope | None) -> list[SubqueryItem]:
        out: list[SubqueryItem] = []
        for node in _own_nodes(query, include_nested_roots=True):
            if node is query:
                continue
            if isinstance(node, exp.Subquery):
                body: exp.Expr = node.this
            elif isinstance(node, exp.Query) and not isinstance(node.parent, exp.Subquery):
                body = node
            else:
                continue
            if isinstance(node.parent, exp.CTE) or node.arg_key == "with_":
                continue
            location = _location(node, query)
            if isinstance(node.parent, exp.Exists):
                kind = "exists"
                target: exp.Expr = node.parent
            elif isinstance(node.parent, exp.In) and node.arg_key == "query":
                kind = "in"
                target = node
            elif location in ("from", "join"):
                kind = "table"
                target = node
            elif isinstance(node, exp.Subquery):
                kind = "scalar"
                target = node
            else:
                kind = "other"
                target = node
            inner_scope = self.scope_of(body)
            correlated = bool(inner_scope is not None and inner_scope.is_correlated_subquery)
            name = node.alias if isinstance(node, exp.Subquery) else ""
            each = ", once for each row of the outer query" if correlated else ""
            if kind == "table":
                sentence = "Runs a subquery and reads its rows" + (
                    f" as {_code(name)}." if name else "."
                )
            elif kind == "exists":
                sentence = f"Checks whether a subquery finds any rows{each}."
            elif kind == "in":
                sentence = f"Runs a subquery to get the values IN checks against{each}."
            elif kind == "scalar":
                sentence = f"Works out a single value with a subquery{each}."
            else:
                sentence = f"Runs a subquery in the {location} clause{each}."
            out.append(
                SubqueryItem(
                    **self.item(target),
                    sentence=sentence,
                    location=location,
                    kind=kind,  # type: ignore[arg-type]
                    correlated=correlated,
                    query=self.query(body),
                )
            )
        return out

    def set_operation(self, node: exp.SetOperation) -> QueryExplain:
        branches: list[exp.Expr] = []
        operators: list[SetOperationItem] = []

        def flatten(current: exp.Expr) -> None:
            if isinstance(current, exp.SetOperation) and (
                current is node
                or (
                    not current.args.get("with_")
                    and not current.args.get("order")
                    and not current.args.get("limit")
                    and not _has_parens(current, self.tokens)
                )
            ):
                flatten(current.this)
                operators.append(self.set_operator(current))
                flatten(current.expression)
            else:
                branches.append(current)

        flatten(node)
        explained_branches = [self.query(b) for b in branches]
        span = _span(node) or (0, 0)
        scope = self.scope_of(node)
        first = branches[0]
        while isinstance(first, exp.Subquery):
            first = first.this
        outputs: list[OutputItem] = []
        if isinstance(first, exp.Select):
            outputs = self.outputs(first, first.args.get("group") is not None, scope, node)
        limit, offset = self.limits(node)
        kind = operators[0].operator.split()[0] if operators else node.key
        explained = QueryExplain(
            kind=kind,
            start=span[0],
            end=span[1],
            sentence="",
            ctes=self.ctes(node),
            set_operations=operators,
            branches=explained_branches,
            order_by=self.order_by(node.args.get("order")),
            limit=limit,
            offset=offset,
            outputs=outputs,
        )
        ops = sorted({o.operator.upper() for o in operators})
        sentence = f"Combines {_plural(len(branches), 'query', 'queries')} with {_phrases(ops)}"
        if explained.order_by:
            sentence += ", sorts the result"
        if limit is not None:
            sentence += f", keeps at most {limit.value}"
        sentence += f" and returns {_plural(len(outputs), 'column')}."
        if explained.ctes:
            sentence = (
                f"Defines {_plural(len(explained.ctes), 'named query', 'named queries')}, then "
                + sentence[0].lower()
                + sentence[1:]
            )
        explained.sentence = sentence
        return explained

    def set_operator(self, node: exp.SetOperation) -> SetOperationItem:
        left, right = _span(node.this), _span(node.expression)
        start = left[1] if left else 0
        end = right[0] if right else start
        words = [
            t
            for t in self.tokens.between(start, end)
            if t.token_type not in (TokenType.L_PAREN, TokenType.R_PAREN)
        ]
        if words:
            start, end = words[0].start, words[-1].end + 1
        name = {"union": "union", "intersect": "intersect", "except": "except"}.get(
            node.key, node.key
        )
        distinct = node.args.get("distinct")
        operator = name if distinct or distinct is None else f"{name} all"
        by_name = bool(node.args.get("by_name"))
        sentences = {
            "union": "Stacks the rows of the queries on each side and removes duplicates.",
            "union all": "Stacks the rows of the queries on each side, keeping duplicates.",
            "intersect": "Keeps only the rows that the queries on both sides return.",
            "intersect all": "Keeps rows that the queries on both sides return, with duplicates.",
            "except": "Keeps the rows of the query before it that the query after it "
            "doesn't return.",
            "except all": "Removes rows of the query after it from the query before it, "
            "one for one.",
        }
        sentence = sentences.get(operator, f"Combines the queries with {operator.upper()}.")
        if by_name:
            sentence += " Columns are matched by name, not position."
        return SetOperationItem(
            start=start,
            end=end,
            text=self.sql[start:end],
            sentence=sentence,
            operator=operator,
            by_name=by_name,
        )

    # Outputs

    def outputs(
        self,
        select: exp.Select,
        grouped: bool,
        scope: Scope | None,
        lineage_root: exp.Expr | None = None,
    ) -> list[OutputItem]:
        qselect = self.qualified(select)
        sources = self.lineage(lineage_root or select)
        stars = [e for e in select.expressions if _is_star(e)]
        projections: list[exp.Expr] = (
            list(qselect.expressions)
            if isinstance(qselect, exp.Select)
            else list(select.expressions)
        )
        owner: dict[int, exp.Expr] = {}
        for expression in select.expressions:
            for node in expression.walk():
                if _NID in node.meta:
                    owner[cast(int, node.meta[_NID])] = expression
        out: list[OutputItem] = []
        for index, projection in enumerate(projections):
            lineage_sources = sources[index] if index < len(sources) else []
            original = next(
                (
                    owner[cast(int, n.meta[_NID])]
                    for n in projection.walk()
                    if _NID in n.meta and cast(int, n.meta[_NID]) in owner
                ),
                None,
            )
            if original is not None and _is_star(original) and not _is_star(projection):
                original = None
            if original is None and not stars and len(projections) == len(select.expressions):
                # sqlglot rebuilt the projection, as it does for a USING column.
                original = select.expressions[index]
            name = projection.alias_or_name
            if original is None and stars:
                star = stars[0]
                inner = projection.this if isinstance(projection, exp.Alias) else projection
                table = inner.table if isinstance(inner, exp.Column) else ""
                expression = inner.sql(dialect="duckdb")
                sentence = (
                    f"Returns {_code(name)}"
                    + (f" from {_code(table)}" if table else "")
                    + f", one of the columns {_code(self.text(star))} stands for."
                )
                out.append(
                    OutputItem(
                        **self.item(star),
                        sentence=sentence,
                        name=name,
                        expression=expression,
                        sources=lineage_sources,
                    )
                )
                continue
            node = original if original is not None else projection
            body = node.this if isinstance(node, exp.Alias) else node
            expression = self.text(body)
            unaliased = original is not None and not isinstance(original, exp.Alias)
            if not name or name == "*" or (unaliased and not isinstance(body, exp.Column)):
                # DuckDB names an unaliased expression after its text.
                name = _squash(expression, 60)
            out.append(
                OutputItem(
                    **self.item(node),
                    sentence=self.output_sentence(name, body, expression, grouped),
                    name=name,
                    expression=expression,
                    sources=lineage_sources if not _is_star(body) else [],
                )
            )
        return out

    def output_sentence(self, name: str, body: exp.Expr, expression: str, grouped: bool) -> str:
        renamed = name.lower() != expression.split(".")[-1].strip('"').lower()
        if isinstance(body, exp.Star) or (
            isinstance(body, exp.Column) and isinstance(body.this, exp.Star)
        ):
            return f"Returns every column of {_code(expression)}."
        if isinstance(body, exp.Column):
            if renamed:
                return f"Returns {_code(expression)} as {_code(name)}."
            return f"Returns {_code(expression)}."
        if isinstance(body, exp.Literal | exp.Null | exp.Boolean):
            if name == expression:
                return f"Returns the constant {_squash(expression)}."
            return f"Returns the constant {_squash(expression)} as {_code(name)}."
        if name == expression:
            if _has_aggregate(body):
                per = "for each group" if grouped else "over all rows"
                return f"Returns {_code(expression)} {per}."
            return f"Returns {_code(expression)}."
        if any(isinstance(n, exp.Window) for n in body.walk()):
            return f"Returns {_code(name)}, worked out by the window function {_code(expression)}."
        if _has_aggregate(body):
            per = "for each group" if grouped else "over all rows"
            return f"Returns {_code(name)}, worked out as {_code(expression)} {per}."
        return f"Returns {_code(name)}, worked out as {_code(expression)}."

    def lineage(self, query: exp.Expr) -> list[list[str]]:
        """Each output column's input columns, as table.column, through CTEs and subqueries."""
        scope = self.scope_of(query)
        schema = self.resolved.schema
        if scope is None or schema is None or not isinstance(scope.expression, exp.Query):
            return []
        out: list[list[str]] = []
        for index in range(len(scope.expression.selects)):
            _check_time()
            try:
                root = to_node(index, scope, "duckdb", schema, trim_selects=False)
            except (SqlglotError, KeyError, ValueError, TypeError, AttributeError, RecursionError):
                out.append([])
                continue
            found: list[str] = []
            for node in root.walk():
                if node.downstream or not isinstance(node.source, exp.Table):
                    continue
                table = node.source
                column = node.name.split(".")[-1]
                label = self.table_label(table)
                if not label:
                    continue
                entry = f"{label}.{column}"
                if entry not in found:
                    found.append(entry)
            out.append(sorted(found, key=str.lower))
        return out

    def table_label(self, table: exp.Table) -> str:
        if not isinstance(table.this, exp.Identifier):
            return ""
        found = self.catalog_table(table)
        if found is not None:
            return found.sql_name
        if (
            self.catalog is not None
            and table.catalog.lower() == self.catalog.default_database.lower()
        ):
            return table.name if table.db.lower() == "main" else f"{table.db}.{table.name}"
        return ".".join(p for p in (table.catalog, table.db, table.name) if p)


# Tree helpers


def _is_star(node: exp.Expr) -> bool:
    """`*` or `t.*`, with or without EXCLUDE and REPLACE."""
    return isinstance(node, exp.Star) or (
        isinstance(node, exp.Column) and isinstance(node.this, exp.Star)
    )


def _first_query(root: exp.Expr) -> exp.Expr | None:
    for node in root.bfs():
        if node is not root and isinstance(node, exp.Query):
            return node
    return None


def _own_nodes(query: exp.Expr, *, include_nested_roots: bool = False) -> Iterator[exp.Expr]:
    """Nodes of this query level: not inside nested queries, CTEs or named windows."""
    stack: list[exp.Expr] = [query]
    while stack:
        node = stack.pop()
        nested = node is not query and (
            isinstance(node, exp.Query | exp.Subquery) or node.arg_key in ("with_",)
        )
        if nested:
            if include_nested_roots and node.arg_key != "with_":
                yield node
            continue
        yield node
        children = list(node.iter_expressions())
        stack.extend(reversed(children))


def _in_window(node: exp.Expr, select: exp.Expr) -> bool:
    parent = node.parent
    while parent is not None and parent is not select:
        if isinstance(parent, exp.Window):
            return True
        parent = parent.parent
    return False


def _has_aggregate(node: exp.Expr) -> bool:
    """True if `node` aggregates rows itself, outside window functions and subqueries."""
    return any(isinstance(n, exp.AggFunc) and not _in_window(n, node) for n in _own_nodes(node))


def _function_name(node: exp.Expr) -> str:
    if isinstance(node, exp.Anonymous):
        return str(node.this).lower()
    if isinstance(node, exp.Func):
        return node.sql_name().lower()
    return node.key.lower()


def _arguments(node: exp.Expr) -> list[exp.Expr]:
    args: list[exp.Expr] = []
    first = node.this if isinstance(node.this, exp.Expr) else None
    if isinstance(first, exp.Distinct):
        args.extend(first.expressions)
    elif first is not None:
        args.append(first)
    args.extend(e for e in node.expressions if isinstance(e, exp.Expr))
    expression = node.args.get("expression")
    if isinstance(expression, exp.Expr):
        args.append(expression)
    return args


def _aggregate_phrase(function: str, arguments: list[str], distinct: bool) -> str:
    first = _code(arguments[0]) if arguments else ""
    if function in ("count", "count_star"):
        if not arguments or arguments == ["*"]:
            return "Counts rows"
        if distinct:
            return f"Counts the distinct values of {first}"
        return f"Counts the values of {first} that aren't null"
    if function == "count_if" or function == "countif":
        return f"Counts rows where {first} is true"
    distinct_words = " distinct" if distinct else ""
    phrases = {
        "sum": f"Adds up the{distinct_words} values of {first}",
        "avg": f"Averages {first}",
        "mean": f"Averages {first}",
        "min": f"Finds the smallest {first}",
        "max": f"Finds the largest {first}",
        "median": f"Finds the median of {first}",
        "mode": f"Finds the most common {first}",
        "stddev": f"Works out the standard deviation of {first}",
        "stddev_samp": f"Works out the standard deviation of {first}",
        "stddev_pop": f"Works out the population standard deviation of {first}",
        "variance": f"Works out the variance of {first}",
        "array_agg": f"Collects {first} into a list",
        "list": f"Collects {first} into a list",
        "group_concat": f"Joins {first} into one string",
        "string_agg": f"Joins {first} into one string",
        "any_value": f"Takes any one value of {first}",
        "first": f"Takes the first value of {first}",
        "last": f"Takes the last value of {first}",
        "bool_and": f"Checks whether {first} is true in every row",
        "bool_or": f"Checks whether {first} is true in any row",
        "approx_distinct": f"Estimates how many distinct values {first} has",
        "approx_count_distinct": f"Estimates how many distinct values {first} has",
    }
    if function in phrases:
        return phrases[function]
    if function in ("arg_max", "argmax", "max_by") and len(arguments) >= 2:
        return f"Takes {first} from the row with the largest {_code(arguments[1])}"
    if function in ("arg_min", "argmin", "min_by") and len(arguments) >= 2:
        return f"Takes {first} from the row with the smallest {_code(arguments[1])}"
    if "quantile" in function or "percentile" in function:
        return f"Works out a percentile of {first}"
    shown = ", ".join(arguments)
    return f"Works out {_code(f'{function}({shown})')}"


def _window_phrase(function: str, arguments: list[str], ordered: bool) -> str:
    first = _code(arguments[0]) if arguments else ""
    phrases = {
        "row_number": "Numbers the rows 1, 2, 3",
        "rank": "Ranks the rows, leaving gaps after ties",
        "dense_rank": "Ranks the rows without gaps after ties",
        "percent_rank": "Works out each row's rank as a fraction",
        "cume_dist": "Works out each row's cumulative share",
        "ntile": f"Splits the rows into {arguments[0] if arguments else 'n'} groups",
        "lag": f"Takes {first} from the row before",
        "lead": f"Takes {first} from the row after",
        "first_value": f"Takes the first {first}",
        "last_value": f"Takes the last {first}",
        "nth_value": f"Takes the nth {first}",
    }
    if function in phrases:
        return phrases[function]
    if function == "sum":
        return f"Keeps a running total of {first}" if ordered else f"Adds up {first}"
    if function in ("count", "count_star"):
        return "Keeps a running count of rows" if ordered else "Counts the rows"
    if function == "avg":
        return f"Keeps a running average of {first}" if ordered else f"Averages {first}"
    if function in ("min", "max"):
        word = "smallest" if function == "min" else "largest"
        return f"Finds the {word} {first} so far" if ordered else f"Finds the {word} {first}"
    shown = ", ".join(arguments)
    return f"Works out {_code(f'{function}({shown})')}"


def _join_type(join: exp.Join) -> str:
    method = (join.method or "").lower()
    kind = (join.kind or "").lower()
    side = (join.side or "").lower()
    if method in ("asof", "positional"):
        return method if not side else f"{method} {side}"
    if method == "natural":
        return f"natural {side}".strip() if side else "natural"
    if kind in ("semi", "anti", "cross"):
        return kind
    if side:
        return side
    if not join.args.get("on") and not join.args.get("using") and not kind:
        return "cross"
    return "inner"


def _join_sentence(kind: str, left: str, right: str, cond: str) -> str:
    on = f" {cond}" if cond else ""
    if kind == "inner":
        return f"Joins {right} to {left}{on}. Rows without a match on both sides are dropped."
    if kind == "left":
        return (
            f"Keeps every row of {left} and adds the rows of {right}{on}. "
            "Rows without a match get nulls."
        )
    if kind == "right":
        return (
            f"Keeps every row of {right} and adds the rows of {left}{on}. "
            "Rows without a match get nulls."
        )
    if kind == "full":
        return (
            f"Joins {right} to {left}{on}, keeping rows without a match from both sides, "
            "with nulls."
        )
    if kind == "cross":
        return f"Pairs every row of {left} with every row of {right}."
    if kind == "semi":
        return f"Keeps the rows of {left} that have a match in {right}{on}."
    if kind == "anti":
        return f"Keeps the rows of {left} that have no match in {right}{on}."
    if kind.startswith("asof"):
        return f"Matches each row of {left} with the closest row of {right}{on}."
    if kind.startswith("positional"):
        return f"Pairs the rows of {left} with the rows of {right} by position."
    if kind.startswith("natural"):
        return f"Joins {right} to {left} on every column they share by name."
    return f"Joins {right} to {left}{on}."


def _conjuncts(node: exp.Expr) -> list[exp.Expr]:
    if isinstance(node, exp.And):
        return _conjuncts(node.this) + _conjuncts(node.expression)
    return [node]


def _disjuncts(node: exp.Expr) -> list[exp.Expr]:
    node = _unparen(node)
    if isinstance(node, exp.Or):
        return _disjuncts(node.this) + _disjuncts(node.expression)
    return [node]


def _unparen(node: exp.Expr) -> exp.Expr:
    while isinstance(node, exp.Paren):
        node = node.this
    return node


def _location(node: exp.Expr, query: exp.Expr) -> str:
    """The clause of `query` that `node` sits in."""
    keys = {
        "expressions": "select",
        "from_": "from",
        "joins": "join",
        "where": "where",
        "having": "having",
        "qualify": "qualify",
        "group": "group by",
        "order": "order by",
        "limit": "limit",
        "offset": "offset",
    }
    child = node
    parent = node.parent
    while parent is not None and parent is not query:
        child, parent = parent, parent.parent
    key = child.arg_key or ""
    return keys.get(key, key or "select")


def _has_parens(node: exp.Expr, tokens: _Tokens) -> bool:
    span = _span(node)
    if span is None:
        return False
    before = tokens.index_at(span[0]) - 1
    return (
        before >= 0
        and tokens.tokens[before].token_type == TokenType.L_PAREN
        and (tokens.tokens[before].end < span[0])
    )


def _outer_source(scope: Scope, name: str) -> bool:
    """True if a table or query named `name` is visible from `scope` or a scope around it."""
    current: Scope | None = scope
    while current is not None:
        if name in current.sources or name in current.selected_sources:
            return True
        current = current.parent
    return False


def _is_struct_access(column: exp.Column, scope: Scope) -> bool:
    """`s.field`, where `s` is a struct column of a table in the query, not a table."""
    return (
        any(other.name.lower() == column.table.lower() for other in scope.columns)
        or len(column.parts) > 2
    )
