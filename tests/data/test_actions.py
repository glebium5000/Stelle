"""The data actions through the dispatcher, as HTTP, CLI and MCP will call them."""

import json
import time
from pathlib import Path
from typing import Any

import pytest

from stelle.core.actions import ActionClass
from stelle.core.actions import registry as default_registry
from stelle.core.audit import AuditFilter
from stelle.core.dispatcher import Completed, Dispatcher, Pending
from stelle.core.errors import StelleError
from stelle.data.models import (
    MCP_MAX_CHARS,
    MCP_MAX_ROWS,
    GetPageOut,
    HistoryOut,
    JobOut,
    ListSourcesOut,
    QueryOut,
)

ACTIONS = {
    "data_list_sources": "read",
    "data_describe_table": "read",
    "data_query": "read",
    "data_get_page": "read",
    "data_job_status": "read",
    "data_cancel_job": "read",
    "data_history": "read",
    "data_schema": "read",
    "data_format_sql": "read",
    "data_explain_sql": "read",
    "data_profile_table": "read",
    "data_import_file": "write",
    "data_create_table": "write",
    "data_export_result": "write",
    "data_attach_database": "network",
    "data_remove_source": "destructive",
}


def _ok(result: Completed | Pending) -> Any:
    """The output as the action's output model. The dispatcher returns redacted JSON."""
    assert isinstance(result, Completed)
    return default_registry.get(result.action).output_model.model_validate(result.output)


def test_registered_with_classes_and_descriptions() -> None:
    for name, klass in ACTIONS.items():
        spec = default_registry.get(name)
        assert spec.action_class == ActionClass(klass)
        doc = spec.func.__doc__ or ""
        assert len(doc.strip()) > 40, f"{name} needs a description for MCP clients"


@pytest.fixture
def loaded(dispatcher: Dispatcher, data_dir: Path) -> Dispatcher:
    _ok(
        dispatcher.call(
            "data_import_file", {"path": "data/transactions.parquet", "mode": "link"}, "ui"
        )
    )
    return dispatcher


def test_query_page_and_history(loaded: Dispatcher) -> None:
    out: QueryOut = _ok(
        loaded.call(
            "data_query", {"sql": "SELECT txn_id FROM transactions ORDER BY 1", "limit": 5}, "ui"
        )
    )
    assert out.status == "done"
    assert out.total_rows == 50_000
    assert out.page is not None
    assert out.page.rows == [[1], [2], [3], [4], [5]]
    assert out.result_id

    page: GetPageOut = _ok(
        loaded.call("data_get_page", {"result_id": out.result_id, "offset": 100, "limit": 3}, "cli")
    )
    assert page.page.rows == [[101], [102], [103]]
    assert page.total_rows == 50_000

    status: JobOut = _ok(loaded.call("data_job_status", {"job_id": out.job_id}, "ui"))
    assert status.status == "done"
    assert status.result_id == out.result_id

    history: HistoryOut = _ok(loaded.call("data_history", {"text": "txn_id"}, "ui"))
    assert history.total == 1
    assert history.entries[0].actor == "ui"


def test_query_not_read_only(loaded: Dispatcher) -> None:
    with pytest.raises(StelleError) as err:
        loaded.call("data_query", {"sql": "DROP VIEW transactions"}, "mcp:test")
    assert err.value.code == "query_not_read_only"


def test_failed_query_raises_its_error(loaded: Dispatcher) -> None:
    with pytest.raises(StelleError) as err:
        loaded.call("data_query", {"sql": "SELECT nope FROM transactions"}, "ui")
    assert err.value.code == "query_failed"


def test_slow_query_returns_job_then_cancel(loaded: Dispatcher) -> None:
    sql = "SELECT count(*) FROM range(200000) a, range(200000) b WHERE (a.range * b.range) % 7 = 3"
    out: QueryOut = _ok(loaded.call("data_query", {"sql": sql, "wait_seconds": 0.2}, "mcp:test"))
    assert out.status == "running"
    assert out.note and out.job_id in out.note
    started = time.monotonic()
    cancelled: JobOut = _ok(loaded.call("data_cancel_job", {"job_id": out.job_id}, "mcp:test"))
    assert cancelled.status == "cancelled"
    assert time.monotonic() - started < 1
    history: HistoryOut = _ok(loaded.call("data_history", {"status": "cancelled"}, "mcp:test"))
    assert history.entries[0].sql == sql


def test_mcp_row_cap(loaded: Dispatcher) -> None:
    out: QueryOut = _ok(
        loaded.call(
            "data_query", {"sql": "SELECT txn_id FROM transactions", "limit": 5000}, "mcp:test"
        )
    )
    assert out.page is not None
    assert len(out.page.rows) == MCP_MAX_ROWS
    assert out.page.truncated
    assert out.note and "data_get_page" in out.note and f"offset {MCP_MAX_ROWS}" in out.note

    ui: QueryOut = _ok(
        loaded.call("data_query", {"sql": "SELECT txn_id FROM transactions", "limit": 5000}, "ui")
    )
    assert ui.page is not None
    assert len(ui.page.rows) == 5000


def test_mcp_character_cap(loaded: Dispatcher) -> None:
    sql = "SELECT txn_id, repeat('x', 500) AS padding FROM transactions"
    out: QueryOut = _ok(loaded.call("data_query", {"sql": sql, "limit": 200}, "mcp:test"))
    assert out.page is not None
    size = len(json.dumps(out.page.rows, separators=(",", ":")))
    assert size <= MCP_MAX_CHARS
    assert 0 < len(out.page.rows) < 200
    assert out.page.truncated
    page: GetPageOut = _ok(
        loaded.call("data_get_page", {"result_id": out.result_id, "limit": 200}, "mcp:test")
    )
    assert len(json.dumps(page.page.rows, separators=(",", ":"))) <= MCP_MAX_CHARS


def test_mcp_long_cells_are_cut(loaded: Dispatcher) -> None:
    out: QueryOut = _ok(
        loaded.call("data_query", {"sql": "SELECT repeat('y', 50000) AS big"}, "mcp:test")
    )
    assert out.page is not None
    [[cell]] = out.page.rows
    assert len(cell) < 3000


def test_list_and_describe(loaded: Dispatcher) -> None:
    listed: ListSourcesOut = _ok(loaded.call("data_list_sources", {}, "mcp:test"))
    [source] = listed.sources
    assert source.tables[0].row_count == 50_000
    described = _ok(loaded.call("data_describe_table", {"table": "transactions"}, "mcp:test"))
    assert described.row_count == 50_000


def test_mcp_routing(loaded: Dispatcher, data_dir: Path) -> None:
    """Reads run; write and network go pending; remove is always pending."""
    out: QueryOut = _ok(loaded.call("data_query", {"sql": "SELECT 1 AS one"}, "mcp:test"))
    result_id = out.result_id
    calls: dict[str, dict[str, Any]] = {
        "data_list_sources": {},
        "data_describe_table": {"table": "transactions"},
        "data_query": {"sql": "SELECT count(*) FROM transactions"},
        "data_get_page": {"result_id": result_id},
        "data_job_status": {"job_id": out.job_id},
        "data_cancel_job": {"job_id": out.job_id},
        "data_history": {},
        "data_schema": {},
        "data_format_sql": {"sql": "select 1"},
        "data_explain_sql": {"sql": "DROP TABLE transactions"},
        "data_profile_table": {"table": "transactions"},
        "data_import_file": {"path": "data/game_events.parquet"},
        "data_create_table": {"name": "t2", "sql": "SELECT 1"},
        "data_export_result": {"result_id": result_id, "path": "out/one.csv"},
        "data_attach_database": {"name": "lite", "kind": "sqlite", "path": "data/x.sqlite"},
        "data_remove_source": {"name": "transactions"},
    }
    assert set(calls) == set(ACTIONS)

    for name, args in calls.items():
        result = loaded.call(name, args, "mcp:test")
        if ACTIONS[name] == "read":
            assert isinstance(result, Completed), name
        else:
            assert isinstance(result, Pending), name

    # With write and network allowed for the session, those run; destructive still waits.
    loaded.allowances.grant("write", "ui")
    loaded.allowances.grant("network", "ui")
    assert isinstance(
        loaded.call("data_create_table", calls["data_create_table"], "mcp:test"), Completed
    )
    assert isinstance(
        loaded.call("data_remove_source", calls["data_remove_source"], "mcp:test"), Pending
    )

    entries = loaded.audit.read(AuditFilter(actor="mcp:test"))
    assert {e.tool for e in entries} >= set(ACTIONS)


def test_approved_import_runs(loaded: Dispatcher) -> None:
    pending = loaded.call("data_import_file", {"path": "data/game_events.parquet"}, "mcp:claude")
    assert isinstance(pending, Pending)
    assert "data/game_events.parquet" in pending.summary
    approval = loaded.approve(pending.approval_id, "ui")
    assert approval.status == "approved"
    listed: ListSourcesOut = _ok(loaded.call("data_list_sources", {}, "ui"))
    assert {s.name for s in listed.sources} == {"transactions", "game_events"}


def test_export_and_remove_from_ui(loaded: Dispatcher, workspace: Any) -> None:
    out: QueryOut = _ok(
        loaded.call("data_query", {"sql": "SELECT * FROM transactions LIMIT 10"}, "ui")
    )
    exported = _ok(
        loaded.call(
            "data_export_result", {"result_id": out.result_id, "path": "out/ten.parquet"}, "ui"
        )
    )
    assert exported.rows == 10
    removed = _ok(loaded.call("data_remove_source", {"name": "transactions"}, "ui"))
    assert removed.name == "transactions"


def test_attach_refuses_plain_password(dispatcher: Dispatcher) -> None:
    with pytest.raises(StelleError) as err:
        dispatcher.call(
            "data_attach_database",
            {"name": "crm", "kind": "postgres", "database": "crm", "password": "hunter2"},
            "ui",
        )
    assert err.value.code == "plain_text_secret"
    assert "hunter2" not in err.value.message


def test_mcp_cannot_attach_writable(dispatcher: Dispatcher, workspace: Any) -> None:
    dispatcher.allowances.grant("network", "ui")
    with pytest.raises(StelleError) as err:
        dispatcher.call(
            "data_attach_database",
            {"name": "lite", "kind": "sqlite", "path": "x.sqlite", "read_only": False},
            "mcp:test",
        )
    assert err.value.code == "attach_failed"
