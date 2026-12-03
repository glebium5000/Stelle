"""Which cell reads which, the order they run in, and what can't run at all.

SQL cells read other cells through table names, found with sqlglot. Python
cells read them through `stelle.cell("name")` and `stelle.sql("...")` calls
with literal arguments. A chart reads the cell its `data=` attribute names.

Everything here works on the notebook's text alone and runs nothing.
"""

import ast
import contextlib
import hashlib
import heapq
import json
import re
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any, cast

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError
from sqlglot.optimizer.scope import Scope, traverse_scope

from stelle.data.notebooks.document import Cell, Document, valid_cell_id

KEY_VERSION = 1
"""Part of every output's cache key. Raise it to drop outputs made by older code."""


@dataclass(frozen=True)
class Problem:
    """Why a cell can't run, found without running anything."""

    code: str
    message: str


@dataclass(frozen=True)
class TableName:
    """A table name in SQL: `name`, `schema.name` or `database.schema.name`."""

    name: str
    schema: str | None = None
    database: str | None = None


@dataclass
class Node:
    """One cell in the graph."""

    key: str
    index: int
    cell: Cell
    reads: list[str] = field(default_factory=list[str])
    """Keys of the cells this one reads, in the order it names them."""

    read_by: list[str] = field(default_factory=list[str])
    problem: Problem | None = None
    content_key: str | None = None
    """Hash of the cell's source and of everything it reads. None when it can't run."""

    @property
    def id(self) -> str | None:
        return self.cell.id

    @property
    def language(self) -> str:
        return self.cell.language

    @property
    def label(self) -> str:
        """How messages name the cell: its id, or its place in the notebook."""
        return self.cell.id or f"cell {self.index + 1}"

    @property
    def runnable(self) -> bool:
        return self.language in ("sql", "python") and self.problem is None


def sql_tables(sql: str) -> list[TableName]:
    """The tables a statement reads, leaving out its own CTEs. Empty if it doesn't parse."""
    try:
        statements = [s for s in sqlglot.parse(sql, read="duckdb") if s is not None]
    except (SqlglotError, RecursionError):
        return []
    found: list[TableName] = []
    for statement in statements:
        for table in _statement_tables(statement):
            identifier = table.this
            if not isinstance(identifier, exp.Identifier):
                continue  # a table function or a file path, not a name
            name = TableName(table.name, table.db or None, table.catalog or None)
            if name not in found:
                found.append(name)
    return found


def _statement_tables(statement: exp.Expr) -> list[exp.Table]:
    scopes: list[Scope] = []
    with contextlib.suppress(SqlglotError, RecursionError):
        scopes = traverse_scope(statement)
    if not scopes:
        # Not a query sqlglot can scope (DESCRIBE, SUMMARIZE): take every table but the CTEs.
        ctes = {cte.alias.lower() for cte in statement.find_all(exp.CTE)}
        return [t for t in statement.find_all(exp.Table) if t.db or t.name.lower() not in ctes]
    tables: list[exp.Table] = []
    for scope in scopes:
        sources = cast(dict[str, Any], scope.sources)
        for source in sources.values():
            if isinstance(source, exp.Table):
                tables.append(source)
    return tables


def python_reads(source: str) -> tuple[list[str], list[str]]:
    """Cell names passed to `stelle.cell` and SQL passed to `stelle.sql`, as literals."""
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError, RecursionError):
        return [], []
    cells: list[str] = []
    queries: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not node.args:
            continue
        func = node.func
        if not (
            isinstance(func, ast.Attribute)
            and isinstance(func.value, ast.Name)
            and func.value.id == "stelle"
        ):
            continue
        first = node.args[0]
        if not isinstance(first, ast.Constant) or not isinstance(first.value, str):
            continue
        if func.attr == "cell":
            cells.append(first.value)
        elif func.attr == "sql":
            queries.append(first.value)
    return cells, queries


def _names(labels: Sequence[str]) -> str:
    quoted = [f"`{label}`" for label in labels]
    if len(quoted) <= 2:
        return " and ".join(quoted)
    return ", ".join(quoted[:-1]) + " and " + quoted[-1]


class Graph:
    """The cells of one notebook and how they depend on each other."""

    def __init__(
        self,
        document: Document,
        *,
        schema: str | None = None,
        known_tables: Collection[str] | None = None,
    ) -> None:
        """`schema` is the notebook's DuckDB schema, so `schema.cell` counts as a cell.

        `known_tables` holds every table and view name in the workspace, lower
        case. With it, a SQL cell that reads a name that is neither a cell nor
        a table gets a problem. Without it, that check is left to DuckDB.
        """
        self.nodes: list[Node] = [
            Node(key=cell.key, index=index, cell=cell) for index, cell in enumerate(document.cells)
        ]
        self.by_key: dict[str, Node] = {n.key: n for n in self.nodes}
        self._schema = schema.lower() if schema else None
        self._known = known_tables
        self._by_id: dict[str, list[Node]] = {}
        for node in self.nodes:
            if node.id is not None:
                self._by_id.setdefault(node.id.lower(), []).append(node)
        self._check_ids()
        for node in self.nodes:
            self._find_reads(node)
        for node in self.nodes:
            for key in node.reads:
                self.by_key[key].read_by.append(node.key)
        self._find_cycles()
        self.order: list[str] = self._order()
        """Every cell outside a cycle, each after the cells it reads, in document order."""
        self._block_and_key()

    def node_by_id(self, cell_id: str) -> Node | None:
        nodes = self._by_id.get(cell_id.lower())
        return nodes[0] if nodes else None

    # Problems

    def _check_ids(self) -> None:
        for node in self.nodes:
            if node.id is not None and not valid_cell_id(node.id):
                node.problem = Problem(
                    "invalid_cell_id",
                    f"`{node.id}` can't be a cell id. Use letters, digits and underscores, "
                    "starting with a letter or an underscore.",
                )
        for cell_id, nodes in self._by_id.items():
            if len(nodes) > 1:
                for node in nodes:
                    if node.problem is None:
                        node.problem = Problem(
                            "duplicate_cell_id",
                            f"{len(nodes)} cells are called `{cell_id}`. Give each its own id.",
                        )

    def _find_reads(self, node: Node) -> None:
        if node.language == "sql":
            self._sql_reads(node, sql_tables(node.cell.source), check_unknown=True)
        elif node.language == "python":
            cells, queries = python_reads(node.cell.source)
            for name in cells:
                self._read_cell(node, name, via='stelle.cell("{}")')
            for query in queries:
                self._sql_reads(node, sql_tables(query), check_unknown=False)
        elif node.language == "vega-lite":
            self._chart_reads(node)

    def _add_read(self, node: Node, target: Node) -> None:
        if target.key not in node.reads:
            node.reads.append(target.key)

    def _sql_reads(self, node: Node, tables: Iterable[TableName], *, check_unknown: bool) -> None:
        for table in tables:
            if table.database is not None:
                continue
            if table.schema is not None and table.schema.lower() != self._schema:
                continue
            targets = self._by_id.get(table.name.lower())
            if targets:
                target = targets[0]
                if target.language != "sql" and node.language == "sql":
                    self._set(
                        node,
                        "wrong_cell_kind",
                        f"`{target.id}` is a {_KIND[target.language]}, and SQL cells can only "
                        "read SQL cells. Read it in a Python cell with "
                        f'stelle.cell("{target.id}").',
                    )
                elif target.language == "sql":
                    self._add_read(node, target)
                continue
            if (
                check_unknown
                and table.schema is None
                and self._known is not None
                and table.name.lower() not in self._known
                # Anything else, like 'data/file.csv', is for DuckDB to judge.
                and _PLAIN_NAME.match(table.name)
            ):
                self._set(
                    node,
                    "unknown_cell",
                    f"There's no cell or table called `{table.name}`. Check the name against "
                    "this notebook's cell ids and the tables in Sources.",
                )

    def _read_cell(self, node: Node, name: str, *, via: str) -> None:
        targets = self._by_id.get(name.lower())
        if not targets:
            self._set(
                node,
                "unknown_cell",
                f"{via.format(name)} names a cell that isn't in this notebook. "
                "Check the id, or give the cell you mean one.",
            )
            return
        target = targets[0]
        if target.language == "vega-lite":
            self._set(
                node,
                "wrong_cell_kind",
                f"`{target.id}` is a chart, so it has no result to read. "
                "Read the cell the chart draws instead.",
            )
            return
        self._add_read(node, target)

    def _chart_reads(self, node: Node) -> None:
        try:
            spec: Any = json.loads(node.cell.source) if node.cell.source.strip() else {}
        except json.JSONDecodeError as exc:
            self._set(
                node,
                "invalid_chart",
                f"The chart spec isn't valid JSON: {exc.msg} at line {exc.lineno}, "
                f"column {exc.colno}. Fix it, or build the chart again with the form.",
            )
            return
        if not isinstance(spec, dict):
            self._set(
                node,
                "invalid_chart",
                "The chart spec has to be a JSON object, like the ones the chart form writes.",
            )
            return
        data = node.cell.data
        if data is None:
            return
        self._read_cell(node, data, via="data={}")

    def _set(self, node: Node, code: str, message: str) -> None:
        if node.problem is None:
            node.problem = Problem(code, message)

    # Cycles

    def _find_cycles(self) -> None:
        """Tarjan's strongly connected components, without recursion."""
        index_of: dict[str, int] = {}
        low: dict[str, int] = {}
        on_stack: set[str] = set()
        stack: list[str] = []
        counter = 0
        for root in self.nodes:
            if root.key in index_of:
                continue
            work: list[tuple[str, int]] = [(root.key, 0)]
            while work:
                key, position = work.pop()
                if position == 0:
                    index_of[key] = low[key] = counter
                    counter += 1
                    stack.append(key)
                    on_stack.add(key)
                reads = self.by_key[key].reads
                if position < len(reads):
                    work.append((key, position + 1))
                    target = reads[position]
                    if target not in index_of:
                        work.append((target, 0))
                    elif target in on_stack:
                        low[key] = min(low[key], index_of[target])
                    continue
                for target in reads:
                    if target in on_stack:
                        low[key] = min(low[key], low[target])
                if low[key] == index_of[key]:
                    component: list[str] = []
                    while True:
                        member = stack.pop()
                        on_stack.discard(member)
                        component.append(member)
                        if member == key:
                            break
                    self._report_cycle(component)

    def _report_cycle(self, component: list[str]) -> None:
        nodes = sorted((self.by_key[k] for k in component), key=lambda n: n.index)
        if len(nodes) == 1:
            node = nodes[0]
            if node.key not in node.reads:
                return
            message = f"`{node.label}` reads from itself, so it can't run. Take its own name out."
        else:
            both = "neither" if len(nodes) == 2 else "none of them"
            loop = "each other" if len(nodes) == 2 else "each other in a loop"
            message = (
                f"{_names([n.label for n in nodes])} read from {loop}, so {both} can run. "
                "Change one so it no longer reads the other."
            )
        for node in nodes:
            # A cycle is the problem to fix first, whatever else is wrong with the cell.
            node.problem = Problem("cell_cycle", message)

    def in_cycle(self, key: str) -> bool:
        problem = self.by_key[key].problem
        return problem is not None and problem.code == "cell_cycle"

    # Order, blocked cells and content keys

    def _order(self) -> list[str]:
        waiting: dict[str, int] = {}
        for node in self.nodes:
            if self.in_cycle(node.key):
                continue
            waiting[node.key] = sum(1 for k in node.reads if not self.in_cycle(k))
        ready = [(self.by_key[k].index, k) for k, count in waiting.items() if count == 0]
        heapq.heapify(ready)
        order: list[str] = []
        while ready:
            _, key = heapq.heappop(ready)
            order.append(key)
            for reader in self.by_key[key].read_by:
                if reader not in waiting:
                    continue
                waiting[reader] -= 1
                if waiting[reader] == 0:
                    heapq.heappush(ready, (self.by_key[reader].index, reader))
        return order

    def _block_and_key(self) -> None:
        for key in self.order:
            node = self.by_key[key]
            if node.problem is None:
                broken = next(
                    (self.by_key[k] for k in node.reads if self.by_key[k].problem is not None),
                    None,
                )
                if broken is not None:
                    node.problem = Problem(
                        "blocked",
                        f"This reads `{broken.label}`, which can't run. Fix `{broken.label}` "
                        "first.",
                    )
            if node.problem is not None:
                continue
            inputs = sorted(
                (self.by_key[k].label.lower(), self.by_key[k].content_key or "") for k in node.reads
            )
            payload = json.dumps(
                [KEY_VERSION, node.language, (node.id or "").lower(), node.cell.source, inputs],
                ensure_ascii=False,
                separators=(",", ":"),
            )
            digest = hashlib.sha256(payload.encode("utf-8", errors="surrogatepass"))
            node.content_key = digest.hexdigest()[:32]

    # Walking the graph

    def upstream(self, keys: Iterable[str]) -> list[str]:
        """The cells these read, directly or through other cells, in running order."""
        seen: set[str] = set()
        todo = list(keys)
        while todo:
            for key in self.by_key[todo.pop()].reads:
                if key not in seen:
                    seen.add(key)
                    todo.append(key)
        return [k for k in self.order if k in seen]

    def downstream(self, keys: Iterable[str]) -> list[str]:
        """The cells that read these, directly or through other cells, in running order."""
        seen: set[str] = set()
        todo = list(keys)
        while todo:
            for key in self.by_key[todo.pop()].read_by:
                if key not in seen:
                    seen.add(key)
                    todo.append(key)
        return [k for k in self.order if k in seen]


_KIND = {"python": "Python cell", "vega-lite": "chart", "sql": "SQL cell"}
_PLAIN_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_$]*\Z")
