from pathlib import Path

import pytest

from stelle.core.errors import StelleError
from stelle.core.settings import Settings
from stelle.core.workspace import Workspace
from stelle.data.sources import (
    Connection,
    Source,
    SourcesFile,
    check_source_name,
    load_sources,
    name_from,
    resolve_path,
    save_sources,
    stored_path,
)
from tests.links import symlink


def test_round_trip(workspace: Workspace) -> None:
    sources = SourcesFile(
        sources=[
            Source(
                name="sales",
                kind="csv",
                path="data/sales.csv",
                mode="link",
                options={"delimiter": ";"},
            ),
            Source(
                name="crm",
                kind="postgres",
                connection=Connection(
                    host="db", port=5432, database="crm", user="app", password="secret:crm_pw"
                ),
            ),
            Source(name="big", kind="table", sql="SELECT 1"),
        ]
    )
    save_sources(workspace, sources)
    text = workspace.sources_file.read_text(encoding="utf-8")
    assert text.startswith("# Data sources for this workspace.")
    assert "secret:crm_pw" in text
    assert load_sources(workspace) == sources


def test_template_file_loads_empty(workspace: Workspace) -> None:
    assert load_sources(workspace).sources == []


def test_plain_password_refused(workspace: Workspace) -> None:
    workspace.sources_file.write_text(
        "sources:\n- name: crm\n  kind: postgres\n  connection:\n    database: crm\n"
        "    password: hunter2\n",
        encoding="utf-8",
    )
    with pytest.raises(StelleError) as err:
        load_sources(workspace)
    assert err.value.code == "invalid_sources_file"
    assert "hunter2" not in err.value.message


@pytest.mark.parametrize(
    "body",
    [
        "sources: [",
        "sources:\n- name: x\n  kind: csv\n",
        "sources:\n- name: 1bad\n  kind: table\n  sql: select 1\n",
        "sources:\n- name: a\n  kind: table\n  sql: s\n- name: A\n  kind: table\n  sql: t\n",
        "sources:\n- name: a\n  kind: nope\n",
        "sources:\n- name: a\n  kind: table\n  sql: s\n  extra: 1\n",
    ],
)
def test_invalid_files(workspace: Workspace, body: str) -> None:
    workspace.sources_file.write_text(body, encoding="utf-8")
    with pytest.raises(StelleError) as err:
        load_sources(workspace)
    assert err.value.code == "invalid_sources_file"


@pytest.mark.parametrize("name", ["", "1abc", "a-b", "a b", "x" * 64])
def test_bad_names(name: str) -> None:
    with pytest.raises(StelleError) as err:
        check_source_name(name)
    assert err.value.code == "invalid_source_name"


@pytest.mark.parametrize(
    ("text", "name"),
    [("Sales 2026", "sales_2026"), ("2026 data", "_2026_data"), ("!!!", "source"), ("Café", "caf")],
)
def test_name_from(text: str, name: str) -> None:
    assert name_from(text) == name


def test_paths_inside_workspace(workspace: Workspace) -> None:
    settings = Settings()
    path = resolve_path(workspace, settings, "data/x.csv")
    assert path == workspace.root / "data" / "x.csv"
    assert stored_path(workspace, path) == "data/x.csv"


@pytest.mark.parametrize("value", ["../x.csv", "/etc/passwd", "data/../../x.csv"])
def test_paths_outside_refused(workspace: Workspace, value: str) -> None:
    with pytest.raises(StelleError) as err:
        resolve_path(workspace, Settings(), value)
    assert err.value.code == "path_not_allowed"


def test_state_folder_refused(workspace: Workspace) -> None:
    with pytest.raises(StelleError) as err:
        resolve_path(workspace, Settings(), ".stelle/audit/audit.jsonl")
    assert err.value.code == "path_not_allowed"


def test_symlink_out_of_workspace_refused(workspace: Workspace, tmp_path: Path) -> None:
    outside = tmp_path / "secret.csv"
    outside.write_text("a\n1\n", encoding="utf-8")
    link = workspace.root / "link.csv"
    symlink(link, outside)
    with pytest.raises(StelleError) as err:
        resolve_path(workspace, Settings(), "link.csv")
    assert err.value.code == "path_not_allowed"


def test_allowed_folder(workspace: Workspace, tmp_path: Path) -> None:
    shared = tmp_path / "shared"
    shared.mkdir()
    settings = Settings.model_validate({"data": {"allowed_folders": [str(shared)]}})
    path = resolve_path(workspace, settings, str(shared / "x.csv"))
    assert path == shared / "x.csv"
    assert stored_path(workspace, path) == str(shared / "x.csv")
