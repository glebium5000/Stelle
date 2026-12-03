"""The routes the chart gallery and the approvals screen use, with each of the three tokens."""

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from stelle.core import actions
from stelle.core.actions import ActionRegistry
from stelle.core.dispatcher import Dispatcher
from stelle.core.workspace import Workspace
from stelle.data.engine import close_all
from tests.server.conftest import Clients

BASE = "/api/data/charts"
NOTEBOOKS = "/api/data/notebooks"

LINE = json.dumps(
    {
        "mark": "line",
        "encoding": {
            "x": {"field": "order_date", "type": "temporal"},
            "y": {"field": "revenue", "type": "quantitative"},
        },
    },
    indent=2,
)
NOTEBOOK = (
    "# Sales\n\n"
    "```sql {#sales}\n"
    "select (date '2026-01-01' + range::integer) as order_date,\n"
    "  (range * 10.5)::double as revenue,\n"
    "  case when range % 2 = 0 then 'north' else 'south' end as region\n"
    "from range(40)\n"
    "```\n\n"
    f"```vega-lite {{#by_day data=sales}}\n{LINE}\n```\n"
)
APPLY = {"notebook": "sales", "cell": "sales", "template": "stacked_area"}
SAVE = {"notebook": "sales", "cell": "by_day", "name": "Daily line"}


@pytest.fixture
def registry() -> ActionRegistry:
    """The real registry, with the data actions."""
    return actions.registry


@pytest.fixture(autouse=True)
def _close_engines() -> Iterator[None]:
    yield
    close_all()


@pytest.fixture
def notebook(clients: Clients, workspace: Workspace) -> Path:
    path = workspace.notebooks / "sales.md"
    path.write_text(NOTEBOOK, encoding="utf-8")
    ran = clients.ui.post(
        "/api/actions/data_run_notebook_cell", json={"notebook": "sales", "scope": "all"}
    )
    assert ran.status_code == 200 and ran.json()["output"]["status"] == "done", ran.text
    return path


ROUTES: list[tuple[str, dict[str, Any]]] = [
    (f"{BASE}/preview", APPLY),
    (f"{BASE}/render", APPLY),
    (f"{BASE}/apply-diff", APPLY),
    (f"{BASE}/save-draft", SAVE),
    (f"{BASE}/save", {**SAVE, "scope": "user"}),
]


@pytest.mark.parametrize(("path", "body"), ROUTES)
def test_mcp_token_is_refused_and_no_token_is_unauthenticated(
    clients: Clients,
    notebook: Path,
    workspace: Workspace,
    config_dir: Path,
    path: str,
    body: dict[str, Any],
) -> None:
    refused = clients.mcp.post(path, json=body)
    assert refused.status_code == 403, refused.text
    assert refused.json()["code"] == "not_permitted"
    assert clients.anon.post(path, json=body).status_code == 401
    # Nothing was written, in the workspace or in the user's config folder.
    assert notebook.read_text(encoding="utf-8") == NOTEBOOK
    assert not workspace.chart_templates.exists()
    assert not config_dir.exists()


@pytest.mark.parametrize("who", ["ui", "cli"])
@pytest.mark.parametrize(("path", "body"), ROUTES)
def test_ui_and_cli_tokens_are_let_in(
    clients: Clients, notebook: Path, who: str, path: str, body: dict[str, Any]
) -> None:
    response = clients.by_name(who).post(path, json=body)
    assert response.status_code == 200, response.text


def test_a_preview_gives_the_spec_and_the_rows_to_draw(clients: Clients, notebook: Path) -> None:
    response = clients.ui.post(f"{BASE}/preview", json={**APPLY, "options": {"grain": "month"}})
    assert response.status_code == 200, response.text
    out = response.json()
    assert out["error"] is None
    assert out["rendered"]["mapping"] == {
        "time": "order_date",
        "value": "revenue",
        "category": "region",
    }
    assert out["rendered"]["options"] == {"grain": "month", "top": 5}
    assert out["sampled_rows"] == out["total_rows"] == 40
    assert {r["category"] for r in out["rows"]} == {"north", "south"}
    assert out["rows"][0]["period"] == "2026-01-01T00:00:00"
    assert out["spec"]["mark"] == {"type": "area"}
    assert notebook.read_text(encoding="utf-8") == NOTEBOOK

    for changes, status, code in [
        ({"template": "nope"}, 404, "chart_template_not_found"),
        ({"template": "candlestick"}, 400, "chart_template_mismatch"),
        ({"options": {"top": 99}}, 400, "chart_template_mismatch"),
        ({"cell": "by_day"}, 400, "invalid_cell"),
        ({"notebook": "nope"}, 404, "notebook_not_found"),
    ]:
        bad = clients.ui.post(f"{BASE}/preview", json={**APPLY, **changes})
        assert (bad.status_code, bad.json()["code"]) == (status, code), bad.text


def test_the_gallery_applies_into_the_open_copy_and_the_cells_run(
    clients: Clients, notebook: Path
) -> None:
    """What the web UI does on Apply: ask for the cells, insert them after the cell, run."""
    rendered = clients.ui.post(f"{BASE}/render", json={**APPLY, "mapping": {"category": "region"}})
    assert rendered.status_code == 200, rendered.text
    cells = rendered.json()["cells"]
    assert [(c["id"], c["language"], c["data"]) for c in cells] == [
        ("stacked_area_data", "sql", None),
        ("stacked_area", "vega-lite", "stacked_area_data"),
    ]
    view = clients.ui.post("/api/actions/data_read_notebook", json={"notebook": "sales"}).json()[
        "output"
    ]
    source = next(c for c in view["cells"] if c["id"] == "sales")
    # Chart first, then the SQL cell before it: both go right after the charted cell.
    ops = [
        {
            "op": "insert",
            "after": source["key"],
            "kind": c["language"],
            "source": c["source"],
            "id": c["id"],
            "data": c["data"],
        }
        for c in reversed(cells)
    ]
    edited = clients.ui.post(
        f"{NOTEBOOKS}/sales/edit", json={"version": view["version"], "ops": ops}
    )
    assert edited.status_code == 200, edited.text
    ids = [c["id"] for c in edited.json()["notebook"]["cells"] if c["id"]]
    assert ids == ["sales", "stacked_area_data", "stacked_area", "by_day"]
    # The file isn't touched until the notebook is saved.
    assert notebook.read_text(encoding="utf-8") == NOTEBOOK

    ran = clients.ui.post(
        "/api/actions/data_run_notebook_cell",
        json={"notebook": "sales", "cell": "stacked_area_data"},
    )
    assert ran.status_code == 200, ran.text
    after = {c["id"]: c for c in ran.json()["output"]["cells"]}
    assert after["stacked_area_data"]["state"] == "fresh"
    assert after["stacked_area_data"]["output"]["row_count"] == 14

    # Asked again, the ids move on so nothing clashes.
    second = clients.ui.post(f"{BASE}/render", json=APPLY).json()
    assert [c["id"] for c in second["cells"]] == ["stacked_area_2_data", "stacked_area_2"]

    assert clients.ui.post(f"{NOTEBOOKS}/sales/save").status_code == 200
    saved = notebook.read_text(encoding="utf-8")
    assert "```sql {#stacked_area_data}" in saved
    assert "```vega-lite {#stacked_area data=stacked_area_data}" in saved


def test_the_approvals_screen_sees_what_a_waiting_apply_would_add(
    clients: Clients, notebook: Path
) -> None:
    waiting = clients.mcp.post("/api/actions/data_apply_chart_template", json=APPLY)
    assert waiting.status_code == 200 and waiting.json()["status"] == "pending", waiting.text
    shown = clients.ui.post(f"{BASE}/apply-diff", json=APPLY)
    assert shown.status_code == 200, shown.text
    out = shown.json()
    assert out["error"] is None and out["path"] == "notebooks/sales.md"
    assert [c["id"] for c in out["cells"]] == ["stacked_area_data", "stacked_area"]
    assert "+```sql {#stacked_area_data}" in out["diff"]
    assert notebook.read_text(encoding="utf-8") == NOTEBOOK

    # A request that can't be carried out says why in place of the cells.
    bad = clients.ui.post(f"{BASE}/apply-diff", json={**APPLY, "template": "candlestick"})
    assert bad.status_code == 200
    assert bad.json()["error"]["code"] == "chart_template_mismatch"
    assert bad.json()["cells"] == []

    approved = clients.ui.post(f"/api/approvals/{waiting.json()['approval_id']}/approve")
    assert approved.status_code == 200, approved.text
    assert "```vega-lite {#stacked_area data=stacked_area_data}" in notebook.read_text(
        encoding="utf-8"
    )


def test_a_save_draft_shows_the_file_and_the_slots(
    clients: Clients, notebook: Path, workspace: Workspace
) -> None:
    draft = clients.ui.post(f"{BASE}/save-draft", json=SAVE)
    assert draft.status_code == 200, draft.text
    out = draft.json()
    assert out["error"] is None and not out["replaces"]
    assert (out["id"], out["path"]) == ("daily_line", "charts/templates/daily_line.yaml")
    assert out["yaml"].startswith("id: daily_line\nname: Daily line\ngroup: general\n")
    assert [(s["column"], s["slot"], s["kind"]) for s in out["slots"]] == [
        ("order_date", "order_date", "temporal"),
        ("revenue", "revenue", "quantitative"),
    ]
    assert [c["name"] for c in out["columns"]] == ["order_date", "revenue"]
    assert not workspace.chart_templates.exists()

    picked = clients.ui.post(
        f"{BASE}/save-draft",
        json={**SAVE, "slots": [{"column": "revenue", "slot": "money", "required": True}]},
    ).json()
    assert [s["slot"] for s in picked["slots"]] == ["money"]
    assert "{{money|field}}" in picked["yaml"] and "field: order_date" in picked["yaml"]

    bad = clients.ui.post(
        f"{BASE}/save-draft", json={**SAVE, "slots": [{"column": "region"}]}
    ).json()
    assert bad["error"]["code"] == "chart_template_mismatch"
    assert "doesn't use region" in bad["error"]["message"]
    assert bad["yaml"] == ""


@pytest.mark.parametrize("who", ["ui", "cli"])
def test_saving_to_the_workspace_or_the_user_folder(
    clients: Clients, notebook: Path, workspace: Workspace, config_dir: Path, who: str
) -> None:
    client = clients.by_name(who)
    in_workspace = client.post(f"{BASE}/save", json={**SAVE, "group": "finance"})
    assert in_workspace.status_code == 200, in_workspace.text
    out = in_workspace.json()
    assert (out["origin"], out["path"]) == ("workspace", "charts/templates/daily_line.yaml")
    assert (workspace.chart_templates / "daily_line.yaml").read_text(encoding="utf-8") == out[
        "yaml"
    ]
    assert not config_dir.exists()

    for_me = client.post(f"{BASE}/save", json={**SAVE, "name": "My line", "scope": "user"})
    assert for_me.status_code == 200, for_me.text
    mine = config_dir / "charts" / "templates" / "my_line.yaml"
    assert for_me.json()["origin"] == "user" and for_me.json()["path"] == str(mine)
    assert mine.is_file()

    again = client.post(f"{BASE}/save", json={**SAVE, "name": "My line", "scope": "user"})
    assert (again.status_code, again.json()["code"]) == (409, "chart_template_exists")
    draft = client.post(f"{BASE}/save-draft", json={**SAVE, "name": "My line", "scope": "user"})
    assert draft.json()["error"]["code"] == "chart_template_exists" and draft.json()["yaml"]
    replaced = client.post(
        f"{BASE}/save", json={**SAVE, "name": "My line", "scope": "user", "replace": True}
    )
    assert replaced.status_code == 200 and replaced.json()["replaced"]
    builtin = client.post(f"{BASE}/save", json={**SAVE, "name": "Waterfall"})
    assert (builtin.status_code, builtin.json()["code"]) == (409, "chart_template_exists")
    bad_scope = client.post(f"{BASE}/save", json={**SAVE, "scope": "everywhere"})
    assert bad_scope.status_code == 422

    # Both show in the listing, each marked with where it lives, for every caller.
    listed = clients.mcp.post("/api/actions/data_list_chart_templates", json={})
    origins = {t["id"]: t["origin"] for t in listed.json()["output"]["templates"]}
    assert origins["daily_line"] == "workspace" and origins["my_line"] == "user"
    assert origins["waterfall"] == "builtin"


def test_an_mcp_save_waits_and_the_approvals_screen_sees_the_file(
    clients: Clients, notebook: Path, workspace: Workspace, config_dir: Path
) -> None:
    waiting = clients.mcp.post(
        "/api/actions/data_save_chart_template", json={**SAVE, "scope": "user"}
    )
    assert waiting.status_code == 200 and waiting.json()["status"] == "pending", waiting.text
    assert not workspace.chart_templates.exists()
    draft = clients.ui.post(f"{BASE}/save-draft", json=SAVE).json()
    assert (
        draft["path"] == "charts/templates/daily_line.yaml" and "{{revenue|field}}" in draft["yaml"]
    )
    approved = clients.ui.post(f"/api/approvals/{waiting.json()['approval_id']}/approve")
    assert approved.status_code == 200, approved.text
    # The scope an MCP client sent was dropped: the file is in the workspace.
    assert (workspace.chart_templates / "daily_line.yaml").is_file()
    assert not config_dir.exists()


def test_saves_are_in_the_audit_log_when_the_workspace_asks(
    clients: Clients, notebook: Path, workspace: Workspace, dispatcher: Dispatcher
) -> None:
    assert clients.ui.post(f"{BASE}/save", json=SAVE).status_code == 200
    assert not workspace.audit_file.exists() or "chart_template_save" not in (
        workspace.audit_file.read_text(encoding="utf-8")
    )
    dispatcher.settings.audit.log_ui_and_cli = True
    saved = clients.cli.post(f"{BASE}/save", json={**SAVE, "name": "Logged", "scope": "user"})
    assert saved.status_code == 200, saved.text
    again = clients.cli.post(f"{BASE}/save", json={**SAVE, "name": "Logged", "scope": "user"})
    assert again.status_code == 409
    lines = workspace.audit_file.read_text(encoding="utf-8").splitlines()
    entries = [e for e in map(json.loads, lines) if e["tool"] == "chart_template_save"]
    assert [(e["actor"], e["action_class"], e["result"]["status"]) for e in entries] == [
        ("cli", "write", "ok"),
        ("cli", "write", "error"),
    ]
    assert entries[0]["args"] == {
        "notebook": "sales",
        "cell": "by_day",
        "name": "Logged",
        "scope": "user",
    }
    assert entries[0]["result"]["template"] == "logged"
    assert list(entries[0]["hashes"]) == [saved.json()["path"]]
    assert entries[1]["result"]["code"] == "chart_template_exists"
