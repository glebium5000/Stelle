"""Cell outputs, kept under `.stelle/cache/notebooks/<notebook>/`.

Outputs never go into the notebook file. Each one is `<key>.json`, plus
`<key>.arrow` when the cell produced a table, where the key is a hash of the
cell's source and of everything it reads. Change either and the key changes,
so an old output can't be mistaken for a current one.
"""

import contextlib
import re
import secrets
import shutil
import threading
from collections.abc import Callable, Collection
from datetime import datetime
from pathlib import Path
from typing import Literal

import pyarrow as pa
from pydantic import BaseModel

from stelle.core import fileops
from stelle.core.errors import ErrorInfo
from stelle.data.results import ResultColumn, read_arrow_page, table_to_ipc, write_arrow_file

_KEY = re.compile(r"^[0-9a-f]{32}\Z")

MAX_TEXT_CHARS = 200_000
"""Printed output kept per cell. Anything past it is cut and marked as cut."""


class OutputTable(BaseModel):
    columns: list[ResultColumn]
    total_rows: int
    batch_starts: list[int]
    size_bytes: int


class InputRef(BaseModel):
    """What a cell read from another cell when it ran."""

    key: str | None
    """The other cell's content key at the time."""

    run_id: str | None
    """Which run of the other cell was current. None if it hadn't run."""


class Output(BaseModel):
    key: str
    run_id: str
    """New on every run, so cells that read this one can tell it ran again."""

    status: Literal["ok", "error"]
    language: str
    cell_id: str | None = None
    inputs: dict[str, InputRef] = {}
    """Cells read during the run, by id in lower case."""

    finished_at: datetime
    elapsed_seconds: float
    error: ErrorInfo | None = None
    text: str | None = None
    """What a Python cell printed, then the value of its last expression."""

    text_truncated: bool = False
    table: OutputTable | None = None


def new_run_id() -> str:
    return f"run_{secrets.token_hex(6)}"


def valid_key(key: str) -> bool:
    return _KEY.match(key) is not None


class OutputCache:
    """The outputs of one notebook."""

    def __init__(
        self, folder: Path, *, max_outputs: int = 200, max_bytes: int | None = None
    ) -> None:
        self.max_bytes = max_bytes
        self.folder = folder
        self.max_outputs = max_outputs
        folder.mkdir(parents=True, exist_ok=True)
        self.temp = folder / "tmp"
        shutil.rmtree(self.temp, ignore_errors=True)
        self.temp.mkdir(exist_ok=True)
        # Only this process writes the folder, so what was read once stays right.
        self._loaded: dict[str, Output | None] = {}
        self._lock = threading.Lock()

    def get(self, key: str | None) -> Output | None:
        if key is None or not valid_key(key):
            return None
        with self._lock:
            if key in self._loaded:
                return self._loaded[key]
        output: Output | None
        try:
            output = Output.model_validate_json(self._meta(key).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            output = None
        if output is not None and output.table is not None and not self.table_path(key).exists():
            output = None
        with self._lock:
            self._loaded[key] = output
        return output

    def put(self, output: Output) -> None:
        path = self._meta(output.key)
        tmp = self.temp / f"{output.key}.{secrets.token_hex(4)}.json"
        tmp.write_text(output.model_dump_json(), encoding="utf-8")
        fileops.replace(tmp, path)
        if output.table is None:
            fileops.unlink_quietly(self.table_path(output.key))
        with self._lock:
            self._loaded[output.key] = output

    def write_table(
        self,
        key: str,
        reader: pa.RecordBatchReader,
        columns: list[ResultColumn],
        check: Callable[[], None] = lambda: None,
    ) -> OutputTable:
        """Stream a cell's rows to disk. Call `put` afterwards to record them."""
        tmp = self.temp_path(".arrow")
        total, starts = write_arrow_file(tmp, reader, check, max_bytes=self.max_bytes)
        size = tmp.stat().st_size
        fileops.replace(tmp, self.table_path(key))
        return OutputTable(columns=columns, total_rows=total, batch_starts=starts, size_bytes=size)

    def page(self, key: str, offset: int, limit: int) -> pa.Table | None:
        output = self.get(key)
        if output is None or output.table is None:
            return None
        table = output.table
        return read_arrow_page(
            self.table_path(key), table.batch_starts, table.total_rows, offset, limit
        )

    def page_ipc(self, key: str, offset: int, limit: int) -> bytes | None:
        page = self.page(key, offset, limit)
        return None if page is None else table_to_ipc(page)

    def table_path(self, key: str) -> Path:
        return self.folder / f"{key}.arrow"

    def temp_path(self, suffix: str) -> Path:
        """A path for a file that is still being written, or handed to the kernel."""
        return self.temp / f"{secrets.token_hex(8)}{suffix}"

    def keys(self) -> list[str]:
        return sorted(p.stem for p in self.folder.glob("*.json") if valid_key(p.stem))

    def prune(self, keep: Collection[str]) -> list[str]:
        """Drop the oldest outputs past the limit. Outputs of current cells always stay."""
        entries: list[tuple[float, str]] = []
        for path in self.folder.glob("*.json"):
            if valid_key(path.stem) and path.stem not in keep:
                with contextlib.suppress(OSError):
                    entries.append((path.stat().st_mtime, path.stem))
        entries.sort(reverse=True)
        room = max(self.max_outputs - len(keep), 0)
        dropped = [key for _, key in entries[room:]]
        for key in dropped:
            self.drop(key)
        for data in self.folder.glob("*.arrow"):
            if not self._meta(data.stem).exists():
                data.unlink(missing_ok=True)
        return dropped

    def drop(self, key: str) -> None:
        self._meta(key).unlink(missing_ok=True)
        self.table_path(key).unlink(missing_ok=True)
        with self._lock:
            self._loaded.pop(key, None)

    def clear(self) -> None:
        shutil.rmtree(self.folder, ignore_errors=True)
        with self._lock:
            self._loaded.clear()

    def _meta(self, key: str) -> Path:
        return self.folder / f"{key}.json"
