"""Send history under `.stelle/api/history/`.

`history.sqlite` holds one row per send, with the columns searches use and the
whole entry as JSON. Response bodies sit beside it in `bodies/`, one file per
send. The oldest sends are dropped when there are too many or their bodies take
too much space.
"""

import sqlite3
import threading
from collections.abc import Generator
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path

from stelle.api.results import HistoryEntry, HistoryItem
from stelle.core import fileops
from stelle.core.errors import StelleError

_SCHEMA = """
CREATE TABLE IF NOT EXISTS sends (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    id TEXT NOT NULL UNIQUE,
    started_at TEXT NOT NULL,
    actor TEXT NOT NULL,
    outcome TEXT NOT NULL,
    method TEXT NOT NULL,
    url TEXT NOT NULL,
    status INTEGER,
    duration_ms REAL,
    size_bytes INTEGER,
    stored_bytes INTEGER NOT NULL DEFAULT 0,
    cache_file TEXT,
    error_code TEXT,
    collection TEXT,
    request_path TEXT,
    environment TEXT,
    entry TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS sends_started ON sends (started_at);
CREATE INDEX IF NOT EXISTS sends_status ON sends (status);
"""

_COLUMNS = (
    "id, started_at, actor, outcome, method, url, status, duration_ms, size_bytes, "
    "error_code, collection, request_path, environment"
)


def not_found(send_id: str) -> StelleError:
    return StelleError(
        "send_not_found",
        f"There's no send {send_id!r} in the history. It may have been dropped to make room. "
        "List recent ones with api_history.",
    )


class SendHistory:
    def __init__(self, folder: Path, cache: Path, *, max_entries: int, max_bytes: int) -> None:
        self.folder = folder
        self.bodies = folder / "bodies"
        self.cache = cache
        self.max_entries = max_entries
        self.max_bytes = max_bytes
        self.bodies.mkdir(parents=True, exist_ok=True)
        self.cache.mkdir(parents=True, exist_ok=True)
        self._path = folder / "history.sqlite"
        self._lock = threading.Lock()
        with self._connect() as con:
            con.executescript(_SCHEMA)

    @contextmanager
    def _connect(self) -> Generator[sqlite3.Connection]:
        with closing(sqlite3.connect(self._path, timeout=10)) as con, con:
            con.execute("PRAGMA journal_mode=WAL")
            yield con

    def body_file(self, send_id: str) -> Path:
        return self.bodies / f"{send_id}.body"

    def cache_file(self, send_id: str) -> Path:
        """Where a body too big for history goes."""
        return self.cache / f"{send_id}.body"

    def record(self, entry: HistoryEntry) -> None:
        body = entry.response.body if entry.response else None
        with self._lock, self._connect() as con:
            con.execute(
                "INSERT OR REPLACE INTO sends (id, started_at, actor, outcome, method, url, "
                "status, duration_ms, size_bytes, stored_bytes, cache_file, error_code, "
                "collection, request_path, environment, entry) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    entry.id,
                    entry.started_at.astimezone(UTC).isoformat(),
                    entry.actor,
                    entry.outcome,
                    entry.request.method,
                    entry.request.url,
                    entry.response.status if entry.response else None,
                    entry.timing.total_ms if entry.timing else None,
                    body.size_bytes if body else None,
                    _kept_bytes(entry),
                    body.path if body else None,
                    entry.error.code if entry.error else None,
                    entry.collection,
                    entry.request_path,
                    entry.environment,
                    entry.model_dump_json(),
                ),
            )
        self.prune()

    def get(self, send_id: str) -> HistoryEntry:
        with self._connect() as con:
            row = con.execute("SELECT entry FROM sends WHERE id = ?", (send_id,)).fetchone()
        if row is None:
            raise not_found(send_id)
        return HistoryEntry.model_validate_json(row[0])

    def read_body(self, send_id: str, offset: int = 0, limit: int | None = None) -> bytes:
        """Bytes of the stored body. Empty when there isn't one."""
        try:
            with self.body_file(send_id).open("rb") as fh:
                fh.seek(offset)
                return fh.read() if limit is None else fh.read(limit)
        except FileNotFoundError:
            return b""

    def search(
        self,
        *,
        url: str | None = None,
        method: str | None = None,
        status: int | None = None,
        since: datetime | None = None,
        until: datetime | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[int, list[HistoryItem]]:
        """Newest first. Returns the number of matches and one page of them."""
        where: list[str] = []
        params: list[object] = []
        if url:
            escaped = url.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            where.append("url LIKE ? ESCAPE '\\'")
            params.append(f"%{escaped}%")
        if method:
            where.append("upper(method) = ?")
            params.append(method.upper())
        if status is not None:
            where.append("status = ?")
            params.append(status)
        if since:
            where.append("started_at >= ?")
            params.append(_utc(since).isoformat())
        if until:
            where.append("started_at < ?")
            params.append(_utc(until).isoformat())
        clause = f"WHERE {' AND '.join(where)}" if where else ""
        with self._connect() as con:
            total = con.execute(f"SELECT count(*) FROM sends {clause}", params).fetchone()
            rows = con.execute(
                f"SELECT {_COLUMNS} FROM sends {clause} ORDER BY seq DESC LIMIT ? OFFSET ?",
                [*params, limit, offset],
            ).fetchall()
        items = [
            HistoryItem(
                id=r[0],
                started_at=datetime.fromisoformat(r[1]),
                actor=r[2],
                outcome=r[3],
                method=r[4],
                url=r[5],
                status=r[6],
                duration_ms=r[7],
                size_bytes=r[8],
                error_code=r[9],
                collection=r[10],
                request_path=r[11],
                environment=r[12],
            )
            for r in rows
        ]
        return (int(total[0]) if total else 0), items

    def prune(self) -> None:
        """Drop the oldest sends beyond the entry and size limits, with their body files."""
        with self._lock, self._connect() as con:
            count, stored = con.execute(
                "SELECT count(*), coalesce(sum(stored_bytes), 0) FROM sends"
            ).fetchone()
            if count <= self.max_entries and stored <= self.max_bytes:
                return
            doomed: list[tuple[int, str]] = []
            for seq, send_id, size in con.execute(
                "SELECT seq, id, stored_bytes FROM sends ORDER BY seq"
            ):
                if count <= self.max_entries and stored <= self.max_bytes:
                    break
                if count <= 1:
                    break  # always keep the newest
                doomed.append((seq, send_id))
                count -= 1
                stored -= size
            con.executemany("DELETE FROM sends WHERE seq = ?", [(seq,) for seq, _ in doomed])
        for _, send_id in doomed:
            fileops.unlink_quietly(self.body_file(send_id))
            fileops.unlink_quietly(self.cache_file(send_id))


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _kept_bytes(entry: HistoryEntry) -> int:
    """What a send takes on disk: the stored part of its body, and the whole body when
    that went to the cache folder."""
    if entry.response is None:
        return 0
    body = entry.response.body
    return body.stored_bytes + (body.size_bytes if body.path else 0)
