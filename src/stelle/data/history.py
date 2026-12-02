"""Query history in `.stelle/data/history.sqlite`.

One row per query: SQL, actor, start time, duration, row count, status and
error code. SQLite from the standard library keeps it searchable and safe to
write from several threads and processes.
"""

import sqlite3
from collections.abc import Generator
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

HistoryStatus = Literal["done", "failed", "cancelled", "refused"]

_SCHEMA = """
CREATE TABLE IF NOT EXISTS queries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    sql TEXT NOT NULL,
    actor TEXT NOT NULL,
    started_at TEXT NOT NULL,
    duration_ms REAL NOT NULL,
    row_count INTEGER,
    status TEXT NOT NULL,
    error_code TEXT,
    job_id TEXT,
    result_id TEXT
);
CREATE INDEX IF NOT EXISTS queries_started ON queries (started_at);
CREATE INDEX IF NOT EXISTS queries_status ON queries (status);
"""


class HistoryEntry(BaseModel):
    id: int
    kind: str
    sql: str
    actor: str
    started_at: datetime
    duration_ms: float
    row_count: int | None
    status: str
    error_code: str | None
    job_id: str | None
    result_id: str | None


class History:
    def __init__(self, path: Path) -> None:
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as con:
            con.executescript(_SCHEMA)

    @contextmanager
    def _connect(self) -> Generator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.path, timeout=10)) as con, con:
            con.execute("PRAGMA journal_mode=WAL")
            yield con

    def record(
        self,
        *,
        sql: str,
        actor: str,
        started_at: datetime,
        duration_ms: float,
        status: HistoryStatus,
        kind: str = "query",
        row_count: int | None = None,
        error_code: str | None = None,
        job_id: str | None = None,
        result_id: str | None = None,
    ) -> int:
        with self._connect() as con:
            cur = con.execute(
                "INSERT INTO queries (kind, sql, actor, started_at, duration_ms, row_count, "
                "status, error_code, job_id, result_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    kind,
                    sql,
                    actor,
                    started_at.astimezone(UTC).isoformat(),
                    duration_ms,
                    row_count,
                    status,
                    error_code,
                    job_id,
                    result_id,
                ),
            )
            return int(cur.lastrowid or 0)

    def search(
        self,
        *,
        text: str | None = None,
        status: str | None = None,
        since: datetime | None = None,
        until: datetime | None = None,
        actor: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[int, list[HistoryEntry]]:
        """Newest first. Returns the number of matches and one page of them."""
        where: list[str] = []
        params: list[object] = []
        if text:
            escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            where.append("sql LIKE ? ESCAPE '\\'")
            params.append(f"%{escaped}%")
        if status:
            where.append("status = ?")
            params.append(status)
        if actor:
            where.append("actor = ?")
            params.append(actor)
        if since:
            where.append("started_at >= ?")
            params.append(_utc(since).isoformat())
        if until:
            where.append("started_at < ?")
            params.append(_utc(until).isoformat())
        clause = f"WHERE {' AND '.join(where)}" if where else ""
        with self._connect() as con:
            total_row = con.execute(f"SELECT count(*) FROM queries {clause}", params).fetchone()
            rows = con.execute(
                "SELECT id, kind, sql, actor, started_at, duration_ms, row_count, status, "
                f"error_code, job_id, result_id FROM queries {clause} "
                "ORDER BY id DESC LIMIT ? OFFSET ?",
                [*params, limit, offset],
            ).fetchall()
        entries = [
            HistoryEntry(
                id=r[0],
                kind=r[1],
                sql=r[2],
                actor=r[3],
                started_at=datetime.fromisoformat(r[4]),
                duration_ms=r[5],
                row_count=r[6],
                status=r[7],
                error_code=r[8],
                job_id=r[9],
                result_id=r[10],
            )
            for r in rows
        ]
        return (int(total_row[0]) if total_row else 0), entries


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)
