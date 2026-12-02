"""The workspace DuckDB database and the second read-only guard.

DuckDB won't open one file twice in a process with different settings, and a
process that has the file open read-write locks every other process out. So
Stelle never holds both: queries run in a read-only instance, and a write
closes it, opens the file read-write, does its work, closes it again and lets
the read-only instance reopen on the next query.

The read-only instance is locked down before any query reaches it:

- `access_mode = READ_ONLY`, so the workspace database can't change;
- attached databases are attached `READ_ONLY`;
- `allowed_paths` lists only the files linked sources read, then
  `enable_external_access = false` stops every other file access: `COPY TO`,
  `EXPORT`, `ATTACH`, `INSTALL`, `LOAD` and reading files that aren't sources;
- `lock_configuration = true` refuses `SET`, `RESET` and setting pragmas.

Spilling to `temp_directory` still works; DuckDB's own temp files don't count
as external access.
"""

import logging
import threading
import time
from collections.abc import Callable, Generator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import duckdb

from stelle.core.errors import StelleError
from stelle.core.settings import Settings
from stelle.core.workspace import Workspace
from stelle.data.files import sql_str

log = logging.getLogger(__name__)

Setup = Callable[[duckdb.DuckDBPyConnection, bool], None]
"""Called on each newly opened instance with `read_only`.

Loads extensions and attaches databases.
"""


class _ReadWriteLock:
    """Many readers or one writer. Waiting writers go first so they aren't starved."""

    def __init__(self) -> None:
        self._cond = threading.Condition()
        self._readers = 0
        self._writer = False
        self._waiting_writers = 0

    def acquire_read(self) -> None:
        with self._cond:
            while self._writer or self._waiting_writers:
                self._cond.wait()
            self._readers += 1

    def release_read(self) -> None:
        with self._cond:
            self._readers -= 1
            self._cond.notify_all()

    def acquire_write(self, timeout: float) -> bool:
        deadline = time.monotonic() + timeout
        with self._cond:
            self._waiting_writers += 1
            try:
                while self._writer or self._readers:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        return False
                    self._cond.wait(remaining)
                self._writer = True
                return True
            finally:
                self._waiting_writers -= 1
                self._cond.notify_all()

    def release_write(self) -> None:
        with self._cond:
            self._writer = False
            self._cond.notify_all()

    @property
    def write_pending(self) -> bool:
        """A write is running or waiting, so a new read would have to wait for it."""
        with self._cond:
            return self._writer or self._waiting_writers > 0


class Database:
    def __init__(
        self,
        workspace: Workspace,
        settings: Settings,
        *,
        setup: Setup,
        allowed_paths: Callable[[], list[Path]],
        write_timeout: float = 30.0,
    ) -> None:
        self.path = workspace.database
        self.temp_dir = workspace.duckdb_temp_dir(settings)
        self.memory_limit = settings.duckdb.memory_limit
        self._setup = setup
        self._allowed_paths = allowed_paths
        self.write_timeout = write_timeout
        self._lock = _ReadWriteLock()
        self._open_lock = threading.Lock()
        self._ro: duckdb.DuckDBPyConnection | None = None
        self.temp_dir.mkdir(parents=True, exist_ok=True)
        if not self.path.exists():
            duckdb.connect(str(self.path), config=self._config(read_only=False)).close()

    def _config(self, *, read_only: bool) -> dict[str, Any]:
        config: dict[str, Any] = {
            "temp_directory": str(self.temp_dir),
            "autoinstall_known_extensions": False,
        }
        if self.memory_limit:
            config["memory_limit"] = self.memory_limit
        if read_only:
            config["access_mode"] = "READ_ONLY"
            config["autoload_known_extensions"] = False
        return config

    @contextmanager
    def read(self) -> Generator[duckdb.DuckDBPyConnection]:
        """A cursor on the locked-down read-only instance. Close nothing; this does it."""
        self._lock.acquire_read()
        try:
            cursor = self._read_only().cursor()
            try:
                yield cursor
            finally:
                cursor.close()
        finally:
            self._lock.release_read()

    @contextmanager
    def write(
        self, timeout: float | None = None, *, external_access: bool = True
    ) -> Generator[duckdb.DuckDBPyConnection]:
        """The workspace database opened read-write, while no query is running.

        With `external_access` off the connection can change the database but
        reads only the files linked sources point at, and can't write files,
        attach or load anything. Notebook views are defined that way.
        """
        if not self._lock.acquire_write(self.write_timeout if timeout is None else timeout):
            raise StelleError(
                "database_busy",
                "A query is still running, so the workspace database can't be changed yet. "
                "Wait for it to finish or cancel it with data_cancel_job, then try again.",
            )
        try:
            self._close_read_only()
            con = duckdb.connect(str(self.path), config=self._config(read_only=False))
            try:
                self._setup(con, False)
                if not external_access:
                    self._lock_down(con)
                yield con
            finally:
                con.close()
        finally:
            self._lock.release_write()

    @property
    def write_pending(self) -> bool:
        """True while a write is running or waiting for queries to finish. A read started
        now would wait behind it."""
        return self._lock.write_pending

    def close(self) -> None:
        if self._lock.acquire_write(self.write_timeout):
            try:
                self._close_read_only()
            finally:
                self._lock.release_write()

    def _read_only(self) -> duckdb.DuckDBPyConnection:
        with self._open_lock:
            if self._ro is None:
                self._ro = self._open_read_only()
            return self._ro

    def _open_read_only(self) -> duckdb.DuckDBPyConnection:
        con = duckdb.connect(str(self.path), config=self._config(read_only=True))
        try:
            self._setup(con, True)
            self._lock_down(con)
        except BaseException:
            con.close()
            raise
        return con

    def _lock_down(self, con: duckdb.DuckDBPyConnection) -> None:
        """Limit file access to linked sources and freeze the configuration."""
        paths = [str(p) for p in self._allowed_paths()]
        if paths:
            con.execute(f"SET allowed_paths = [{', '.join(sql_str(p) for p in paths)}]")
        con.execute("SET enable_external_access = false")
        con.execute("SET lock_configuration = true")

    def _close_read_only(self) -> None:
        with self._open_lock:
            if self._ro is not None:
                self._ro.close()
                self._ro = None
