"""Runs explain in child processes, so a slow statement can't slow the server.

sqlglot is pure Python and holds the interpreter lock while it parses. On a
thread, a statement that takes seconds to qualify stalls every other request
in the server. In a child process it stalls only the child, and when time is
up the parent ends the child instead of waiting for it.

Up to two children run at once. Each one starts, prints `ready` once it has
imported explain, then takes one JSON request per line on stdin and writes one
JSON answer per line on stdout. A child is reused until it runs out of time or
stops answering, then it's ended and a new one takes its place.
"""

import atexit
import contextlib
import json
import queue
import subprocess
import sys
import threading
import time
from dataclasses import asdict
from typing import IO, Any, cast

from stelle.core.errors import StelleError
from stelle.data.catalog import Catalog, CatalogTable
from stelle.data.models import ExplainOut

WORKERS = 2
START_TIMEOUT = 60.0
"""Seconds a new child may take to import explain. Not part of the time limit."""

CHILD_GRACE = 2.0
"""Seconds the child keeps going past the limit before it stops itself."""

_READY = "ready"


class ExplainTimeout(Exception):
    """The time limit passed before the child answered. The child has been ended."""


class _Stopped(Exception):
    """The child exited or closed its pipes without answering."""


def catalog_to_json(catalog: Catalog | None) -> dict[str, Any] | None:
    return None if catalog is None else asdict(catalog)


def catalog_from_json(data: dict[str, Any] | None) -> Catalog | None:
    if data is None:
        return None
    tables: list[CatalogTable] = []
    for raw in cast(list[dict[str, Any]], data["tables"]):
        columns = [(str(name), str(kind)) for name, kind in raw["columns"]]
        tables.append(
            CatalogTable(
                database=raw["database"],
                schema=raw["schema"],
                name=raw["name"],
                type=raw["type"],
                columns=columns,
                source=raw["source"],
                source_kind=raw["source_kind"],
                description=raw["description"],
                attached=raw["attached"],
            )
        )
    return Catalog(default_database=data["default_database"], tables=tables)


class _Child:
    """One child process and the thread that reads its answers."""

    def __init__(self) -> None:
        self.process = subprocess.Popen(
            [sys.executable, "-I", "-X", "utf8", "-m", "stelle.data.explain_process"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self._lines: queue.Queue[str | None] = queue.Queue()
        threading.Thread(target=self._read, daemon=True, name="stelle-explain-reader").start()
        try:
            first = self._lines.get(timeout=START_TIMEOUT)
        except queue.Empty:
            first = None
        if first is None or first.strip() != _READY:
            self.kill()
            raise StelleError("internal_error", "Explain's helper process didn't start. Try again.")

    def _read(self) -> None:
        stdout = cast(IO[bytes], self.process.stdout)
        for raw in stdout:
            self._lines.put(raw.decode("utf-8"))
        self._lines.put(None)

    def ask(self, request: dict[str, Any], timeout: float) -> dict[str, Any]:
        """The child's answer. Raises `ExplainTimeout` or `_Stopped`."""
        stdin = cast(IO[bytes], self.process.stdin)
        try:
            stdin.write(json.dumps(request).encode("utf-8") + b"\n")
            stdin.flush()
        except OSError:
            raise _Stopped from None
        try:
            line = self._lines.get(timeout=timeout)
        except queue.Empty:
            raise ExplainTimeout from None
        if line is None:
            raise _Stopped
        answer: dict[str, Any] = json.loads(line)
        return answer

    def kill(self) -> None:
        with contextlib.suppress(OSError):
            self.process.kill()
        with contextlib.suppress(subprocess.TimeoutExpired, OSError):
            self.process.wait(timeout=5)


class _Children:
    def __init__(self, size: int) -> None:
        self._slots = threading.BoundedSemaphore(size)
        self._idle: list[_Child] = []
        self._lock = threading.Lock()
        atexit.register(self.close)

    def run(self, request: dict[str, Any], timeout: float) -> dict[str, Any]:
        """Run one request. Raises `ExplainTimeout` when the time limit passes first."""
        # Waiting for a free child counts toward the limit, as it did on threads.
        # Starting a new child doesn't.
        started = time.monotonic()
        if not self._slots.acquire(timeout=timeout):
            raise ExplainTimeout
        remaining = timeout - (time.monotonic() - started)
        try:
            child = self._take()
            try:
                answer = child.ask(request, max(remaining, 0.0))
            except (ExplainTimeout, _Stopped) as exc:
                child.kill()
                if isinstance(exc, _Stopped):
                    raise StelleError(
                        "internal_error", "Explain's helper process stopped. Try again."
                    ) from None
                raise
            self._give(child)
            return answer
        finally:
            self._slots.release()

    def _give(self, child: _Child) -> None:
        with self._lock:
            self._idle.append(child)

    def _take(self) -> _Child:
        with self._lock:
            while self._idle:
                child = self._idle.pop()
                if child.process.poll() is None:
                    return child
        return _Child()

    def close(self) -> None:
        with self._lock:
            idle, self._idle = self._idle, []
        for child in idle:
            child.kill()


_children: _Children | None = None
_children_lock = threading.Lock()


def _pool() -> _Children:
    global _children
    with _children_lock:
        if _children is None:
            _children = _Children(WORKERS)
        return _children


def explain_in_child(
    sql: str, catalog: Catalog | None, limits: dict[str, Any], timeout: float
) -> ExplainOut:
    """Explain `sql` in a child process. Raises `ExplainTimeout` past `timeout` seconds."""
    request = {"sql": sql, "catalog": catalog_to_json(catalog), "limits": limits}
    answer = _pool().run(request, timeout)
    if "ok" in answer:
        return ExplainOut.model_validate(answer["ok"])
    error = cast(dict[str, str], answer["error"])
    raise StelleError(error["code"], error["message"])  # pyright: ignore[reportArgumentType]


# The child


def _child_main() -> None:
    from stelle.data.explain import ExplainLimits, explain_until

    stdout = sys.stdout
    stdout.write(_READY + "\n")
    stdout.flush()
    for line in sys.stdin:
        request: dict[str, Any] = json.loads(line)
        limits = ExplainLimits(**request["limits"])
        # The parent ends this process when time is up. The deadline here is a
        # backstop in case the parent has gone, so it's a little later.
        deadline = time.monotonic() + limits.timeout_seconds + CHILD_GRACE
        try:
            out = explain_until(
                request["sql"], catalog_from_json(request["catalog"]), limits, deadline
            )
            answer: dict[str, Any] = {"ok": out.model_dump(mode="json")}
        except StelleError as exc:
            answer = {"error": {"code": exc.code, "message": exc.message}}
        except Exception as exc:
            answer = {
                "error": {
                    "code": "internal_error",
                    "message": f"Explain failed ({type(exc).__name__}). Try again.",
                }
            }
        stdout.write(json.dumps(answer) + "\n")
        stdout.flush()


if __name__ == "__main__":
    _child_main()
