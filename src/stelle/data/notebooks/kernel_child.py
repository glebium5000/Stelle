"""The Python kernel process. One runs per open notebook.

Stelle starts this file as a script, so it imports nothing from the `stelle`
package to run. It reads requests as JSON lines on stdin and answers on
stdout. Code from cells runs on the main thread in one namespace that lasts
as long as the process, so a later cell sees what an earlier one defined.

Inside a cell, `stelle.sql("...")` and `stelle.cell("name")` ask the server
for rows. The server runs the query read-only and hands back the path of an
Arrow file, which this process reads into a pandas or Polars frame.
"""

import ast
import importlib
import importlib.metadata
import importlib.util
import json
import linecache
import os
import queue
import signal
import sys
import threading
import traceback
from typing import Any, BinaryIO, cast

MAX_TEXT = 200_000
FRAMES = ("pandas", "polars", "arrow")


class Channel:
    """JSON lines to and from the server."""

    def __init__(self, reader: BinaryIO, writer: BinaryIO) -> None:
        self._reader = reader
        self._writer = writer
        self._lock = threading.Lock()
        self.inbox: queue.Queue[dict[str, Any]] = queue.Queue()
        self._main = threading.main_thread().ident
        # Which run the main thread has, whether its code has started, and runs to stop
        # the moment they start. An interrupt can arrive before the code does.
        self._state = threading.Lock()
        self._current: str | None = None
        self._running = False
        self._stop: set[str] = set()

    def send(self, message: dict[str, Any]) -> None:
        # The blank line first means a line cut short by an interrupt can't run into this one.
        data = b"\n" + json.dumps(message).encode("utf-8") + b"\n"
        while True:
            try:
                with self._lock:
                    self._writer.write(data)
                    self._writer.flush()
                return
            except KeyboardInterrupt:
                continue

    def listen(self) -> None:
        """Read messages until the server goes away, then end the process with it."""
        try:
            for line in self._reader:
                try:
                    message = json.loads(line)
                except ValueError:
                    continue
                kind = message.get("type")
                if kind == "interrupt":
                    self._interrupt(str(message.get("run") or ""))
                elif kind == "shutdown":
                    break
                else:
                    self.inbox.put(message)
        finally:
            os._exit(0)

    def take(self, run: str) -> bool:
        """The main thread has this run. False if it was already told to stop."""
        with self._state:
            self._current = run
            if run in self._stop:
                self._stop.discard(run)
                return False
            return True

    def code_starts(self) -> None:
        """Called right before a cell's code runs. Raises if the run was stopped meanwhile."""
        with self._state:
            if self._current is not None and self._current in self._stop:
                self._stop.discard(self._current)
                raise KeyboardInterrupt
            self._running = True

    def code_ends(self) -> None:
        with self._state:
            self._running = False

    def done(self, run: str) -> None:
        with self._state:
            self._current = None
            self._running = False
            self._stop.discard(run)
            if len(self._stop) > 100:
                self._stop.clear()

    def _interrupt(self, run: str) -> None:
        with self._state:
            if self._current != run or not self._running:
                # Not started yet, or over already. Remembered, so a run that is about to
                # start stops at once. One that is over never matches again.
                self._stop.add(run)
                return
        if hasattr(signal, "pthread_kill") and self._main is not None:
            # A real signal, so a sleep or a blocking read is woken up too.
            signal.pthread_kill(self._main, signal.SIGINT)
        elif sys.platform == "win32":
            # raise() runs Python's C-level SIGINT handler in this thread. It marks the
            # signal for the main thread and sets the event a sleep there waits on.
            # _thread.interrupt_main() only does the first, so a sleep would run on.
            signal.raise_signal(signal.SIGINT)
        else:
            import _thread

            _thread.interrupt_main()


class Capture:
    """Stands in for stdout and stderr while a cell runs. Keeps the first `MAX_TEXT` characters."""

    encoding = "utf-8"

    def __init__(self) -> None:
        self.parts: list[str] = []
        self.size = 0
        self.truncated = False

    def write(self, text: str) -> int:
        if not isinstance(text, str):  # pyright: ignore[reportUnnecessaryIsInstance]
            text = str(text)
        room = MAX_TEXT - self.size
        if room <= 0:
            self.truncated = self.truncated or bool(text)
        else:
            kept = text[:room]
            self.parts.append(kept)
            self.size += len(kept)
            self.truncated = self.truncated or len(text) > room
        return len(text)

    def flush(self) -> None:
        pass

    def isatty(self) -> bool:
        return False

    def writable(self) -> bool:
        return True

    def text(self) -> str:
        return "".join(self.parts)


class Api:
    """What cells reach as `stelle`."""

    def __init__(self, channel: Channel) -> None:
        self._channel = channel
        self._next = 0
        self.frame: str | None = None
        """The kind of frame `sql` and `cell` return: pandas, polars or arrow."""

    def sql(self, query: str, *, frame: str | None = None) -> Any:
        """Run one read-only SQL statement and return its rows as a frame."""
        if not isinstance(query, str):  # pyright: ignore[reportUnnecessaryIsInstance]
            raise TypeError("stelle.sql takes the SQL as a string")
        return self._load(self._ask("sql", sql=query), frame)

    def cell(self, name: str, *, frame: str | None = None) -> Any:
        """Return another cell's result as a frame."""
        if not isinstance(name, str):  # pyright: ignore[reportUnnecessaryIsInstance]
            raise TypeError("stelle.cell takes the cell's id as a string")
        return self._load(self._ask("cell", name=name), frame)

    def _ask(self, call: str, **args: Any) -> dict[str, Any]:
        self._next += 1
        request = self._next
        self._channel.send({"type": "request", "id": request, "call": call, **args})
        while True:
            reply = self._channel.inbox.get()
            if reply.get("type") == "reply" and reply.get("id") == request:
                break
        if not reply.get("ok"):
            error: dict[str, Any] = reply.get("error") or {}
            raise StelleError(str(error.get("message") or "The request failed."))
        return reply

    def _load(self, reply: dict[str, Any], frame: str | None) -> Any:
        pa = importlib.import_module("pyarrow")
        with pa.OSFile(reply["path"], "rb") as source:
            table = pa.ipc.open_file(source).read_all()
        kind = frame or self.frame or default_frame()
        if kind == "arrow":
            return table
        if kind == "polars":
            return importlib.import_module("polars").from_arrow(table)
        if kind == "pandas":
            return to_pandas(pa, table)
        raise ValueError(f"frame has to be one of {', '.join(FRAMES)}, not {kind!r}")


class StelleError(Exception):
    """The server refused a request from a cell, or the query failed."""


def default_frame() -> str:
    for name in ("pandas", "polars"):
        if importlib.util.find_spec(name) is not None:
            return name
    return "arrow"


def to_pandas(pa: Any, table: Any) -> Any:
    """A pandas frame, with decimals as floats the way DuckDB's own `.df()` gives them."""
    columns: list[Any] = []
    for column in table.columns:
        if pa.types.is_decimal(column.type):
            column = column.cast(pa.float64())
        columns.append(column)
    return pa.Table.from_arrays(columns, names=table.column_names).to_pandas()


def as_arrow(value: Any) -> Any:
    """The value as an Arrow table if it's a frame Stelle can show, else None."""
    module = type(value).__module__.split(".")[0]
    name = type(value).__name__
    if module == "pandas" and name in ("DataFrame", "Series"):
        pa = importlib.import_module("pyarrow")
        frame = value.to_frame() if name == "Series" else value
        frame = frame.copy(deep=False)
        frame.columns = [str(c) for c in frame.columns]
        return pa.Table.from_pandas(frame, preserve_index=None)
    if module == "polars" and name in ("DataFrame", "LazyFrame"):
        frame = value.collect() if name == "LazyFrame" else value
        return frame.to_arrow()
    if module == "pyarrow" and name == "Table":
        return value
    return None


def write_table(table: Any, path: str) -> int:
    pa = importlib.import_module("pyarrow")
    with pa.OSFile(path, "wb") as sink, pa.ipc.new_stream(sink, table.schema) as writer:
        writer.write_table(table)
    return int(table.num_rows)


def format_error(exc: BaseException, filename: str) -> dict[str, str]:
    """The exception with a traceback that starts at the cell, not inside the kernel."""
    frames = traceback.extract_tb(exc.__traceback__)
    start = next((i for i, f in enumerate(frames) if f.filename == filename), len(frames))
    lines = ["Traceback (most recent call last):\n"] if frames[start:] else []
    lines += traceback.format_list(frames[start:])
    lines += traceback.format_exception_only(type(exc), exc)
    return {
        "type": type(exc).__name__,
        "message": str(exc),
        "traceback": "".join(lines)[:MAX_TEXT],
    }


def execute(message: dict[str, Any], namespace: dict[str, Any], channel: Channel) -> dict[str, Any]:
    """Run one cell and say how it went."""
    source = str(message.get("source") or "")
    filename = f"<{message.get('label') or 'cell'}>"
    capture = Capture()
    result: dict[str, Any] = {"type": "done", "run": message.get("run"), "status": "ok"}
    lines = source.splitlines(keepends=True)
    linecache.cache[filename] = (len(source), None, lines, filename)
    value: Any = None
    stdout, stderr = sys.stdout, sys.stderr
    try:
        sys.stdout = sys.stderr = cast(Any, capture)
        try:
            channel.code_starts()
            tree = ast.parse(source, filename, "exec")
            last: ast.Expression | None = None
            if tree.body and isinstance(tree.body[-1], ast.Expr):
                last = ast.Expression(cast(ast.Expr, tree.body.pop()).value)
            exec(compile(tree, filename, "exec"), namespace)
            if last is not None:
                value = eval(compile(last, filename, "eval"), namespace)
        finally:
            channel.code_ends()
            sys.stdout, sys.stderr = stdout, stderr
    except KeyboardInterrupt:
        result["status"] = "interrupted"
    except SystemExit:
        pass
    except BaseException as exc:
        result["status"] = "error"
        result["error"] = format_error(exc, filename)
    if result["status"] == "ok" and value is not None:
        namespace["_"] = value
        try:
            table = as_arrow(value)
            if table is not None:
                rows = write_table(table, str(message["table_path"]))
                result["table"] = {"path": message["table_path"], "rows": rows}
            else:
                capture.write(repr(value) + "\n")
        except KeyboardInterrupt:
            result["status"] = "interrupted"
        except Exception as exc:
            capture.write(repr(value) + "\n")
            capture.write(
                f"\nStelle couldn't show this as a table ({type(exc).__name__}: {exc}). "
                "Columns of mixed types are the usual cause.\n"
            )
    result["text"] = capture.text()
    result["truncated"] = capture.truncated
    return result


def main() -> None:
    # Keep the pipes to the server, then point the usual stdin and stdout elsewhere,
    # so nothing a cell or a library prints can break the protocol.
    reader = os.fdopen(os.dup(0), "rb")
    writer = os.fdopen(os.dup(1), "wb")
    null = os.open(os.devnull, os.O_RDWR)
    os.dup2(null, 0)
    os.dup2(2, 1)
    os.close(null)
    sys.stdin = open(os.devnull, encoding="utf-8")  # noqa: SIM115

    # A parent that ignores Ctrl+C would leave this process ignoring it too.
    signal.signal(signal.SIGINT, signal.default_int_handler)
    channel = Channel(reader, writer)
    api = Api(channel)
    namespace: dict[str, Any] = {"__name__": "__main__", "__builtins__": __builtins__}
    try:
        # `import stelle` in a cell gives the package, so sql() and cell() live on it too.
        package: Any = importlib.import_module("stelle")
        package.sql = api.sql
        package.cell = api.cell
        namespace["stelle"] = package
    except Exception:
        namespace["stelle"] = api
    # The script's folder isn't on the path (-P), but the workspace is, like `python -m`.
    sys.path.insert(0, os.getcwd())

    threading.Thread(target=channel.listen, name="stelle-kernel-reader", daemon=True).start()
    versions: dict[str, str | None] = {}
    for name in ("pandas", "polars", "pyarrow"):
        try:
            versions[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            versions[name] = None
    channel.send(
        {"type": "ready", "pid": os.getpid(), "python": sys.version.split()[0], **versions}
    )
    while True:
        try:
            message = channel.inbox.get()
        except KeyboardInterrupt:
            continue
        if message.get("type") != "run":
            continue
        run = str(message.get("run") or "")
        stopped: dict[str, Any] = {
            "type": "done",
            "run": run,
            "status": "interrupted",
            "text": "",
            "truncated": False,
        }
        try:
            result = execute(message, namespace, channel) if channel.take(run) else stopped
        except KeyboardInterrupt:
            channel.code_ends()
            result = stopped
        channel.done(run)
        channel.send(result)


if __name__ == "__main__":
    main()
