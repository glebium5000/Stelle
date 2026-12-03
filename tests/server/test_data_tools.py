"""The server loads the data actions, so MCP clients get them as tools."""

import threading
import time

import httpx2 as httpx
import pytest

from stelle.core import actions
from stelle.core.actions import ActionRegistry
from stelle.core.dispatcher import Dispatcher
from tests.server.conftest import Clients


@pytest.fixture
def registry() -> ActionRegistry:
    """The real registry, as `stelle serve` uses it."""
    return actions.registry


def test_data_actions_are_tools(clients: Clients) -> None:
    tools = {t["name"]: t for t in clients.mcp.get("/api/tools").json()}
    assert {"data_list_sources", "data_query", "data_import_file", "data_remove_source"} <= set(
        tools
    )
    assert tools["data_query"]["needs_approval"] == "never"
    assert tools["data_import_file"]["needs_approval"] == "unless_allowed"
    assert tools["data_remove_source"]["needs_approval"] == "always"


def test_data_query_over_http(clients: Clients) -> None:
    response = clients.mcp.post("/api/actions/data_query", json={"sql": "SELECT 41 + 1 AS answer"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["output"]["total_rows"] == 1


def test_explain_too_complex_over_http(clients: Clients) -> None:
    sql = "SELECT * FROM t WHERE " + " OR ".join(f"a = {i}" for i in range(1_000))
    response = clients.mcp.post("/api/actions/data_explain_sql", json={"sql": sql})
    assert response.status_code == 400, response.text
    assert response.json()["code"] == "explain_too_complex"


def test_server_answers_while_an_explain_runs(clients: Clients, dispatcher: Dispatcher) -> None:
    dispatcher.settings.data.explain_timeout_seconds = 3
    ctes = ", ".join(f"c{i} AS (SELECT * FROM {f'c{i - 1}' if i else 't'})" for i in range(1_000))
    sql = f"WITH {ctes} SELECT * FROM c999"
    results: list[httpx.Response] = []
    worker = threading.Thread(
        target=lambda: results.append(
            clients.ui.post("/api/actions/data_explain_sql", json={"sql": sql})
        )
    )
    started = time.monotonic()
    worker.start()
    time.sleep(0.3)
    slowest = 0.0
    while worker.is_alive():
        before = time.monotonic()
        assert clients.ui.get("/api/health").status_code == 200
        slowest = max(slowest, time.monotonic() - before)
        time.sleep(0.1)
    worker.join()
    assert slowest < 1
    assert time.monotonic() - started < 5
    assert results[0].status_code == 400
    body = results[0].json()
    assert body["code"] == "explain_too_complex"
    assert "longer than 3 seconds" in body["message"]
