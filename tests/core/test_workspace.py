import tomllib
from pathlib import Path

import pytest

from stelle.core.errors import StelleError
from stelle.core.settings import Settings
from stelle.core.workspace import Workspace


def test_init_then_open(tmp_path: Path) -> None:
    created = Workspace.init(tmp_path / "analysis")
    opened = Workspace.open(tmp_path / "analysis")

    assert opened == created
    for folder in (opened.notebooks, opened.collections, opened.recipes):
        assert folder.is_dir()
    for folder in (opened.state, opened.cache_dir, opened.audit_dir, opened.approvals_dir):
        assert folder.is_dir()
    assert opened.settings_file.is_file()
    assert opened.sources_file.is_file()
    assert opened.audit_file == opened.root / ".stelle" / "audit" / "audit.jsonl"
    assert opened.load_settings() == Settings()


def test_init_writes_gitignore(tmp_path: Path) -> None:
    ws = Workspace.init(tmp_path)
    assert (ws.root / ".gitignore").read_text(encoding="utf-8") == ".stelle/\n"


def test_init_appends_to_existing_gitignore(tmp_path: Path) -> None:
    (tmp_path / ".gitignore").write_text("*.csv", encoding="utf-8")
    Workspace.init(tmp_path)
    assert (tmp_path / ".gitignore").read_text(encoding="utf-8") == "*.csv\n.stelle/\n"


def test_init_keeps_gitignore_that_has_entry(tmp_path: Path) -> None:
    (tmp_path / ".gitignore").write_text(".stelle/\nout/\n", encoding="utf-8")
    Workspace.init(tmp_path)
    assert (tmp_path / ".gitignore").read_text(encoding="utf-8") == ".stelle/\nout/\n"


def test_init_twice_fails(tmp_path: Path) -> None:
    Workspace.init(tmp_path)
    with pytest.raises(StelleError) as err:
        Workspace.init(tmp_path)
    assert err.value.code == "workspace_exists"


def test_open_ordinary_folder_fails(tmp_path: Path) -> None:
    with pytest.raises(StelleError) as err:
        Workspace.open(tmp_path)
    assert err.value.code == "not_a_workspace"
    assert "stelle init" in err.value.message


def test_open_missing_folder_fails(tmp_path: Path) -> None:
    with pytest.raises(StelleError) as err:
        Workspace.open(tmp_path / "nope")
    assert err.value.code == "not_a_workspace"


def test_open_recreates_machine_state(tmp_path: Path) -> None:
    ws = Workspace.init(tmp_path)
    # Like a fresh clone: .stelle/ is gitignored.
    for path in sorted(ws.state.rglob("*"), reverse=True):
        path.rmdir()
    ws.state.rmdir()

    Workspace.open(tmp_path)
    assert ws.approvals_dir.is_dir()
    assert ws.audit_dir.is_dir()


def test_settings_file_is_valid_toml(tmp_path: Path) -> None:
    ws = Workspace.init(tmp_path)
    data = tomllib.loads(ws.settings_file.read_text(encoding="utf-8"))
    assert data["secrets"]["backend"] == "keyring"
    assert data["audit"]["log_ui_and_cli"] is False


def test_derived_paths_follow_settings(tmp_path: Path) -> None:
    ws = Workspace.init(tmp_path)
    settings = Settings()
    assert ws.secrets_file(settings) == ws.state / "secrets.enc"
    assert ws.duckdb_temp_dir(settings) == ws.cache_dir / "duckdb"

    settings.secrets.file = "keys/secrets.enc"
    settings.duckdb.temp_directory = "spill"
    assert ws.secrets_file(settings) == ws.root / "keys" / "secrets.enc"
    assert ws.duckdb_temp_dir(settings) == ws.root / "spill"
