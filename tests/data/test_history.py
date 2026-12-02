from datetime import UTC, datetime, timedelta
from pathlib import Path

from stelle.data.history import History


def _fill(history: History) -> None:
    base = datetime(2026, 3, 1, tzinfo=UTC)
    rows = [
        ("SELECT * FROM sales", "done", 0),
        ("SELECT * FROM refunds WHERE amount > 100", "failed", 1),
        ("SELECT count(*) FROM sales GROUP BY region", "cancelled", 2),
        ("DROP TABLE sales", "refused", 3),
        ("SELECT '50%_off' FROM promo", "done", 4),
    ]
    for sql, status, day in rows:
        history.record(
            sql=sql,
            actor="mcp:test" if day % 2 else "ui",
            started_at=base + timedelta(days=day),
            duration_ms=12.5,
            status=status,  # pyright: ignore[reportArgumentType]
            row_count=10 if status == "done" else None,
            error_code="query_failed" if status == "failed" else None,
        )


def test_search(tmp_path: Path) -> None:
    history = History(tmp_path / "h.sqlite")
    _fill(history)

    total, entries = history.search()
    assert total == 5
    assert entries[0].sql.startswith("SELECT '50%")

    total, entries = history.search(text="sales")
    assert total == 3

    total, entries = history.search(text="SALES", status="done")
    assert [e.sql for e in entries] == ["SELECT * FROM sales"]

    # LIKE wildcards in the search text are literal.
    total, _ = history.search(text="%_off")
    assert total == 1
    total, _ = history.search(text="_")
    assert total == 1

    since = datetime(2026, 3, 2, tzinfo=UTC)
    until = datetime(2026, 3, 5, tzinfo=UTC)
    total, entries = history.search(since=since, until=until)
    assert {e.status for e in entries} == {"failed", "cancelled", "refused"}

    total, entries = history.search(actor="mcp:test")
    assert total == 2

    total, entries = history.search(limit=2, offset=2)
    assert total == 5
    assert len(entries) == 2


def test_naive_dates_are_utc(tmp_path: Path) -> None:
    history = History(tmp_path / "h.sqlite")
    _fill(history)
    total, _ = history.search(since=datetime(2026, 3, 5))
    assert total == 1


def test_reopen_keeps_entries(tmp_path: Path) -> None:
    _fill(History(tmp_path / "h.sqlite"))
    assert History(tmp_path / "h.sqlite").search()[0] == 5
