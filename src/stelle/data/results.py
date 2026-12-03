"""Finished query results, kept as Arrow IPC files in `.stelle/cache/results`.

Each result is `<id>.arrow` (an Arrow IPC file, zstd-compressed record
batches) plus `<id>.json` with the columns, the total row count and where
each batch starts. A page reads only the batches it overlaps, through a
memory map, so large results never load into Python whole.
"""

import bisect
import re
import secrets
import threading
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path

import pyarrow as pa
from pydantic import BaseModel

from stelle.core.errors import StelleError
from stelle.core.fileops import unlink_quietly

_ID = re.compile(r"^res_[0-9a-f]{12}\Z")


class ResultColumn(BaseModel):
    name: str
    type: str


class ResultInfo(BaseModel):
    id: str
    columns: list[ResultColumn]
    total_rows: int
    batch_starts: list[int]
    created_at: datetime
    size_bytes: int


def result_not_found(result_id: str) -> StelleError:
    # Only echo something shaped like an id: see approvals._not_found.
    which = repr(result_id) if _ID.match(result_id) else "with that id"
    return StelleError(
        "result_not_found",
        f"There's no result {which}. Results are dropped after a while; "
        "run the query again to get a new one.",
    )


def result_too_large(max_bytes: int) -> StelleError:
    return StelleError(
        "result_too_large",
        f"This result passed {max_bytes // 1024**2} MB on disk, so Stelle stopped it. "
        "Add a LIMIT, aggregate it, or raise [data] max_result_mb in stelle.toml.",
    )


def write_arrow_file(
    path: Path,
    reader: pa.RecordBatchReader,
    check: Callable[[], None] = lambda: None,
    *,
    max_bytes: int | None = None,
) -> tuple[int, list[int]]:
    """Stream batches into an Arrow IPC file. Returns the row count and where each batch starts.

    `check` runs between batches and may raise to stop. Past `max_bytes` the
    write stops with `result_too_large`. A file that isn't finished is removed.
    """
    starts: list[int] = []
    total = 0
    options = pa.ipc.IpcWriteOptions(compression="zstd")
    try:
        with (
            pa.OSFile(str(path), "wb") as sink,
            pa.ipc.new_file(sink, reader.schema, options=options) as writer,
        ):
            for batch in reader:
                check()
                if batch.num_rows == 0:
                    continue
                starts.append(total)
                writer.write_batch(batch)  # pyright: ignore[reportUnknownMemberType]
                total += batch.num_rows
                if max_bytes is not None and sink.tell() > max_bytes:
                    raise result_too_large(max_bytes)
        check()
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return total, starts


def read_arrow_page(
    path: Path, batch_starts: list[int], total_rows: int, offset: int, limit: int
) -> pa.Table:
    """Rows `offset` to `offset + limit` of a file written by `write_arrow_file`."""
    if offset < 0 or limit < 0:
        raise ValueError("offset and limit can't be negative")
    end = min(offset + limit, total_rows)
    with pa.memory_map(str(path), "r") as source:
        reader = pa.ipc.open_file(source)
        if offset >= end:
            return reader.schema.empty_table()
        first = bisect.bisect_right(batch_starts, offset) - 1
        last = bisect.bisect_right(batch_starts, end - 1) - 1
        batches = [reader.get_batch(i) for i in range(first, last + 1)]
        table = pa.Table.from_batches(batches, schema=reader.schema)
        # Decompressed batches live in Python memory, so this copy is the page only.
        return table.slice(offset - batch_starts[first], end - offset).combine_chunks()


def table_to_ipc(table: pa.Table) -> bytes:
    """A table as Arrow IPC stream bytes, the format the HTTP API sends to the UI."""
    sink = pa.BufferOutputStream()
    with pa.ipc.new_stream(sink, table.schema) as writer:
        writer.write_table(table)
    return sink.getvalue().to_pybytes()


class ResultStore:
    def __init__(
        self,
        folder: Path,
        *,
        max_results: int,
        max_age_hours: float,
        max_bytes: int | None = None,
    ) -> None:
        self.folder = folder
        self.max_bytes = max_bytes
        self.max_results = max_results
        self.max_age_seconds = max_age_hours * 3600
        self._lock = threading.Lock()
        folder.mkdir(parents=True, exist_ok=True)
        for leftover in folder.glob("*.tmp"):
            leftover.unlink(missing_ok=True)

    def write(
        self,
        reader: pa.RecordBatchReader,
        columns: list[ResultColumn],
        check: Callable[[], None] = lambda: None,
    ) -> ResultInfo:
        """Stream batches to disk. `check` runs between batches and may raise to stop."""
        result_id = f"res_{secrets.token_hex(6)}"
        data = self._data(result_id)
        tmp = data.with_suffix(".arrow.tmp")
        total, starts = write_arrow_file(tmp, reader, check, max_bytes=self.max_bytes)
        with self._lock:
            tmp.replace(data)
            info = self._finish(result_id, columns, total, starts)
        self.prune(keep=result_id)
        return info

    def _finish(
        self, result_id: str, columns: list[ResultColumn], total: int, starts: list[int]
    ) -> ResultInfo:
        data = self._data(result_id)
        info = ResultInfo(
            id=result_id,
            columns=columns,
            total_rows=total,
            batch_starts=starts,
            created_at=datetime.now(UTC),
            size_bytes=data.stat().st_size,
        )
        self._meta(result_id).write_text(info.model_dump_json(), encoding="utf-8")
        return info

    def info(self, result_id: str) -> ResultInfo:
        if not _ID.match(result_id):
            raise result_not_found(result_id)
        meta = self._meta(result_id)
        if not meta.exists() or not self._data(result_id).exists():
            raise result_not_found(result_id)
        return ResultInfo.model_validate_json(meta.read_text(encoding="utf-8"))

    def page(self, result_id: str, offset: int, limit: int) -> pa.Table:
        """Rows `offset` to `offset + limit` as an Arrow table."""
        info = self.info(result_id)
        return read_arrow_page(
            self._data(result_id), info.batch_starts, info.total_rows, offset, limit
        )

    def page_ipc(self, result_id: str, offset: int, limit: int) -> bytes:
        """A page as Arrow IPC stream bytes, the format the HTTP API sends to the UI."""
        return table_to_ipc(self.page(result_id, offset, limit))

    def batches(self, result_id: str) -> Iterator[pa.RecordBatch]:
        """Every batch in order, one at a time. For exports."""
        self.info(result_id)
        with pa.memory_map(str(self._data(result_id)), "r") as source:
            reader = pa.ipc.open_file(source)
            for i in range(reader.num_record_batches):
                yield reader.get_batch(i)

    def schema(self, result_id: str) -> pa.Schema:
        self.info(result_id)
        with pa.memory_map(str(self._data(result_id)), "r") as source:
            return pa.ipc.open_file(source).schema

    def ids(self) -> list[str]:
        return sorted(p.stem for p in self.folder.glob("res_*.json"))

    def prune(self, keep: str | None = None) -> list[str]:
        """Drop results past the age limit, then the oldest past the count limit."""
        with self._lock:
            return self._prune(keep)

    def _prune(self, keep: str | None) -> list[str]:
        entries: list[tuple[float, str]] = []
        for meta in self.folder.glob("res_*.json"):
            entries.append((meta.stat().st_mtime, meta.stem))
        entries.sort(reverse=True)
        now = time.time()
        dropped: list[str] = []
        for index, (mtime, result_id) in enumerate(entries):
            if result_id == keep:
                continue
            if index >= self.max_results or now - mtime > self.max_age_seconds:
                self.drop(result_id)
                dropped.append(result_id)
        # Data files whose metadata was never written (a crash mid-write).
        for data in self.folder.glob("res_*.arrow"):
            if not self._meta(data.stem).exists() and data.stem != keep:
                unlink_quietly(data)
        return dropped

    def drop(self, result_id: str) -> None:
        # Metadata first: a data file still being read on Windows stays until the next prune.
        self._meta(result_id).unlink(missing_ok=True)
        unlink_quietly(self._data(result_id))

    def _data(self, result_id: str) -> Path:
        return self.folder / f"{result_id}.arrow"

    def _meta(self, result_id: str) -> Path:
        return self.folder / f"{result_id}.json"
