"""The server loads the data actions, so MCP clients get them as tools."""

import pytest

from stelle.core import actions
from stelle.core.actions import ActionRegistry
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
