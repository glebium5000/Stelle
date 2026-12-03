"""With `log_ui_and_cli` on, changes the UI and CLI make outside actions are audited too."""

import json
from collections.abc import Iterator
from typing import Any

import pytest

from stelle.core import actions
from stelle.core.actions import ActionRegistry
from stelle.core.dispatcher import Dispatcher
from stelle.core.workspace import Workspace
from stelle.data.engine import close_all
from tests.core.helpers import SECRET_VALUE
from tests.server.conftest import Clients

BASE = "/api/data/notebooks"


@pytest.fixture
def registry() -> ActionRegistry:
    return actions.registry


@pytest.fixture(autouse=True)
def _close_engines() -> Iterator[None]:
    yield
    close_all()


def entries(workspace: Workspace) -> list[dict[str, Any]]:
    if not workspace.audit_file.exists():
        return []
    lines = workspace.audit_file.read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines]


def notebook_changes(clients: Clients) -> None:
    assert clients.ui.post(BASE, json={"name": "first"}).status_code == 200
    view = clients.ui.post("/api/actions/data_read_notebook", json={"notebook": "first"}).json()
    ops = [{"op": "insert", "after": None, "kind": "sql", "source": "select 1 as x"}]
    edit = clients.ui.post(
        f"{BASE}/first/edit", json={"version": view["output"]["version"], "ops": ops}
    )
    assert edit.status_code == 200, edit.text
    assert clients.cli.post(f"{BASE}/first/save").status_code == 200
    renamed = clients.ui.post(f"{BASE}/first/rename", json={"new_name": "second"})
    assert renamed.status_code == 200
    assert clients.ui.delete(f"{BASE}/second").status_code == 200
    assert clients.ui.delete(f"{BASE}/second").status_code == 404
    assert clients.ui.put("/api/secrets/api_key", json={"value": SECRET_VALUE}).status_code == 200


def test_nothing_is_logged_by_default(clients: Clients, workspace: Workspace) -> None:
    notebook_changes(clients)
    assert entries(workspace) == []


def test_ui_and_cli_changes_are_logged_when_asked(
    clients: Clients, workspace: Workspace, dispatcher: Dispatcher
) -> None:
    dispatcher.settings.audit.log_ui_and_cli = True
    notebook_changes(clients)
    logged = entries(workspace)
    # data_read_notebook is an action, so it's logged by the dispatcher as before.
    changes = [e for e in logged if not e["tool"].startswith("data_")]
    assert [(e["actor"], e["tool"], e["action_class"], e["result"]["status"]) for e in changes] == [
        ("ui", "notebook_create", "write", "ok"),
        ("cli", "notebook_save", "write", "ok"),
        ("ui", "notebook_rename", "write", "ok"),
        ("ui", "notebook_delete", "destructive", "ok"),
        ("ui", "notebook_delete", "destructive", "error"),
        ("ui", "secret_set", "write", "ok"),
    ]
    save = changes[1]
    assert save["args"] == {"notebook": "first"}
    assert list(save["hashes"]) == ["notebooks/first.md"]
    assert len(save["hashes"]["notebooks/first.md"]) == 64
    assert changes[2]["args"] == {"notebook": "first", "new_name": "second"}
    assert changes[4]["result"]["code"] == "notebook_not_found"
    assert changes[5]["args"] == {"name": "api_key"}
    assert SECRET_VALUE not in workspace.audit_file.read_text(encoding="utf-8")
    verified = clients.ui.get("/api/audit/verify").json()
    assert verified["ok"] is True


def test_source_changes_from_the_ui_are_logged_when_asked(
    clients: Clients, workspace: Workspace, dispatcher: Dispatcher
) -> None:
    dispatcher.settings.audit.log_ui_and_cli = True
    (workspace.root / "people.csv").write_text("name,age\nAda,36\n", encoding="utf-8")
    imported = clients.ui.post(
        "/api/actions/data_import_file", json={"path": "people.csv", "mode": "import"}
    )
    assert imported.status_code == 200, imported.text
    removed = clients.ui.post("/api/actions/data_remove_source", json={"name": "people"})
    assert removed.status_code == 200, removed.text
    tools = [(e["actor"], e["tool"]) for e in entries(workspace)]
    assert ("ui", "data_import_file") in tools
    assert ("ui", "data_remove_source") in tools


def test_these_changes_are_not_mcp_tools(clients: Clients) -> None:
    tools = {t["name"] for t in clients.mcp.get("/api/tools").json()}
    assert not tools & {
        "notebook_create",
        "notebook_save",
        "notebook_rename",
        "notebook_delete",
        "secret_set",
        "secret_delete",
    }
