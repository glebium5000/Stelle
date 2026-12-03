"""Send history: what is recorded, searching it and dropping old sends."""

import sqlite3
import stat
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from stelle.api.engine import ApiEngine
from stelle.api.history import SendHistory
from stelle.api.models import JsonBody, RequestDef
from stelle.api.results import BodyInfo, HistoryEntry, ResponseInfo, SentRequest, Timing
from stelle.core.errors import StelleError
from stelle.core.workspace import Workspace
from tests.api.conftest import CLI, UI, run
from tests.api.server import TestServer


def entry(
    number: int,
    *,
    method: str = "GET",
    url: str = "https://api.example.com/items",
    status: int | None = 200,
    at: datetime | None = None,
    stored: int = 0,
) -> HistoryEntry:
    response = None
    if status is not None:
        response = ResponseInfo(
            status=status, body=BodyInfo(size_bytes=stored, stored_bytes=stored)
        )
    return HistoryEntry(
        id=f"send_{number:012x}",
        started_at=at or datetime(2026, 12, 1, 12, 0, tzinfo=UTC) + timedelta(minutes=number),
        actor="ui",
        outcome="done" if status is not None else "failed",
        request=SentRequest(method=method, url=url),
        response=response,
        timing=Timing(total_ms=12.5),
    )


@pytest.fixture
def history(tmp_path: Path) -> SendHistory:
    return SendHistory(
        tmp_path / "history", tmp_path / "cache", max_entries=1000, max_bytes=10 * 1024**2
    )


def test_a_send_is_recorded_as_it_went_out(
    engine: ApiEngine, target: TestServer, workspace: Workspace
) -> None:
    request = RequestDef(
        method="POST",
        url=f"{target.url}/echo?x=1",
        body=JsonBody(type="json", content='{"a": 1}'),
    )
    sent = run(engine, request, actor=CLI)
    stored = engine.history.get(sent.id)
    assert stored == sent
    assert stored.actor == "cli"
    assert stored.outcome == "done"
    assert stored.request.method == "POST"
    assert stored.request.url == f"{target.url}/echo?x=1"
    assert stored.request.body == '{"a": 1}'
    assert {h.name.lower() for h in stored.request.headers} >= {"host", "content-type"}
    assert stored.response is not None
    assert stored.response.status == 200
    assert stored.response.body.size_bytes == len(engine.history.read_body(sent.id))
    assert {h.name.lower() for h in stored.response.headers} >= {"content-type", "content-length"}
    assert stored.timing is not None and stored.timing.total_ms > 0
    assert (datetime.now(UTC) - stored.started_at).total_seconds() < 30

    folder = workspace.state / "api" / "history"
    assert (folder / "history.sqlite").is_file()
    assert (folder / "bodies" / f"{sent.id}.body").is_file()
    if sys.platform != "win32":
        assert stat.S_IMODE((workspace.state / "api").stat().st_mode) == 0o700


def test_failed_sends_are_recorded_too(engine: ApiEngine) -> None:
    failed = run(engine, RequestDef(url="http://127.0.0.1:9/x"))
    total, items = engine.history.search()
    assert total == 1
    assert items[0].outcome == "failed"
    assert items[0].error_code == "request_failed"
    assert items[0].status is None
    assert engine.history.get(failed.id).error == failed.error


def test_search_by_url_method_status_and_date(history: SendHistory) -> None:
    history.record(entry(1, url="https://api.example.com/users"))
    history.record(entry(2, method="POST", url="https://api.example.com/users", status=201))
    history.record(entry(3, url="https://other.example.net/100%_done", status=404))
    history.record(entry(4, method="DELETE", status=None))

    def ids(**filters: object) -> list[str]:
        total, items = history.search(**filters)  # type: ignore[arg-type]
        assert total == len(items)
        return [item.id[-1] for item in items]

    assert ids() == ["4", "3", "2", "1"]  # newest first
    assert ids(url="/users") == ["2", "1"]
    assert ids(url="OTHER.example") == ["3"]
    assert ids(url="100%_d") == ["3"]
    assert ids(url="%") == ["3"]  # a wildcard character is looked for as itself
    assert ids(method="post") == ["2"]
    assert ids(status=404) == ["3"]
    assert ids(status=200) == ["1"]
    assert ids(url="/users", method="GET", status=200) == ["1"]
    base = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
    assert ids(since=base + timedelta(minutes=3)) == ["4", "3"]
    assert ids(until=base + timedelta(minutes=3)) == ["2", "1"]
    assert ids(since=base + timedelta(minutes=2), until=base + timedelta(minutes=4)) == ["3", "2"]
    # A time without a zone is read as UTC.
    assert ids(since=datetime(2026, 12, 1, 12, 4)) == ["4"]
    assert ids(url="nothing-like-this") == []


def test_search_pages(history: SendHistory) -> None:
    for number in range(1, 8):
        history.record(entry(number))
    total, first = history.search(limit=3)
    assert total == 7
    assert [item.id[-1] for item in first] == ["7", "6", "5"]
    _, second = history.search(limit=3, offset=3)
    assert [item.id[-1] for item in second] == ["4", "3", "2"]
    assert first[0].duration_ms == 12.5


def test_search_text_cannot_change_the_query(history: SendHistory) -> None:
    history.record(entry(1))
    assert history.search(url="' OR 1=1 --")[0] == 0
    assert history.search(method="GET' OR '1'='1")[0] == 0
    assert history.search()[0] == 1


def test_old_sends_are_dropped_past_the_entry_limit(tmp_path: Path) -> None:
    history = SendHistory(tmp_path / "h", tmp_path / "c", max_entries=3, max_bytes=10**9)
    for number in range(1, 6):
        history.record(entry(number, stored=10))
        history.body_file(f"send_{number:012x}").write_bytes(b"x" * 10)
    total, items = history.search()
    assert total == 3
    assert [item.id[-1] for item in items] == ["5", "4", "3"]
    assert sorted(p.name for p in (tmp_path / "h" / "bodies").iterdir()) == [
        f"send_{n:012x}.body" for n in (3, 4, 5)
    ]
    with pytest.raises(StelleError) as caught:
        history.get("send_000000000001")
    assert caught.value.code == "send_not_found"
    assert history.read_body("send_000000000001") == b""


def test_old_sends_are_dropped_past_the_size_limit(tmp_path: Path) -> None:
    history = SendHistory(tmp_path / "h", tmp_path / "c", max_entries=100, max_bytes=250)
    for number in range(1, 5):
        history.record(entry(number, stored=100))
    assert [item.id[-1] for item in history.search()[1]] == ["4", "3"]
    # One send bigger than the limit is still kept while it's the newest.
    history.record(entry(5, stored=1000))
    assert [item.id[-1] for item in history.search()[1]] == ["5"]


def test_a_big_body_in_the_cache_counts_towards_the_size_limit(tmp_path: Path) -> None:
    history = SendHistory(tmp_path / "h", tmp_path / "c", max_entries=100, max_bytes=5000)
    big = entry(1)
    assert big.response is not None
    big.response.body = BodyInfo(
        size_bytes=4000, stored_bytes=100, truncated=True, path=".stelle/cache/api/x.body"
    )
    history.record(big)
    history.cache_file(big.id).write_bytes(b"x" * 4000)
    history.record(entry(2, stored=2000))
    assert [item.id[-1] for item in history.search()[1]] == ["2"]
    assert not history.cache_file(big.id).exists()


def test_the_engine_uses_the_limits_in_the_settings(engine: ApiEngine) -> None:
    assert engine.history.max_entries == 1000
    assert engine.history.max_bytes == 500 * 1024**2


def test_history_survives_a_restart(engine: ApiEngine, target: TestServer) -> None:
    sent = run(engine, RequestDef(url=f"{target.url}/echo"), actor=UI)
    again = SendHistory(
        engine.history.folder,
        engine.history.cache_file("x").parent,
        max_entries=10,
        max_bytes=10**9,
    )
    assert again.get(sent.id) == sent
    with sqlite3.connect(engine.history.folder / "history.sqlite") as con:
        assert con.execute("SELECT count(*) FROM sends").fetchone() == (1,)
