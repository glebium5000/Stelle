"""The routes the web UI uses to work on an open notebook, with each of the three tokens."""

import time
from collections.abc import Iterator
from typing import Any

import pyarrow as pa
import pytest

from stelle.core import actions
from stelle.core.actions import ActionRegistry
from stelle.core.dispatcher import Dispatcher
from stelle.core.workspace import Workspace
from stelle.data.engine import close_all
from stelle.server.notebook_routes import ARROW_STREAM, TOTAL_ROWS_HEADER
from tests.core.helpers import SECRET_NAME, SECRET_VALUE
from tests.server.conftest import Clients

NOTEBOOK = (
    "# Demo\n\n"
    "```sql {#numbers}\nselect range as n from range(2500)\n```\n\n"
    "```sql {#total}\nselect sum(n)::bigint as total from numbers\n```\n"
)
BASE = "/api/data/notebooks"


@pytest.fixture
def registry() -> ActionRegistry:
    """The real registry, with the data actions."""
    return actions.registry


@pytest.fixture(autouse=True)
def _close_engines() -> Iterator[None]:
    yield
    close_all()


@pytest.fixture
def notebook(workspace: Workspace) -> str:
    (workspace.notebooks / "demo.md").write_text(NOTEBOOK, encoding="utf-8")
    return "demo"


def read(clients: Clients, name: str = "demo") -> dict[str, Any]:
    response = clients.ui.post("/api/actions/data_read_notebook", json={"notebook": name})
    assert response.status_code == 200, response.text
    output: dict[str, Any] = response.json()["output"]
    return output


def cell(view: dict[str, Any], cell_id: str) -> dict[str, Any]:
    found: dict[str, Any] = next(c for c in view["cells"] if c["id"] == cell_id)
    return found


def run_all(clients: Clients, name: str = "demo") -> None:
    response = clients.ui.post(
        "/api/actions/data_run_notebook_cell", json={"notebook": name, "scope": "all"}
    )
    assert response.status_code == 200, response.text
    assert response.json()["output"]["status"] == "done"


# Who can call what


ROUTES: list[tuple[str, str, dict[str, Any] | None]] = [
    ("POST", BASE, {"name": "new"}),
    (
        "POST",
        f"{BASE}/proposal-diff",
        {"notebook": "demo", "language": "sql", "source": "select 1"},
    ),
    ("POST", f"{BASE}/demo/rename", {"new_name": "renamed"}),
    ("POST", f"{BASE}/demo/edit", {"ops": [{"op": "insert", "kind": "sql", "source": "select 1"}]}),
    ("POST", f"{BASE}/demo/save", None),
    ("POST", f"{BASE}/demo/resolve", {"keep": "mine"}),
    ("POST", f"{BASE}/demo/cancel", None),
    ("POST", f"{BASE}/demo/close", None),
    ("GET", f"{BASE}/demo/outputs/{'0' * 32}/pages", None),
    ("DELETE", f"{BASE}/demo", None),
]


@pytest.mark.parametrize(("method", "path", "body"), ROUTES)
def test_mcp_token_is_refused_and_no_token_is_unauthenticated(
    clients: Clients, notebook: str, method: str, path: str, body: dict[str, Any] | None
) -> None:
    refused = clients.mcp.request(method, path, json=body)
    assert refused.status_code == 403, refused.text
    assert refused.json()["code"] == "not_permitted"
    anonymous = clients.anon.request(method, path, json=body)
    assert anonymous.status_code == 401
    # Nothing happened.
    assert read(clients)["version"] == 1
    assert [n["name"] for n in _list(clients)] == ["demo"]


@pytest.mark.parametrize("who", ["ui", "cli"])
@pytest.mark.parametrize(("method", "path", "body"), ROUTES[:-2])
def test_ui_and_cli_tokens_are_let_in(
    clients: Clients,
    notebook: str,
    who: str,
    method: str,
    path: str,
    body: dict[str, Any] | None,
) -> None:
    response = clients.by_name(who).request(method, path, json=body)
    assert response.status_code == 200, response.text


def _list(clients: Clients) -> list[dict[str, Any]]:
    response = clients.ui.post("/api/actions/data_list_notebooks", json={})
    notebooks: list[dict[str, Any]] = response.json()["output"]["notebooks"]
    return notebooks


# Files


def test_create_rename_and_delete(clients: Clients, workspace: Workspace) -> None:
    created = clients.ui.post(BASE, json={"name": "Q3 report"})
    assert created.status_code == 200, created.text
    assert created.json()["path"] == "notebooks/Q3 report.md"
    assert (workspace.notebooks / "Q3 report.md").read_text(encoding="utf-8") == "# Q3 report\n"

    again = clients.ui.post(BASE, json={"name": "Q3 report"})
    assert again.status_code == 409
    assert again.json()["code"] == "notebook_exists"
    bad = clients.ui.post(BASE, json={"name": "../escape"})
    assert bad.status_code == 400
    assert bad.json()["code"] == "invalid_notebook_name"

    renamed = clients.ui.post(f"{BASE}/Q3 report/rename", json={"new_name": "q3"})
    assert renamed.status_code == 200, renamed.text
    assert [n["name"] for n in _list(clients)] == ["q3"]

    deleted = clients.ui.delete(f"{BASE}/q3")
    assert deleted.json() == {"deleted": "q3"}
    assert _list(clients) == []
    missing = clients.ui.delete(f"{BASE}/q3")
    assert missing.status_code == 404


def test_rename_keeps_outputs_and_delete_drops_views(
    clients: Clients, notebook: str, workspace: Workspace
) -> None:
    run_all(clients)
    clients.ui.post(f"{BASE}/demo/rename", json={"new_name": "moved"})
    view = read(clients, "moved")
    assert view["sql_schema"] == "nb_moved"
    assert cell(view, "total")["state"] == "fresh"
    old = clients.ui.post("/api/actions/data_query", json={"sql": "select * from nb_demo.total"})
    assert old.status_code == 400

    run_all(clients, "moved")
    clients.ui.delete(f"{BASE}/moved")
    gone = clients.ui.post("/api/actions/data_query", json={"sql": "select * from nb_moved.total"})
    assert gone.status_code == 400
    assert not (workspace.cache_dir / "notebooks" / "nb_moved").exists()


# The open copy


def test_edit_save_and_version(clients: Clients, notebook: str, workspace: Workspace) -> None:
    path = workspace.notebooks / "demo.md"
    view = read(clients)
    assert view["unsaved"] is False
    total = cell(view, "total")

    edited = clients.ui.post(
        f"{BASE}/demo/edit",
        json={
            "version": view["version"],
            "ops": [
                {
                    "op": "set_source",
                    "cell": total["key"],
                    "source": "select max(n) as top from numbers",
                },
                {"op": "insert", "after": total["key"], "kind": "python", "source": "1 + 1"},
                {"op": "insert", "after": None, "kind": "prose", "source": "Read me first."},
            ],
        },
    )
    assert edited.status_code == 200, edited.text
    body = edited.json()
    assert len(body["created"]) == 2
    after = body["notebook"]
    assert after["unsaved"] is True
    assert after["version"] == view["version"] + 1
    # Text added next to prose joins it: prose is whatever sits between two cells.
    assert [c["kind"] for c in after["cells"]] == ["prose", "sql", "sql", "python"]
    assert after["cells"][0]["source"] == "Read me first.\n\n# Demo"
    assert body["created"][1] == after["cells"][0]["key"]
    assert after["cells"][-1]["id"] == "cell_1"
    assert cell(after, "total")["key"] == total["key"]
    # Nothing is written until save.
    assert path.read_text(encoding="utf-8") == NOTEBOOK

    stale = clients.ui.post(
        f"{BASE}/demo/edit",
        json={"version": view["version"], "ops": [{"op": "delete", "cell": total["key"]}]},
    )
    assert stale.status_code == 409
    assert stale.json()["code"] == "notebook_changed"

    saved = clients.ui.post(f"{BASE}/demo/save")
    assert saved.status_code == 200, saved.text
    assert saved.json()["unsaved"] is False
    assert path.read_text(encoding="utf-8") == (
        "Read me first.\n\n"
        "# Demo\n\n"
        "```sql {#numbers}\nselect range as n from range(2500)\n```\n\n"
        "```sql {#total}\nselect max(n) as top from numbers\n```\n\n"
        "```python {#cell_1}\n1 + 1\n```\n"
    )


def test_save_without_edits_leaves_the_file_byte_identical(
    clients: Clients, workspace: Workspace
) -> None:
    path = workspace.notebooks / "odd.md"
    data = (
        b"\xef\xbb\xbf# Odd\r\n\r\n```sql   {#a .x  k=v}\r\nselect 1\r\n```\r\ncaf\xe9 no newline"
    )
    path.write_bytes(data)
    read(clients, "odd")
    assert clients.ui.post(f"{BASE}/odd/save").status_code == 200
    assert path.read_bytes() == data


def test_edit_errors(clients: Clients, notebook: str) -> None:
    cases: list[tuple[dict[str, Any], int, str]] = [
        ({"op": "set_source", "cell": "nope", "source": "x"}, 404, "cell_not_found"),
        ({"op": "delete", "cell": "nope"}, 404, "cell_not_found"),
        ({"op": "insert", "after": "nope", "kind": "sql"}, 404, "cell_not_found"),
        ({"op": "insert", "kind": "prose", "source": " "}, 400, "invalid_cell"),
        ({"op": "insert", "kind": "sql", "id": "bad id"}, 400, "invalid_cell"),
        ({"op": "frobnicate"}, 422, "invalid_request"),
    ]
    for op, status, code in cases:
        response = clients.ui.post(f"{BASE}/demo/edit", json={"ops": [op]})
        assert response.status_code == status, response.text
        assert response.json()["code"] == code
    assert read(clients)["unsaved"] is False


def test_external_change_is_picked_up_when_nothing_is_unsaved(
    clients: Clients, notebook: str, workspace: Workspace
) -> None:
    view = read(clients)
    numbers = cell(view, "numbers")
    path = workspace.notebooks / "demo.md"
    path.write_text(NOTEBOOK + "\nAdded in another editor.\n", encoding="utf-8")
    after = read(clients)
    assert after["version"] == view["version"] + 1
    assert after["conflict"] is False
    assert after["cells"][-1]["source"] == "Added in another editor."
    # Cells that didn't change keep their keys, so the page doesn't jump.
    assert cell(after, "numbers")["key"] == numbers["key"]


def test_external_change_with_unsaved_edits_asks_which_to_keep(
    clients: Clients, notebook: str, workspace: Workspace
) -> None:
    path = workspace.notebooks / "demo.md"
    on_disk = NOTEBOOK + "\nAdded in another editor.\n"

    def edit_then_change_on_disk() -> None:
        path.write_text(NOTEBOOK, encoding="utf-8")
        clients.ui.post(f"{BASE}/demo/resolve", json={"keep": "disk"})
        clients.ui.post(
            f"{BASE}/demo/edit",
            json={"ops": [{"op": "insert", "kind": "sql", "source": "select 7", "id": "mine"}]},
        )
        path.write_text(on_disk, encoding="utf-8")

    edit_then_change_on_disk()
    view = read(clients)
    assert view["conflict"] is True and view["unsaved"] is True
    assert cell(view, "mine")["source"] == "select 7"
    refused = clients.ui.post(f"{BASE}/demo/save")
    assert refused.status_code == 409
    assert path.read_text(encoding="utf-8") == on_disk

    # Keep the file: the edits go.
    kept_disk = clients.ui.post(f"{BASE}/demo/resolve", json={"keep": "disk"}).json()
    assert kept_disk["conflict"] is False and kept_disk["unsaved"] is False
    assert [c["id"] for c in kept_disk["cells"]].count("mine") == 0

    # Keep the edits: saving then overwrites the file.
    edit_then_change_on_disk()
    kept_mine = clients.ui.post(f"{BASE}/demo/resolve", json={"keep": "mine"}).json()
    assert kept_mine["conflict"] is False and kept_mine["unsaved"] is True
    assert clients.ui.post(f"{BASE}/demo/save").status_code == 200
    text = path.read_text(encoding="utf-8")
    assert "```sql {#mine}" in text
    assert "Added in another editor." not in text


def test_notebook_deleted_on_disk(clients: Clients, notebook: str, workspace: Workspace) -> None:
    read(clients)
    (workspace.notebooks / "demo.md").unlink()
    response = clients.ui.post("/api/actions/data_read_notebook", json={"notebook": "demo"})
    assert response.status_code == 404
    assert response.json()["code"] == "notebook_not_found"


# Outputs


@pytest.mark.parametrize("who", ["ui", "cli"])
def test_output_pages_come_back_as_arrow(clients: Clients, notebook: str, who: str) -> None:
    run_all(clients)
    output = cell(read(clients), "numbers")["output"]
    response = clients.by_name(who).get(
        f"{BASE}/demo/outputs/{output['key']}/pages", params={"offset": 1000, "limit": 500}
    )
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == ARROW_STREAM
    assert response.headers[TOTAL_ROWS_HEADER] == "2500"
    table = pa.ipc.open_stream(response.content).read_all()
    assert table.num_rows == 500
    assert table.column("n").to_pylist()[0] == 1000


def test_output_page_errors(clients: Clients, notebook: str) -> None:
    for key in ("0" * 32, "not-a-key", "..%2f..%2fsecrets"):
        response = clients.ui.get(f"{BASE}/demo/outputs/{key}/pages")
        assert response.status_code == 404, response.text
    assert clients.ui.get(f"{BASE}/nope/outputs/{'0' * 32}/pages").status_code == 404
    run_all(clients)
    key = cell(read(clients), "numbers")["output"]["key"]
    too_many = clients.ui.get(f"{BASE}/demo/outputs/{key}/pages", params={"limit": 10_001})
    assert too_many.status_code == 422


def test_cancel_and_close(clients: Clients, workspace: Workspace) -> None:
    slow = "select count(*) from range(200000) a, range(200000) b where (a.range * b.range) % 7 = 3"
    (workspace.notebooks / "slow.md").write_text(
        f"```sql {{#slow}}\n{slow}\n```\n\n```python {{#py}}\n1\n```\n", encoding="utf-8"
    )
    started = clients.ui.post(
        "/api/actions/data_run_notebook_cell",
        json={"notebook": "slow", "cell": "slow", "wait_seconds": 0.3},
    )
    assert started.json()["output"]["status"] == "running"
    cancelled = clients.ui.post(f"{BASE}/slow/cancel")
    assert cancelled.status_code == 200
    view = read(clients, "slow")
    deadline = time.monotonic() + 5
    while view["running"] and time.monotonic() < deadline:
        time.sleep(0.02)
        view = read(clients, "slow")
    assert cell(view, "slow")["state"] == "stale"
    assert cell(view, "slow")["note"] == "Cancelled."

    clients.ui.post("/api/actions/data_run_notebook_cell", json={"notebook": "slow", "cell": "py"})
    assert read(clients, "slow")["kernel"] == "idle"
    assert clients.ui.post(f"{BASE}/slow/close").json() == {"closed": "slow"}
    assert read(clients, "slow")["kernel"] == "not_started"
    # Closing a notebook that isn't open is fine.
    assert clients.ui.post(f"{BASE}/never-opened/close").status_code == 200


# The diff for the approvals screen


def test_proposal_diff_previews_without_writing(
    clients: Clients, notebook: str, workspace: Workspace
) -> None:
    path = workspace.notebooks / "demo.md"
    response = clients.ui.post(
        f"{BASE}/proposal-diff",
        json={
            "notebook": "demo",
            "cell": "total",
            "language": "sql",
            "source": "select 0 as total",
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["change"] == "changed"
    assert body["creates_notebook"] is False
    assert "-select sum(n)::bigint as total from numbers" in body["diff"]
    assert "+select 0 as total" in body["diff"]
    assert path.read_text(encoding="utf-8") == NOTEBOOK

    python = clients.ui.post(
        f"{BASE}/proposal-diff", json={"notebook": "brand_new", "source": "print(1)"}
    ).json()
    assert python["creates_notebook"] is True
    assert "+```python {#cell_1}" in python["diff"]
    assert not (workspace.notebooks / "brand_new.md").exists()

    broken = clients.ui.post(
        f"{BASE}/proposal-diff",
        json={"notebook": "demo", "language": "sql", "source": "select 1", "after": "nope"},
    ).json()
    assert broken["diff"] == ""
    assert broken["error"]["code"] == "cell_not_found"


def test_views_and_diffs_are_redacted(
    clients: Clients, dispatcher: Dispatcher, workspace: Workspace
) -> None:
    dispatcher.secrets.resolve(f"secret:{SECRET_NAME}")
    (workspace.notebooks / "leaky.md").write_text(
        f"```sql {{#leak}}\nselect '{SECRET_VALUE}' as password\n```\n", encoding="utf-8"
    )
    view = read(clients, "leaky")
    key = view["cells"][0]["key"]
    responses = [
        clients.ui.post(
            f"{BASE}/leaky/edit", json={"ops": [{"op": "set_id", "cell": key, "id": "x"}]}
        ),
        clients.ui.post(f"{BASE}/leaky/save"),
        clients.ui.post(f"{BASE}/leaky/cancel"),
        clients.ui.post(
            f"{BASE}/proposal-diff",
            json={"notebook": "leaky", "cell": "x", "language": "sql", "source": "select 1"},
        ),
    ]
    for response in responses:
        assert response.status_code == 200, response.text
        assert SECRET_VALUE not in response.text


# Drafts


def _edit_total(clients: Clients, source: str) -> dict[str, Any]:
    view = read(clients)
    edited = clients.ui.post(
        f"{BASE}/demo/edit",
        json={
            "version": view["version"],
            "ops": [{"op": "set_source", "cell": cell(view, "total")["key"], "source": source}],
        },
    )
    assert edited.status_code == 200, edited.text
    notebook: dict[str, Any] = edited.json()["notebook"]
    return notebook


def _restart() -> None:
    """What a server restart does to notebooks: every open copy is gone."""
    close_all()


def test_unsaved_edits_survive_a_restart(
    clients: Clients, notebook: str, workspace: Workspace
) -> None:
    drafts = workspace.state / "drafts"
    _edit_total(clients, "select 42 as answer")
    assert (drafts / "demo.md").read_text(encoding="utf-8") == NOTEBOOK.replace(
        "select sum(n)::bigint as total from numbers", "select 42 as answer"
    )
    assert (drafts / "demo.json").is_file()

    _restart()
    view = read(clients)
    # The file is as it was; the draft is offered, not applied.
    assert cell(view, "total")["source"] == "select sum(n)::bigint as total from numbers"
    assert view["unsaved"] is False
    assert view["draft"]["file_changed"] is False

    restored = clients.ui.post(f"{BASE}/demo/draft", json={"keep": "restore"})
    assert restored.status_code == 200, restored.text
    after = restored.json()
    assert after["draft"] is None
    assert after["unsaved"] is True
    assert cell(after, "total")["source"] == "select 42 as answer"

    saved = clients.ui.post(f"{BASE}/demo/save")
    assert saved.status_code == 200
    assert not (drafts / "demo.md").exists()
    assert not (drafts / "demo.json").exists()
    assert "select 42 as answer" in (workspace.notebooks / "demo.md").read_text(encoding="utf-8")


def test_a_draft_can_be_discarded(clients: Clients, notebook: str, workspace: Workspace) -> None:
    drafts = workspace.state / "drafts"
    _edit_total(clients, "select 42 as answer")
    _restart()
    (workspace.notebooks / "demo.md").write_text(NOTEBOOK + "\nMore.\n", encoding="utf-8")
    view = read(clients)
    assert view["draft"]["file_changed"] is True

    # Typing while the draft is offered doesn't overwrite it.
    _edit_total(clients, "select 7 as other")
    assert "select 42 as answer" in (drafts / "demo.md").read_text(encoding="utf-8")

    discarded = clients.ui.post(f"{BASE}/demo/draft", json={"keep": "discard"})
    assert discarded.status_code == 200
    body = discarded.json()
    assert body["draft"] is None
    # Edits made since stay, and are now the draft.
    assert cell(body, "total")["source"] == "select 7 as other"
    assert "select 7 as other" in (drafts / "demo.md").read_text(encoding="utf-8")


def test_discard_goes_back_to_the_file(
    clients: Clients, notebook: str, workspace: Workspace
) -> None:
    drafts = workspace.state / "drafts"
    _edit_total(clients, "select 42 as answer")
    assert (drafts / "demo.md").exists()
    discarded = clients.ui.post(f"{BASE}/demo/discard")
    assert discarded.status_code == 200, discarded.text
    body = discarded.json()
    assert body["unsaved"] is False
    assert cell(body, "total")["source"] == "select sum(n)::bigint as total from numbers"
    assert not (drafts / "demo.md").exists()
    assert (workspace.notebooks / "demo.md").read_text(encoding="utf-8") == NOTEBOOK


def test_undoing_an_edit_removes_the_draft(
    clients: Clients, notebook: str, workspace: Workspace
) -> None:
    _edit_total(clients, "select 42 as answer")
    _edit_total(clients, "select sum(n)::bigint as total from numbers")
    assert not (workspace.state / "drafts" / "demo.md").exists()


def test_drafts_follow_rename_and_go_with_delete(
    clients: Clients, notebook: str, workspace: Workspace
) -> None:
    drafts = workspace.state / "drafts"
    _edit_total(clients, "select 42 as answer")
    _restart()
    renamed = clients.ui.post(f"{BASE}/demo/rename", json={"new_name": "moved"})
    assert renamed.status_code == 200, renamed.text
    assert not (drafts / "demo.md").exists()
    view = read(clients, "moved")
    assert view["draft"] is not None
    assert clients.ui.delete(f"{BASE}/moved").status_code == 200
    assert not (drafts / "moved.md").exists()
    assert not (drafts / "moved.json").exists()


def test_a_damaged_draft_is_ignored(clients: Clients, notebook: str, workspace: Workspace) -> None:
    drafts = workspace.state / "drafts"
    _edit_total(clients, "select 42 as answer")
    _restart()
    (drafts / "demo.md").write_text("half a dra", encoding="utf-8")
    assert read(clients)["draft"] is None


def test_mcp_clients_neither_see_nor_touch_drafts(
    clients: Clients, notebook: str, workspace: Workspace
) -> None:
    _edit_total(clients, "select 42 as answer")
    _restart()
    response = clients.mcp.post("/api/actions/data_read_notebook", json={"notebook": "demo"})
    assert response.status_code == 200
    assert response.json()["output"].get("draft") is None
    for route in ("draft", "discard"):
        refused = clients.mcp.post(f"{BASE}/demo/{route}", json={"keep": "restore"})
        assert refused.status_code == 403
