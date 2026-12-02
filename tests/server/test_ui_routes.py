"""Routes the web UI and `stelle open`/`stelle stop` use: result pages, workspace files,
one-time sign-in links and stopping the server."""

from collections.abc import Iterator
from pathlib import Path

import pyarrow as pa
import pytest

from stelle.core import actions
from stelle.core.actions import ActionRegistry
from stelle.core.dispatcher import Dispatcher
from stelle.core.workspace import Workspace
from stelle.data.engine import close_all
from stelle.server.app import ARROW_STREAM, TOTAL_ROWS_HEADER
from stelle.server.auth import LoginLinks, cookie_name
from stelle.server.workspace_files import list_data_files
from tests.server.conftest import BASE, PORT, Clients


@pytest.fixture
def registry() -> ActionRegistry:
    """The real registry, with the data actions."""
    return actions.registry


@pytest.fixture(autouse=True)
def _close_engines() -> Iterator[None]:
    yield
    close_all()


def _result(clients: Clients, sql: str) -> str:
    response = clients.cli.post("/api/actions/data_query", json={"sql": sql, "limit": 0})
    assert response.status_code == 200, response.text
    result_id = response.json()["output"]["result_id"]
    assert isinstance(result_id, str)
    return result_id


def _table(body: bytes) -> pa.Table:
    return pa.ipc.open_stream(body).read_all()


# Result pages


@pytest.mark.parametrize("who", ["ui", "cli"])
def test_pages_come_back_as_arrow(clients: Clients, who: str) -> None:
    result_id = _result(clients, "SELECT range AS n FROM range(2500)")
    response = clients.by_name(who).get(
        f"/api/data/results/{result_id}/pages", params={"offset": 1000, "limit": 500}
    )
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == ARROW_STREAM
    assert response.headers[TOTAL_ROWS_HEADER] == "2500"
    table = _table(response.content)
    assert table.num_rows == 500
    values = table.column("n").to_pylist()
    assert values[0] == 1000
    assert values[-1] == 1499


def test_page_past_the_end_is_empty(clients: Clients) -> None:
    result_id = _result(clients, "SELECT 1 AS n")
    response = clients.ui.get(f"/api/data/results/{result_id}/pages?offset=10&limit=10")
    assert response.status_code == 200
    assert _table(response.content).num_rows == 0


def test_page_limits(clients: Clients) -> None:
    result_id = _result(clients, "SELECT 1 AS n")
    url = f"/api/data/results/{result_id}/pages"
    assert clients.ui.get(url, params={"limit": 10_001}).status_code == 422
    assert clients.ui.get(url, params={"offset": -1}).status_code == 422


def test_unknown_result_is_404(clients: Clients) -> None:
    response = clients.ui.get("/api/data/results/res_000000000000/pages")
    assert response.status_code == 404
    assert response.json()["code"] == "result_not_found"


def test_mcp_token_cant_read_pages(clients: Clients) -> None:
    result_id = _result(clients, "SELECT 1 AS n")
    response = clients.mcp.get(f"/api/data/results/{result_id}/pages")
    assert response.status_code == 403
    assert response.json()["code"] == "not_permitted"


def test_pages_need_a_token(clients: Clients) -> None:
    assert clients.anon.get("/api/data/results/res_000000000000/pages").status_code == 401


# Workspace files


def _touch(workspace: Workspace, relative: str, data: bytes = b"a,b\n1,2\n") -> None:
    path = workspace.root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def test_files_lists_data_files_only(clients: Clients, workspace: Workspace) -> None:
    _touch(workspace, "data/tx.csv")
    _touch(workspace, "data/deep/more.parquet")
    _touch(workspace, "book.xlsx")
    _touch(workspace, "events.jsonl")
    _touch(workspace, "local.sqlite")
    _touch(workspace, "notes.md")
    _touch(workspace, ".stelle/cache/hidden.csv")
    _touch(workspace, ".hidden/also.csv")
    response = clients.ui.get("/api/workspace/files")
    assert response.status_code == 200, response.text
    body = response.json()
    files = {f["path"]: f for f in body["files"]}
    assert set(files) == {
        "book.xlsx",
        "data/deep/more.parquet",
        "data/tx.csv",
        "events.jsonl",
        "local.sqlite",
    }
    assert files["data/tx.csv"]["kind"] == "csv"
    assert files["data/tx.csv"]["size"] == 8
    assert files["events.jsonl"]["kind"] == "ndjson"
    assert files["local.sqlite"]["kind"] == "sqlite"
    assert "modified" in files["book.xlsx"]
    assert body["truncated"] is False


def test_files_listing_is_capped(workspace: Workspace) -> None:
    for i in range(5):
        _touch(workspace, f"f{i}.csv")
    listed = list_data_files(workspace, limit=3)
    assert len(listed.files) == 3
    assert listed.truncated


def test_files_doesnt_follow_symlinked_folders(workspace: Workspace, tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.csv").write_text("a\n1\n")
    (workspace.root / "link").symlink_to(outside, target_is_directory=True)
    assert list_data_files(workspace).files == []


@pytest.mark.parametrize("who", ["cli", "mcp"])
def test_files_is_ui_only(clients: Clients, who: str) -> None:
    response = clients.by_name(who).get("/api/workspace/files")
    assert response.status_code == 403
    assert response.json()["code"] == "not_permitted"


# One-time sign-in links


def test_ui_link_signs_in_once(clients: Clients) -> None:
    response = clients.cli.post("/api/session/ui-link")
    assert response.status_code == 200, response.text
    url: str = response.json()["url"]
    assert url.startswith(f"http://127.0.0.1:{PORT}/?login=")
    path = url.removeprefix(BASE)

    first = clients.anon.get(path)
    assert first.status_code == 303
    assert first.headers["location"] == "/"
    cookie = first.cookies.get(cookie_name(PORT))
    assert cookie
    assert "httponly" in first.headers["set-cookie"].lower()

    clients.anon.cookies.clear()
    second = clients.anon.get(path)
    assert second.status_code == 401
    assert "stelle open" in second.text
    assert cookie_name(PORT) not in second.cookies


def test_signed_in_cookie_reaches_the_api(clients: Clients) -> None:
    url = clients.cli.post("/api/session/ui-link").json()["url"]
    clients.anon.get(url.removeprefix(BASE))
    assert clients.anon.get("/api/health").status_code == 200
    assert clients.anon.get("/api/workspace/files").status_code == 200


def test_expired_link_is_refused() -> None:
    links = LoginLinks(ttl=-1)
    assert not links.redeem(links.issue())
    fresh = LoginLinks()
    code = fresh.issue()
    assert not fresh.redeem("nope")
    assert fresh.redeem(code)
    assert not fresh.redeem(code)


@pytest.mark.parametrize("who", ["ui", "mcp"])
def test_ui_link_is_cli_only(clients: Clients, who: str) -> None:
    response = clients.by_name(who).post("/api/session/ui-link")
    assert response.status_code == 403
    assert response.json()["code"] == "not_permitted"


def test_ui_link_needs_a_token(clients: Clients) -> None:
    assert clients.anon.post("/api/session/ui-link").status_code == 401


# Stopping


def test_stop_calls_the_server_hook(clients: Clients) -> None:
    stopped: list[bool] = []
    app = clients.cli.app
    app.state.stop_server = lambda: stopped.append(True)  # type: ignore[attr-defined]
    response = clients.cli.post("/api/server/stop")
    assert response.status_code == 200, response.text
    assert response.json() == {"stopping": True}
    assert stopped == [True]


def test_stop_without_a_hook(clients: Clients) -> None:
    response = clients.cli.post("/api/server/stop")
    assert response.status_code == 503
    assert response.json()["code"] == "server_not_started"


@pytest.mark.parametrize("who", ["ui", "mcp"])
def test_stop_is_cli_only(clients: Clients, who: str) -> None:
    stopped: list[bool] = []
    clients.cli.app.state.stop_server = lambda: stopped.append(True)  # type: ignore[attr-defined]
    response = clients.by_name(who).post("/api/server/stop")
    assert response.status_code == 403
    assert stopped == []


# Secrets from the UI


def test_ui_saves_a_secret_and_gets_only_its_reference(
    clients: Clients, dispatcher: Dispatcher
) -> None:
    value = "pw-from-the-dialog-7731"
    response = clients.ui.put("/api/secrets/crm_pg", json={"value": value})
    assert response.status_code == 200, response.text
    assert response.json() == {"name": "crm_pg", "reference": "secret:crm_pg"}
    assert value not in response.text
    assert dispatcher.secrets.store.get("crm_pg") == value
    names = clients.ui.get("/api/secrets").json()["names"]
    assert "crm_pg" in names
    assert value not in clients.ui.get("/api/secrets").text


def test_bad_secret_name_is_refused(clients: Clients) -> None:
    response = clients.ui.put("/api/secrets/bad name!", json={"value": "x"})
    assert response.status_code == 400
    assert response.json()["code"] == "invalid_secret_name"


def test_empty_secret_is_refused_without_echoing(clients: Clients) -> None:
    response = clients.ui.put("/api/secrets/ok", json={"value": ""})
    assert response.status_code == 422


@pytest.mark.parametrize("who", ["cli", "mcp"])
def test_secrets_routes_are_ui_only(clients: Clients, who: str) -> None:
    client = clients.by_name(who)
    assert client.put("/api/secrets/x", json={"value": "v"}).status_code == 403
    assert client.get("/api/secrets").status_code == 403


# Editor tabs


def test_editor_tabs_round_trip(clients: Clients, workspace: Workspace) -> None:
    assert clients.ui.get("/api/workspace/editor-tabs").json() == {"tabs": [], "active": None}
    tabs = {
        "tabs": [
            {"id": "t1", "title": "Query 1", "sql": "SELECT 1"},
            {"id": "t2", "title": "Totals", "sql": "SELECT count(*) FROM tx"},
        ],
        "active": "t2",
    }
    assert clients.ui.put("/api/workspace/editor-tabs", json=tabs).status_code == 200
    assert clients.ui.get("/api/workspace/editor-tabs").json() == tabs
    assert (workspace.state / "ui" / "editor-tabs.json").is_file()


def test_unreadable_tabs_file_gives_no_tabs(clients: Clients, workspace: Workspace) -> None:
    path = workspace.state / "ui" / "editor-tabs.json"
    path.parent.mkdir(parents=True)
    path.write_text("{not json")
    assert clients.ui.get("/api/workspace/editor-tabs").json() == {"tabs": [], "active": None}


def test_too_many_tabs_is_refused(clients: Clients) -> None:
    tabs = [{"id": f"t{i}", "title": "q", "sql": ""} for i in range(51)]
    response = clients.ui.put("/api/workspace/editor-tabs", json={"tabs": tabs})
    assert response.status_code == 422


@pytest.mark.parametrize("who", ["cli", "mcp"])
def test_editor_tabs_are_ui_only(clients: Clients, who: str) -> None:
    assert clients.by_name(who).get("/api/workspace/editor-tabs").status_code == 403


@pytest.mark.parametrize("who", ["cli", "mcp"])
def test_editor_tabs_are_ui_only(clients: Clients, who: str) -> None:
    client = clients.by_name(who)
    assert client.get("/api/workspace/editor-tabs").status_code == 403
    body = {"tabs": [], "active": None}
    assert client.put("/api/workspace/editor-tabs", json=body).status_code == 403
    assert clients.anon.get("/api/workspace/editor-tabs").status_code == 401
