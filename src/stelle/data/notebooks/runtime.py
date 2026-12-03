"""Open notebooks: the working copy, cell states and running cells.

`NotebookManager` is one per workspace. It lists, creates, renames and deletes
notebook files and applies cell proposals to them. A `NotebookSession` is one
open notebook: the text being edited, which may be ahead of the file, the
cache of cell outputs, a worker thread that runs cells one at a time, and the
Python kernel once a Python cell has run.

A cell's state is worked out from the cache each time it's asked for:

- fresh: there's an output for its current source and inputs, and nothing it
  read has run again since;
- stale: there isn't, or something it read has changed or run again;
- running: it's running or waiting its turn;
- error: it can't run (a cycle, an unknown cell), or its last run failed.
"""

import atexit
import contextlib
import difflib
import hashlib
import logging
import os
import queue
import re
import secrets
import shutil
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

import duckdb
import pyarrow as pa

from stelle.core import fileops
from stelle.core.actions import ActionContext
from stelle.core.errors import ErrorInfo, StelleError
from stelle.core.jobs import JobCancelled
from stelle.data.engine import BATCH_ROWS, DataEngine, engine_for, to_rows
from stelle.data.models import MCP_MAX_CHARS, Column
from stelle.data.notebooks.cache import InputRef, Output, OutputCache, OutputTable, new_run_id
from stelle.data.notebooks.document import Cell, Document, Prose, Segment, valid_cell_id
from stelle.data.notebooks.drafts import DraftStore
from stelle.data.notebooks.graph import Graph, Node, sql_tables
from stelle.data.notebooks.kernel import Kernel, KernelDied
from stelle.data.notebooks.models import (
    CellKind,
    CellOutput,
    CellRef,
    CellState,
    CellView,
    DeleteCell,
    EditNotebookIn,
    EditNotebookOut,
    EditOp,
    InsertCell,
    NotebookInfo,
    NotebookView,
    ProposalDiff,
    ProposeCellOut,
    SetData,
    SetId,
    SetSource,
)
from stelle.data.notebooks.sql import NotebookSql, ViewDef, schema_for
from stelle.data.results import ResultColumn, write_arrow_file

log = logging.getLogger(__name__)

_BAD_NAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
# Names Windows keeps for devices, with or without an extension.
_RESERVED = frozenset(
    ["CON", "PRN", "AUX", "NUL"] + [f"{d}{n}" for d in ("COM", "LPT") for n in range(1, 10)]
)
MCP_SOURCE_CHARS = 4_000
MCP_TEXT_CHARS = 2_000
MCP_PREVIEW_ROWS = 5


def check_notebook_name(name: str) -> str:
    """Names are file names without `.md`: no path separators, nothing Windows refuses."""
    bad = (
        not name
        or len(name) > 80
        or _BAD_NAME.search(name) is not None
        or name != name.strip()
        or name.startswith(".")
        or name.endswith(".")
        or name.split(".")[0].upper() in _RESERVED
    )
    if bad:
        raise StelleError(
            "invalid_notebook_name",
            f"{name!r} can't be a notebook name. Use up to 80 characters, without "
            "slashes or any of < > : \" | ? *, and don't start or end it with a dot or a space. "
            "Names Windows keeps for devices, such as CON and NUL, aren't allowed either.",
        )
    return name


def notebook_not_found(name: str) -> StelleError:
    return StelleError(
        "notebook_not_found",
        f"There's no notebook called {name!r}. List them with data_list_notebooks.",
    )


def cell_not_found(name: str, notebook: str) -> StelleError:
    return StelleError(
        "cell_not_found",
        f"There's no cell {name!r} in {notebook}. Read the notebook to see its cell ids.",
    )


@dataclass
class Ticket:
    """One request to run cells: what will run, in order, on the notebook as it was then."""

    id: str
    plan: list[str]
    document: Document
    graph: Graph
    done: threading.Event = field(default_factory=threading.Event)
    cancelled: bool = False
    _interrupts: list[Callable[[], None]] = field(default_factory=list[Callable[[], None]])
    _lock: threading.Lock = field(default_factory=threading.Lock)

    @property
    def labels(self) -> list[str]:
        return [self.graph.by_key[k].label for k in self.plan]

    def check(self) -> None:
        if self.cancelled:
            raise JobCancelled

    def on_interrupt(self, interrupt: Callable[[], None]) -> None:
        """Register how to stop what's running now. Runs at once if the ticket is cancelled."""
        with self._lock:
            if not self.cancelled:
                self._interrupts.append(interrupt)
                return
        interrupt()

    def clear_interrupts(self) -> None:
        with self._lock:
            self._interrupts.clear()

    def cancel(self) -> None:
        with self._lock:
            self.cancelled = True
            interrupts = list(self._interrupts)
        for interrupt in interrupts:
            try:
                interrupt()
            except Exception:
                log.exception("couldn't interrupt a running cell")


@dataclass
class _PythonRun:
    """The Python cell that is running, for requests its code makes."""

    ticket: Ticket
    node: Node
    reads: dict[str, InputRef] = field(default_factory=dict[str, InputRef])
    temp: list[Path] = field(default_factory=list[Path])


class NotebookSession:
    def __init__(self, manager: "NotebookManager", name: str) -> None:
        self.manager = manager
        self.name = name
        self.path = manager.path_of(name)
        self.schema = schema_for(name)
        self.cache = OutputCache(
            manager.cache_root / self.schema,
            max_bytes=manager.engine.settings.data.max_result_mb * 1024**2,
        )
        self._lock = threading.RLock()
        self._tickets: queue.Queue[Ticket | None] = queue.Queue()
        self._worker: threading.Thread | None = None
        self._current: Ticket | None = None
        self._active: dict[str, Literal["queued", "running"]] = {}
        self._notes: dict[str, str] = {}
        self._shown: dict[str, str] = {}
        """The output last shown for each cell, by cell key, for when it goes stale."""
        self._python: _PythonRun | None = None
        self._kernel: Kernel | None = None
        self._graph_cache: tuple[Document, frozenset[str] | None, Graph] | None = None
        self._disk: bytes | None = None
        self.conflict = False
        self.version = 1
        data = self._read_file()
        if data is None:
            raise notebook_not_found(name)
        self.saved: bytes | None = data
        self._stamp = self._stat()
        self.doc = Document.from_bytes(data)
        self._offered = manager.drafts.read(name, data)
        """A draft from before a restart, waiting for restore or discard. Drafting is paused
        until then, so new typing can't overwrite it."""

    # The file

    def _stat(self) -> tuple[int, int] | None:
        try:
            stat = self.path.stat()
        except OSError:
            return None
        return stat.st_mtime_ns, stat.st_size

    def _read_file(self) -> bytes | None:
        try:
            return self.path.read_bytes()
        except OSError:
            return None

    @property
    def unsaved(self) -> bool:
        return self.saved is None or self.doc.to_bytes() != self.saved

    def sync(self, *, force: bool = False) -> None:
        """Pick up a change to the file made outside this session.

        With no unsaved edits the file is read again. With unsaved edits the
        session is marked as in conflict and nothing is lost: `resolve` picks.
        """
        with self._lock:
            stamp = self._stat()
            if stamp == self._stamp and not force:
                return
            self._stamp = stamp
            data = self._read_file()
            if data == self.saved:
                return
            edited = self.unsaved
            if data is None:
                if not edited:
                    raise notebook_not_found(self.name)
                # Deleted under unsaved edits: saving writes it again.
                self.saved = None
                return
            if not edited:
                self.doc = self.doc.reload(data)
                self.saved = data
                self.version += 1
                return
            if self.doc.to_bytes() == data:
                self.saved = data
                return
            self._disk = data
            self.conflict = True

    def save(self) -> NotebookView:
        with self._lock:
            self.sync()
            if self.conflict:
                raise StelleError(
                    "notebook_changed",
                    f"{self.name} changed on disk while you were editing it. Choose which "
                    "version to keep, then save.",
                )
            data = self.doc.to_bytes()
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_name(f".{self.path.name}.{secrets.token_hex(4)}.tmp")
            try:
                tmp.write_bytes(data)
                fileops.replace(tmp, self.path)
            finally:
                tmp.unlink(missing_ok=True)
            self.saved = data
            self._stamp = self._stat()
            self._offered = None
            self.manager.drafts.remove(self.name)
            return self.view()

    def keep_draft(self) -> None:
        """Write the open copy to the draft, or remove the draft when nothing is unsaved."""
        with self._lock:
            if self._offered is not None:
                return
            if self.unsaved:
                self.manager.drafts.write(self.name, self.doc.to_bytes(), self.saved)
            else:
                self.manager.drafts.remove(self.name)

    def restore_draft(self) -> NotebookView:
        """Make the draft found at open the open copy. Unsaved until you save."""
        with self._lock:
            if self._offered is not None:
                data, _ = self._offered
                self._offered = None
                self.doc = self.doc.reload(data)
                self.version += 1
                self.keep_draft()
            return self.view()

    def discard_draft(self) -> NotebookView:
        """Throw away the draft found at open. Edits made since stay."""
        with self._lock:
            self._offered = None
            self.keep_draft()
            return self.view()

    def discard(self) -> NotebookView:
        """Throw away every unsaved edit and the draft, and go back to the file."""
        with self._lock:
            self._offered = None
            self.sync()
            data = self._disk if self.conflict and self._disk is not None else self.saved
            if data is None:
                data = self._read_file()
            if data is None:
                self.manager.drafts.remove(self.name)
                raise notebook_not_found(self.name)
            if self.doc.to_bytes() != data:
                self.doc = self.doc.reload(data)
                self.version += 1
            self.saved = data
            self._disk = None
            self.conflict = False
            self.manager.drafts.remove(self.name)
            return self.view()

    def resolve(self, keep: Literal["mine", "disk"]) -> NotebookView:
        """Settle a conflict: keep the unsaved edits, or take the file as it is on disk."""
        with self._lock:
            self.sync()
            if self.conflict and self._disk is not None:
                if keep == "disk":
                    self.doc = self.doc.reload(self._disk)
                    self.version += 1
                self.saved = self._disk
            self._disk = None
            self.conflict = False
            self.keep_draft()
            return self.view()

    # The graph and cell states

    def graph(self) -> Graph:
        with self._lock:
            try:
                known: frozenset[str] | None = self.manager.sql.known_tables()
            except (StelleError, duckdb.Error):
                known = None
            cached = self._graph_cache
            if cached is not None and cached[0] is self.doc and cached[1] == known:
                return cached[2]
            graph = Graph(self.doc, schema=self.schema, known_tables=known)
            self._graph_cache = (self.doc, known, graph)
            return graph

    def _ref(self, node: Node) -> InputRef:
        output = self.cache.get(node.content_key)
        run_id = output.run_id if output is not None and output.status == "ok" else None
        return InputRef(key=node.content_key, run_id=run_id)

    def _inputs_current(self, graph: Graph, node: Node, output: Output) -> bool:
        for key in node.reads:
            name = (graph.by_key[key].id or "").lower()
            if name not in output.inputs:
                return False
        for name, ref in output.inputs.items():
            other = graph.node_by_id(name)
            if other is None or other.content_key != ref.key:
                return False
            if self._ref(other).run_id != ref.run_id:
                return False
        return True

    def state(self, graph: Graph, node: Node) -> tuple[CellState, Output | None]:
        """A cell's state and the output to show with it.

        A cell whose source or inputs changed has no output for what it is now.
        It shows the last output it had, marked stale, until it runs again.
        """
        if node.problem is not None and node.key not in self._active:
            return "error", None
        if node.language == "vega-lite":
            if not node.reads:
                return "fresh", None
            return self.state(graph, graph.by_key[node.reads[0]])
        output = self.cache.get(node.content_key)
        if output is not None:
            self._shown[node.key] = output.key
        else:
            output = self.cache.get(self._shown.get(node.key))
        if node.key in self._active:
            return "running", output
        if output is None or output.key != node.content_key:
            return "stale", output
        if not self._inputs_current(graph, node, output):
            return "stale", output
        return ("error" if output.status == "error" else "fresh"), output

    # Views

    def view(self, *, mcp: bool = False) -> NotebookView:
        with self._lock:
            self.sync()
            graph = self.graph()
            cells = [
                self._cell_view(graph, segment, mcp=mcp)
                for segment in self.doc.segments
                if not (isinstance(segment, Prose) and segment.blank)
            ]
            kernel = self._kernel
            view = NotebookView(
                name=self.name,
                path=self.manager.relative(self.path),
                version=self.version,
                unsaved=self.unsaved,
                conflict=self.conflict,
                sql_schema=self.schema,
                kernel=(
                    "not_started"
                    if kernel is None or not kernel.alive
                    else "busy"
                    if kernel.busy
                    else "idle"
                ),
                running=bool(self._active),
                cells=cells,
            )
            if self.saved is None:
                view.note = "The file was deleted on disk. Save to write it again."
            if self._offered is not None and not mcp:
                view.draft = self._offered[1]
            if mcp:
                if view.unsaved:
                    view.note = (
                        "The web UI has edits to this notebook that aren't saved yet. This is "
                        "the open copy, which is ahead of the file."
                    )
                _cap_for_mcp(view)
            return view

    def cell_views(self, keys: list[str], *, mcp: bool) -> list[CellView]:
        with self._lock:
            graph = self.graph()
            views: list[CellView] = []
            for key in keys:
                with contextlib.suppress(KeyError):
                    views.append(self._cell_view(graph, self.doc.get(key), mcp=mcp))
            return views

    def _cell_view(self, graph: Graph, segment: Segment, *, mcp: bool) -> CellView:
        if isinstance(segment, Prose):
            return CellView(key=segment.key, kind="prose", source=_printable(segment.text))
        node = graph.by_key[segment.key]
        state, output = self.state(graph, node)
        kind: CellKind = "sql"
        if segment.language == "python":
            kind = "python"
        elif segment.language == "vega-lite":
            kind = "vega-lite"
        view = CellView(
            key=segment.key,
            kind=kind,
            id=segment.id,
            data=segment.data,
            source=_printable(segment.source),
            state=state,
            queued=self._active.get(segment.key) == "queued",
            note=self._notes.get(segment.key),
            reads=[CellRef(key=k, label=graph.by_key[k].label) for k in node.reads],
            read_by=[CellRef(key=k, label=graph.by_key[k].label) for k in node.read_by],
        )
        if node.problem is not None:
            view.error = ErrorInfo(code=node.problem.code, message=node.problem.message)
        elif kind == "vega-lite" and state == "error" and node.reads:
            label = graph.by_key[node.reads[0]].label
            view.error = ErrorInfo(
                code="blocked", message=f"`{label}` failed, so there's nothing to draw."
            )
        elif output is not None and output.status == "error" and state == "error":
            view.error = output.error
        if output is not None:
            view.output = self._output_view(output, stale=state == "stale", mcp=mcp)
        return view

    def _output_view(self, output: Output, *, stale: bool, mcp: bool) -> CellOutput:
        out = CellOutput(
            key=output.key,
            status=output.status,
            stale=stale,
            text=output.text,
            text_truncated=output.text_truncated,
            error=output.error,
            elapsed_seconds=output.elapsed_seconds,
            finished_at=output.finished_at,
        )
        if output.table is not None:
            out.row_count = output.table.total_rows
            out.columns = [Column(name=c.name, type=c.type) for c in output.table.columns]
            if mcp:
                page = self.cache.page(output.key, 0, MCP_PREVIEW_ROWS)
                if page is not None:
                    out.preview = to_rows(page, out.columns, offset=0, mcp=True).rows
        return out

    # Edits to the working copy

    def edit(self, args: EditNotebookIn) -> EditNotebookOut:
        with self._lock:
            self.sync()
            if args.version is not None and args.version != self.version:
                raise StelleError(
                    "notebook_changed",
                    f"{self.name} changed since this page loaded it, so the edit wasn't "
                    "applied. The page has the new version now: make the change again.",
                )
            doc = self.doc
            created: list[str] = []
            for op in args.ops:
                before = {s.key: s.raw for s in doc.segments}
                doc = self._apply(doc, op)
                if isinstance(op, InsertCell):
                    # New text next to prose joins it, so the cell to show is the one
                    # that changed, whether or not its key is new.
                    created += [
                        s.key
                        for s in doc.segments
                        if before.get(s.key) != s.raw and not (isinstance(s, Prose) and s.blank)
                    ]
            if doc is not self.doc:
                self.doc = doc
                self.version += 1
                self.keep_draft()
            return EditNotebookOut(notebook=self.view(), created=created)

    def _apply(self, doc: Document, op: EditOp) -> Document:
        try:
            if isinstance(op, SetSource):
                segment = doc.get(op.cell)
                if isinstance(segment, Cell):
                    return doc.set_source(op.cell, op.source)
                return doc.set_prose(op.cell, op.source)
            if isinstance(op, SetId):
                if op.id is not None:
                    _check_cell_id(op.id)
                return doc.set_id(op.cell, op.id)
            if isinstance(op, SetData):
                if op.data is not None:
                    _check_cell_id(op.data)
                return doc.set_data(op.cell, op.data)
            if isinstance(op, DeleteCell):
                return doc.delete(op.cell)
            index = 0 if op.after is None else doc.index_of(op.after) + 1
        except KeyError:
            raise cell_not_found(getattr(op, "cell", None) or "", self.name) from None
        if op.kind == "prose":
            if not op.source.strip():
                raise StelleError("invalid_cell", "A text cell needs some text. Write a line.")
            return doc.insert_prose(index, op.source)
        if op.id is not None:
            _check_cell_id(op.id)
        if op.data is not None:
            _check_cell_id(op.data)
        return doc.insert_cell(
            index,
            language=op.kind,
            source=op.source,
            cell_id=op.id or doc.unused_id(),
            data=op.data,
        )

    # Running

    def find(self, graph: Graph, cell: str) -> Node:
        """A cell by id, or by the key the UI uses."""
        node = graph.node_by_id(cell) or graph.by_key.get(cell)
        if node is None:
            raise cell_not_found(cell, self.name)
        return node

    def run(
        self,
        cell: str | None,
        scope: Literal["cell", "below", "all"],
        *,
        mcp: bool,
        python: bool = False,
    ) -> Ticket:
        """Queue cells to run and return the ticket to wait on.

        A run covers the cells asked for and every SQL cell that reads them.
        Python cells never run because something they read did. An MCP caller
        runs one cell: a SQL cell, or a Python cell when `python` is set.
        """
        with self._lock:
            self.sync()
            if mcp and self.unsaved:
                raise StelleError(
                    "notebook_unsaved",
                    f"{self.name} has unsaved edits in the web UI, so what would run isn't "
                    "what's in the file. Ask the user to save or discard them, then try again.",
                )
            graph = self.graph()
            targets: list[str]
            if scope == "all" and not mcp:
                targets = [n.key for n in graph.nodes if n.language in ("sql", "python")]
            else:
                if cell is None:
                    raise StelleError("cell_not_found", "Say which cell to run, by its id.")
                node = self.find(graph, cell)
                self._check_runnable(node, mcp=mcp, python=python, scope=scope)
                if scope == "cell":
                    targets = [node.key]
                else:
                    targets = [
                        n.key
                        for n in graph.nodes
                        if n.index >= node.index and n.language in ("sql", "python")
                    ]
            wanted = set(targets)
            wanted.update(k for k in graph.downstream(targets) if graph.by_key[k].language == "sql")
            plan = [k for k in graph.order if k in wanted and graph.by_key[k].runnable]
            ticket = Ticket(
                id=f"nbrun_{secrets.token_hex(6)}", plan=plan, document=self.doc, graph=graph
            )
            if not plan:
                ticket.done.set()
                return ticket
            for key in plan:
                self._active.setdefault(key, "queued")
                self._notes.pop(key, None)
            if self._worker is None or not self._worker.is_alive():
                self._worker = threading.Thread(
                    target=self._work, name=f"stelle-notebook-{self.schema}", daemon=True
                )
                self._worker.start()
            self._tickets.put(ticket)
            return ticket

    def _check_runnable(
        self, node: Node, *, mcp: bool, python: bool, scope: Literal["cell", "below", "all"]
    ) -> None:
        if node.language == "vega-lite":
            raise StelleError(
                "cell_not_runnable",
                f"`{node.label}` is a chart. It draws when the cell it reads has run, so run "
                "that cell.",
            )
        if scope == "cell" and node.problem is not None:
            raise StelleError("cell_not_runnable", node.problem.message)
        if not mcp:
            return
        if scope != "cell":
            raise StelleError(
                "cell_not_runnable",
                "MCP clients run one cell at a time. Call data_run_notebook_cell for each "
                "SQL cell; the SQL cells that read it run with it.",
            )
        if node.language == "python" and not python:
            raise StelleError(
                "cell_not_runnable",
                f"`{node.label}` is a Python cell. Use data_run_python_cell, which always "
                "asks the user first because it runs arbitrary code.",
            )
        if node.language != "python" and python:
            raise StelleError(
                "cell_not_runnable",
                f"`{node.label}` is a SQL cell. Use data_run_notebook_cell for it.",
            )

    def cancel(self) -> None:
        """Stop the running cell and drop everything queued behind it."""
        pending: list[Ticket] = []
        with contextlib.suppress(queue.Empty):
            while True:
                ticket = self._tickets.get_nowait()
                if ticket is not None:
                    pending.append(ticket)
        with self._lock:
            current = self._current
            for ticket in pending:
                ticket.cancelled = True
                for key in ticket.plan:
                    if current is None or key not in current.plan:
                        self._active.pop(key, None)
        for ticket in pending:
            ticket.done.set()
        if current is not None:
            current.cancel()

    def _work(self) -> None:
        while True:
            ticket = self._tickets.get()
            if ticket is None:
                return
            with self._lock:
                self._current = ticket
            try:
                if not ticket.cancelled:
                    self._execute(ticket)
            except Exception:
                log.exception("running cells of %s failed", self.name)
            finally:
                with self._lock:
                    self._current = None
                    queued = [t for t in list(self._tickets.queue) if t is not None]
                    waiting = {k for t in queued for k in t.plan}
                    for key in ticket.plan:
                        if key not in waiting:
                            self._active.pop(key, None)
                ticket.done.set()

    def _execute(self, ticket: Ticket) -> None:
        graph = ticket.graph
        sql_keys = [k for k in ticket.plan if graph.by_key[k].language == "sql"]
        define_errors: dict[str, StelleError] = {}
        if sql_keys:
            try:
                define_errors = self._define(graph, sql_keys)
            except StelleError as exc:
                define_errors = {k: exc for k in sql_keys}
        failed: set[str] = set()
        for key in ticket.plan:
            if ticket.cancelled:
                break
            node = graph.by_key[key]
            if any(r in failed for r in node.reads):
                # What it reads just failed. It stays stale until that's fixed.
                failed.add(key)
                with self._lock:
                    self._active.pop(key, None)
                continue
            with self._lock:
                self._active[key] = "running"
            if node.language == "sql":
                ok = self._run_sql(ticket, node, define_errors.get(key))
            else:
                ok = self._run_python(ticket, node)
            with self._lock:
                self._active.pop(key, None)
            if not ok:
                failed.add(key)
        current = {n.content_key for n in self.graph().nodes if n.content_key}
        self.cache.prune(current | {n.content_key for n in graph.nodes if n.content_key})

    def _define(self, graph: Graph, keys: list[str]) -> dict[str, StelleError]:
        """Make sure the views these SQL cells need are there. Returns failures by cell key."""
        needed = set(keys) | set(graph.upstream(keys))
        views: list[ViewDef] = []
        for key in graph.order:
            node = graph.by_key[key]
            if key in needed and node.language == "sql" and node.id and node.content_key:
                reads = tuple(graph.by_key[r].id or "" for r in node.reads)
                views.append(ViewDef(node.id, node.cell.source, node.content_key, reads))
        keep = [n.id for n in graph.nodes if n.language == "sql" and n.id]
        by_name = self.manager.sql.define(self.schema, views, keep)
        errors: dict[str, StelleError] = {}
        for name, error in by_name.items():
            node = graph.node_by_id(name)
            if node is None:
                continue
            errors[node.key] = error
            if node.key not in keys:
                # A cell this run reads but doesn't run: its failure still belongs on it.
                self._put_error(graph, node, error, time.monotonic())
        return errors

    def _inputs(self, graph: Graph, node: Node) -> dict[str, InputRef]:
        return {(graph.by_key[k].id or "").lower(): self._ref(graph.by_key[k]) for k in node.reads}

    def _put_error(
        self,
        graph: Graph,
        node: Node,
        error: StelleError,
        started: float,
        text: str | None = None,
        inputs: dict[str, InputRef] | None = None,
    ) -> None:
        assert node.content_key is not None
        self.cache.put(
            Output(
                key=node.content_key,
                run_id=new_run_id(),
                status="error",
                language=node.language,
                cell_id=node.id,
                inputs=self._inputs(graph, node) if inputs is None else inputs,
                finished_at=datetime.now(UTC),
                elapsed_seconds=round(time.monotonic() - started, 3),
                error=ErrorInfo(
                    code=error.code,
                    message=self.manager.engine.redactor.redact_text(error.message),
                ),
                text=text,
            )
        )

    def _cancelled(self, node: Node, note: str = "Cancelled.") -> bool:
        with self._lock:
            self._notes[node.key] = note
        return False

    def _run_sql(self, ticket: Ticket, node: Node, define_error: StelleError | None) -> bool:
        graph = ticket.graph
        started = time.monotonic()
        assert node.content_key is not None
        if define_error is not None:
            self._put_error(graph, node, define_error, started)
            return False
        inputs = self._inputs(graph, node)
        try:
            ticket.check()
            table = self.manager.sql.run_to_cache(
                node.cell.source,
                self.schema,
                self.cache,
                node.content_key,
                check=ticket.check,
                on_cursor=ticket.on_interrupt,
            )
        except JobCancelled:
            return self._cancelled(node)
        except StelleError as exc:
            if ticket.cancelled:
                return self._cancelled(node)
            self._put_error(graph, node, exc, started, inputs=inputs)
            return False
        finally:
            ticket.clear_interrupts()
        self.cache.put(
            Output(
                key=node.content_key,
                run_id=new_run_id(),
                status="ok",
                language="sql",
                cell_id=node.id,
                inputs=inputs,
                finished_at=datetime.now(UTC),
                elapsed_seconds=round(time.monotonic() - started, 3),
                table=table,
            )
        )
        return True

    # Python cells

    def _start_kernel(self) -> Kernel:
        with self._lock:
            kernel = self._kernel
            if kernel is not None and kernel.alive:
                return kernel
            if kernel is not None:
                kernel.stop()
            kernel = Kernel(
                self.manager.workspace_root, self.cache.folder / "kernel.log", self._serve
            )
            self._kernel = kernel
        kernel.start()
        return kernel

    def _drop_kernel(self) -> None:
        with self._lock:
            kernel, self._kernel = self._kernel, None
        if kernel is not None:
            kernel.stop()

    def _run_python(self, ticket: Ticket, node: Node) -> bool:
        graph = ticket.graph
        started = time.monotonic()
        assert node.content_key is not None
        try:
            kernel = self._start_kernel()
        except StelleError as exc:
            self._drop_kernel()
            self._put_error(graph, node, exc, started)
            return False
        run = _PythonRun(ticket, node, reads=self._inputs(graph, node))
        self._python = run
        frame = self.cache.temp_path(".arrows")
        ticket.on_interrupt(kernel.interrupt)
        try:
            result = kernel.run(
                node.cell.source,
                label=node.label,
                table_path=frame,
                cancelled=lambda: ticket.cancelled,
            )
        except KernelDied as exc:
            tail = kernel.log_tail()
            self._drop_kernel()
            if ticket.cancelled:
                return self._cancelled(
                    node, "Cancelled. The cell didn't stop, so its Python kernel was restarted."
                )
            code = "" if exc.exit_code is None else f" (exit code {exc.exit_code})"
            error = StelleError(
                "kernel_failed",
                f"The Python kernel stopped while this cell was running{code}, and its "
                "variables are gone. Run the cell again to start a new one.",
            )
            self._put_error(graph, node, error, started, text=tail or None, inputs=run.reads)
            return False
        finally:
            ticket.clear_interrupts()
            self._python = None
            for path in run.temp:
                path.unlink(missing_ok=True)
        if result.status == "interrupted":
            frame.unlink(missing_ok=True)
            return self._cancelled(node)
        text = result.text
        if result.status == "error":
            frame.unlink(missing_ok=True)
            error = StelleError(
                "python_error", f"{result.error_type}: {result.error_message}".rstrip(": ")
            )
            full = text + ("\n" if text and not text.endswith("\n") else "")
            self._put_error(
                graph, node, error, started, text=full + (result.traceback or ""), inputs=run.reads
            )
            return False
        table: OutputTable | None = None
        if result.table_path is not None:
            try:
                table = self._store_frame(node.content_key, result.table_path)
            except (duckdb.Error, pa.ArrowException, OSError) as exc:
                text += (
                    f"\nStelle couldn't show the result as a table ({_first_line(exc)}). "
                    "Columns of mixed types are the usual cause.\n"
                )
        self.cache.put(
            Output(
                key=node.content_key,
                run_id=new_run_id(),
                status="ok",
                language="python",
                cell_id=node.id,
                inputs=run.reads,
                finished_at=datetime.now(UTC),
                elapsed_seconds=round(time.monotonic() - started, 3),
                text=text or None,
                text_truncated=result.truncated,
                table=table,
            )
        )
        return True

    def _store_frame(self, key: str, path: Path) -> OutputTable:
        """Turn the Arrow stream a cell's DataFrame was written as into a cached table.

        It goes through an in-memory DuckDB, so column types read the same as
        a SQL cell's and anything DuckDB can't hold fails here, not in the grid.
        """
        con = duckdb.connect(":memory:")
        try:
            with pa.OSFile(str(path), "rb") as source:
                relation = con.from_arrow(pa.ipc.open_stream(source))
                columns = [
                    ResultColumn(name=n, type=str(t))
                    for n, t in zip(relation.columns, relation.types, strict=True)
                ]
                return self.cache.write_table(key, relation.to_arrow_reader(BATCH_ROWS), columns)
        finally:
            con.close()
            path.unlink(missing_ok=True)

    def _serve(self, call: str, args: dict[str, Any]) -> dict[str, Any]:
        """Answer `stelle.sql` and `stelle.cell` from the Python cell that is running."""
        run = self._python
        if run is None:
            raise StelleError(
                "cell_not_runnable", "No cell is running, so there's nothing to read."
            )
        if call == "sql":
            return {"path": str(self._serve_sql(run, str(args.get("sql") or "")))}
        if call == "cell":
            return {"path": str(self._serve_cell(run, str(args.get("name") or "")))}
        raise StelleError("cell_not_runnable", f"The kernel asked for {call!r}, which isn't known.")

    def _serve_sql(self, run: _PythonRun, sql: str) -> Path:
        graph = run.ticket.graph
        nodes: list[Node] = []
        for table in sql_tables(sql):
            if table.database is not None:
                continue
            if table.schema is not None and table.schema.lower() != self.schema:
                continue
            node = graph.node_by_id(table.name)
            if node is not None and node.language == "sql" and node.problem is None:
                nodes.append(node)
        if nodes:
            errors = self._define(graph, [n.key for n in nodes])
            for node in nodes:
                if node.key in errors:
                    raise errors[node.key]
                run.reads[(node.id or "").lower()] = self._ref(node)
        path = self.cache.temp_path(".arrow")
        run.temp.append(path)
        self.manager.sql.run(
            sql,
            self.schema,
            write=lambda reader, columns: write_arrow_file(
                path, reader, run.ticket.check, max_bytes=self.cache.max_bytes
            ),
            on_cursor=run.ticket.on_interrupt,
        )
        return path

    def _serve_cell(self, run: _PythonRun, name: str) -> Path:
        graph = run.ticket.graph
        node = graph.node_by_id(name)
        if node is None:
            raise cell_not_found(name, self.name)
        if node.key == run.node.key:
            raise StelleError("cell_not_runnable", f"`{name}` is this cell. It can't read itself.")
        if node.problem is not None:
            raise StelleError("cell_not_runnable", node.problem.message)
        if node.language == "vega-lite" or node.content_key is None:
            raise StelleError(
                "cell_not_runnable", f"`{name}` is a chart, so it has no result to read."
            )
        if node.language == "sql":
            state, output = self.state(graph, node)
            if state != "fresh" or output is None or output.table is None:
                errors = self._define(graph, [node.key])
                self._run_sql(run.ticket, node, errors.get(node.key))
                # The cell's own interrupt went with the query's: put it back.
                kernel = self._kernel
                if kernel is not None:
                    run.ticket.on_interrupt(kernel.interrupt)
                output = self.cache.get(node.content_key)
            if output is None or output.status != "ok" or output.table is None:
                message = output.error.message if output and output.error else "It didn't run."
                raise StelleError("query_failed", f"`{name}` failed: {message}")
        else:
            output = self.cache.get(node.content_key)
            if output is None or output.status != "ok":
                raise StelleError(
                    "cell_not_runnable",
                    f"`{name}` hasn't run since it last changed. Run it, then run this cell again.",
                )
            if output.table is None:
                raise StelleError(
                    "cell_not_runnable",
                    f"`{name}` didn't end with a DataFrame, so there's no table to read. "
                    "Make the frame its last line.",
                )
        run.reads[name.lower()] = InputRef(key=node.content_key, run_id=output.run_id)
        return self.cache.table_path(node.content_key)

    # Closing

    def close(self) -> None:
        """Stop running cells and the kernel. The working copy stays until the server stops."""
        self.cancel()
        self._drop_kernel()

    def shutdown(self) -> None:
        self.close()
        self._tickets.put(None)

    @property
    def kernel_pid(self) -> int | None:
        kernel = self._kernel
        return kernel.pid if kernel is not None and kernel.alive else None


def _check_cell_id(value: str) -> None:
    if not valid_cell_id(value):
        raise StelleError(
            "invalid_cell",
            f"{value!r} can't be a cell id. Use letters, digits and underscores, starting "
            "with a letter or an underscore.",
        )


def _printable(text: str) -> str:
    """Text safe to send as JSON: bytes that weren't UTF-8 show as the replacement character."""
    return text.encode("utf-8", errors="replace").decode("utf-8") if _has_surrogate(text) else text


def _has_surrogate(text: str) -> bool:
    return any("\ud800" <= ch <= "\udfff" for ch in text)


def _first_line(exc: BaseException) -> str:
    lines = str(exc).strip().splitlines()
    return lines[0] if lines else type(exc).__name__


def _cap_for_mcp(view: NotebookView) -> None:
    """Keep what an MCP client gets under the size cap: previews go first, then long text."""
    cut = False
    for cell in view.cells:
        if len(cell.source) > MCP_SOURCE_CHARS:
            cell.source = cell.source[:MCP_SOURCE_CHARS] + "…"
            cut = True
        if cell.output is not None and cell.output.text and len(cell.output.text) > MCP_TEXT_CHARS:
            cell.output.text = cell.output.text[:MCP_TEXT_CHARS] + "…"
            cell.output.text_truncated = True

    def size() -> int:
        return len(view.model_dump_json())

    steps: list[Callable[[CellView], bool]] = [
        lambda c: _drop(c, "preview"),
        lambda c: _drop(c, "text"),
        lambda c: _drop(c, "columns"),
        _shorten,
    ]
    for step in steps:
        for cell in reversed(view.cells):
            if size() <= MCP_MAX_CHARS:
                break
            cut = step(cell) or cut
    if cut:
        extra = (
            f"Some sources and outputs are cut to keep this under {MCP_MAX_CHARS:,} characters. "
            "Query a SQL cell's view with data_query to see its rows."
        )
        view.note = f"{view.note} {extra}" if view.note else extra


def _drop(cell: CellView, name: Literal["preview", "text", "columns"]) -> bool:
    if cell.output is None or getattr(cell.output, name) is None:
        return False
    setattr(cell.output, name, None)
    return True


def _shorten(cell: CellView) -> bool:
    if len(cell.source) <= 200:
        return False
    cell.source = cell.source[:200] + "…"
    return True


class NotebookManager:
    """The notebooks of one workspace."""

    def __init__(self, engine: DataEngine) -> None:
        self.engine = engine
        self.workspace_root = engine.workspace.root
        self.folder = engine.workspace.notebooks
        self.cache_root = engine.workspace.cache_dir / "notebooks"
        self.sql = NotebookSql(engine)
        self.drafts = DraftStore(engine.workspace.state / "drafts")
        self._sessions: dict[str, NotebookSession] = {}
        self._lock = threading.RLock()

    def relative(self, path: Path) -> str:
        return path.relative_to(self.workspace_root).as_posix()

    def path_of(self, name: str) -> Path:
        check_notebook_name(name)
        path = self.folder / f"{name}.md"
        if path.parent != self.folder:
            raise notebook_not_found(name)
        return path

    # Files

    def list(self) -> list[NotebookInfo]:
        infos: list[NotebookInfo] = []
        if not self.folder.is_dir():
            return infos
        for path in sorted(self.folder.glob("*.md"), key=lambda p: p.stem.lower()):
            if not path.is_file() or path.name.startswith("."):
                continue
            try:
                check_notebook_name(path.stem)
                stat = path.stat()
                data = path.read_bytes()
            except (StelleError, OSError):
                continue
            session = self._sessions.get(path.stem)
            doc = session.doc if session is not None else Document.from_bytes(data)
            infos.append(
                NotebookInfo(
                    name=path.stem,
                    path=self.relative(path),
                    modified_at=datetime.fromtimestamp(stat.st_mtime, UTC),
                    size_bytes=stat.st_size,
                    cells=len(doc.cells),
                    unsaved=session.unsaved if session is not None else False,
                )
            )
        return infos

    def create(self, name: str, text: str | None = None) -> NotebookInfo:
        path = self.path_of(name)
        if path.exists():
            raise StelleError(
                "notebook_exists",
                f"There's already a notebook called {name!r}. Pick another name.",
            )
        self.folder.mkdir(parents=True, exist_ok=True)
        path.write_bytes((f"# {name}\n" if text is None else text).encode("utf-8"))
        return next(info for info in self.list() if info.name == name)

    def rename(self, name: str, new_name: str) -> NotebookInfo:
        """Rename the file. Cached outputs and the open copy move with it; its views are remade
        under the new schema the next time a cell runs."""
        source = self.path_of(name)
        target = self.path_of(new_name)
        if not source.is_file():
            raise notebook_not_found(name)
        if target.exists():
            raise StelleError(
                "notebook_exists",
                f"There's already a notebook called {new_name!r}. Pick another name.",
            )
        with self._lock:
            session = self._sessions.pop(name, None)
        unsaved: bytes | None = None
        if session is not None:
            if session.unsaved:
                unsaved = session.doc.to_bytes()
            session.shutdown()
        os.replace(source, target)
        old_cache = self.cache_root / schema_for(name)
        new_cache = self.cache_root / schema_for(new_name)
        if old_cache.is_dir() and not new_cache.exists():
            with contextlib.suppress(OSError):
                os.replace(old_cache, new_cache)
        with contextlib.suppress(StelleError):
            self.sql.drop_schema(schema_for(name))
        if unsaved is not None:
            # Carry the unsaved edits over to the renamed notebook's open copy.
            self.drafts.remove(name)
            renamed = self.session(new_name)
            renamed.doc = renamed.doc.reload(unsaved)
            renamed.version += 1
            renamed.keep_draft()
        else:
            self.drafts.rename(name, new_name)
        return next(info for info in self.list() if info.name == new_name)

    def delete(self, name: str) -> None:
        path = self.path_of(name)
        if not path.is_file():
            raise notebook_not_found(name)
        with self._lock:
            session = self._sessions.pop(name, None)
        if session is not None:
            session.shutdown()
        path.unlink()
        self.drafts.remove(name)
        shutil.rmtree(self.cache_root / schema_for(name), ignore_errors=True)
        with contextlib.suppress(StelleError):
            self.sql.drop_schema(schema_for(name))

    # Sessions

    def session(self, name: str) -> NotebookSession:
        """The open notebook, opened now if it wasn't."""
        with self._lock:
            session = self._sessions.get(name)
            if session is None:
                session = NotebookSession(self, name)
                self._sessions[name] = session
        try:
            session.sync()
        except StelleError:
            with self._lock:
                if self._sessions.get(name) is session:
                    del self._sessions[name]
            session.shutdown()
            raise
        return session

    def open_session(self, name: str) -> NotebookSession | None:
        with self._lock:
            return self._sessions.get(name)

    def close_notebook(self, name: str) -> None:
        """The notebook left the screen: stop its kernel. Unsaved edits are kept."""
        session = self.open_session(check_notebook_name(name))
        if session is not None:
            session.close()

    def close(self) -> None:
        with self._lock:
            sessions = list(self._sessions.values())
            self._sessions.clear()
        for session in sessions:
            session.shutdown()
        self.sql.close()

    # Proposals

    def proposal(
        self,
        notebook: str,
        *,
        cell: str | None,
        language: str,
        source: str,
        after: str | None,
        data: str | None,
    ) -> tuple[Path, bytes | None, Document, str | None, Literal["added", "changed", "unchanged"]]:
        """Work out what a proposed cell does to the file. Writes nothing."""
        result = self._proposal(
            notebook, cell=cell, language=language, source=source, after=after, data=data
        )
        _, before, changed, _, _ = result
        if language != "python" and python_cells(before) != python_cells(changed.to_bytes()):
            # Only the always-asking Python actions may add or change Python code.
            raise StelleError(
                "invalid_cell",
                "This proposal would add or change a Python cell, which only "
                "data_propose_python_cell can do. Take the ```python fence out of the text.",
            )
        return result

    def _proposal(
        self,
        notebook: str,
        *,
        cell: str | None,
        language: str,
        source: str,
        after: str | None,
        data: str | None,
    ) -> tuple[Path, bytes | None, Document, str | None, Literal["added", "changed", "unchanged"]]:
        path = self.path_of(notebook)
        before = path.read_bytes() if path.is_file() else None
        doc = Document.from_bytes(before if before is not None else f"# {notebook}\n".encode())
        if cell is not None:
            _check_cell_id(cell)
        if data is not None:
            _check_cell_id(data)

        def position() -> int:
            if after is None:
                return len(doc.segments)
            anchor = doc.cell_by_id(after)
            if anchor is None:
                raise cell_not_found(after, notebook)
            return doc.index_of(anchor.key) + 1

        if language == "markdown":
            if not source.strip():
                raise StelleError("invalid_cell", "A prose proposal needs some text.")
            return path, before, doc.insert_prose(position(), source), None, "added"
        existing = doc.cell_by_id(cell) if cell is not None else None
        if existing is None:
            cell_id = cell or doc.unused_id()
            changed = doc.insert_cell(
                position(), language=language, source=source, cell_id=cell_id, data=data
            )
            return path, before, changed, cell_id, "added"
        if (existing.language == "python") != (language == "python"):
            tool = (
                "data_propose_python_cell" if existing.language == "python" else "data_propose_cell"
            )
            raise StelleError(
                "invalid_cell",
                f"`{existing.id}` is a {_KIND_NAMES[existing.language]}. Change it with {tool}, "
                "or pick a new id to add a cell.",
            )
        changed = doc.set_source(existing.key, source)
        if existing.language != language:
            changed = changed.set_language(existing.key, language)
        if data is not None:
            changed = changed.set_data(existing.key, data)
        kind: Literal["changed", "unchanged"] = (
            "changed" if before is None or changed.to_bytes() != before else "unchanged"
        )
        return path, before, changed, existing.id, kind

    def write_file(self, notebook: str, data: bytes) -> str | None:
        """Write a notebook's file and let its open copy pick the change up.

        Returns a note for the caller when the web UI holds unsaved edits, since
        the user then has to pick which version to keep.
        """
        path = self.path_of(notebook)
        self.folder.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f".{path.name}.{secrets.token_hex(4)}.tmp")
        try:
            tmp.write_bytes(data)
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)
        session = self.open_session(notebook)
        if session is not None:
            with contextlib.suppress(StelleError):
                session.sync(force=True)
            if session.conflict:
                return (
                    "The web UI has unsaved edits to this notebook. The user will be "
                    "asked which version to keep."
                )
        return None

    def proposal_diff(
        self,
        notebook: str,
        *,
        cell: str | None,
        language: str,
        source: str,
        after: str | None,
        data: str | None,
    ) -> ProposalDiff:
        path = self.path_of(notebook)
        try:
            _, before, doc, _, change = self.proposal(
                notebook, cell=cell, language=language, source=source, after=after, data=data
            )
        except StelleError as exc:
            return ProposalDiff(
                notebook=notebook,
                path=self.relative(path),
                change="unchanged",
                creates_notebook=not path.is_file(),
                diff="",
                error=exc.info(),
            )
        return ProposalDiff(
            notebook=notebook,
            path=self.relative(path),
            change=change,
            creates_notebook=before is None,
            diff=unified_diff(before, doc.to_bytes(), self.relative(path)),
        )

    def propose(
        self,
        notebook: str,
        *,
        cell: str | None,
        language: str,
        source: str,
        after: str | None,
        data: str | None,
    ) -> ProposeCellOut:
        """Add or change one cell in the notebook's file."""
        path, before, doc, cell_id, change = self.proposal(
            notebook, cell=cell, language=language, source=source, after=after, data=data
        )
        after_bytes = doc.to_bytes()
        diff = unified_diff(before, after_bytes, self.relative(path))
        note: str | None = None
        if change != "unchanged" or before is None:
            note = self.write_file(notebook, after_bytes)
        return ProposeCellOut(
            notebook=notebook,
            path=self.relative(path),
            cell=cell_id,
            change=change,
            created_notebook=before is None,
            diff=diff,
            sha256=hashlib.sha256(after_bytes).hexdigest(),
            note=note,
        )


def python_cells(data: bytes | None) -> list[tuple[str | None, str]]:
    """The Python cells a file holds, as Stelle reads it: id and source, in order."""
    if data is None:
        return []
    return [(c.id, c.source) for c in Document.from_bytes(data).cells if c.language == "python"]


_KIND_NAMES = {"python": "Python cell", "sql": "SQL cell", "vega-lite": "chart"}


def unified_diff(before: bytes | None, after: bytes, path: str) -> str:
    """The change to a notebook file as a unified diff, with three lines of context."""
    old = (before or b"").decode("utf-8", errors="replace").splitlines()
    new = after.decode("utf-8", errors="replace").splitlines()
    lines = difflib.unified_diff(
        old,
        new,
        fromfile="/dev/null" if before is None else f"a/{path}",
        tofile=f"b/{path}",
        lineterm="",
    )
    return "\n".join(lines)


# Managers per workspace

_managers: dict[Path, NotebookManager] = {}
_managers_lock = threading.Lock()


def manager_for(ctx: ActionContext) -> NotebookManager:
    """The notebook manager for the action's workspace, created on first use."""
    engine = engine_for(ctx)
    root = engine.workspace.root
    with _managers_lock:
        manager = _managers.get(root)
        if manager is None or manager.engine is not engine:
            manager = NotebookManager(engine)
            _managers[root] = manager

            def forget(root: Path = root, manager: NotebookManager = manager) -> None:
                with _managers_lock:
                    if _managers.get(root) is manager:
                        del _managers[root]
                manager.close()

            engine.on_close(forget)
        return manager


@atexit.register
def _stop_kernels() -> None:
    """Kernels also exit when their stdin closes. This just makes it prompt."""
    with _managers_lock:
        managers = list(_managers.values())
    for manager in managers:
        for session in list(manager._sessions.values()):  # pyright: ignore[reportPrivateUsage]
            with contextlib.suppress(Exception):
                session._drop_kernel()  # pyright: ignore[reportPrivateUsage]
