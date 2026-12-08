import json
import os
from pathlib import Path

import pytest
from typer.testing import CliRunner

from stelle.cli import app
from stelle.core.dispatcher import Dispatcher, Pending
from stelle.core.workspace import Workspace
from tests.core.helpers import SECRET_VALUE


def test_init(runner: CliRunner, tmp_path: Path) -> None:
    target = tmp_path / "demo"
    result = runner.invoke(app, ["init", str(target)])
    assert result.exit_code == 0
    assert "Created a Stelle workspace" in result.output
    assert Workspace.open(target).settings_file.exists()

    again = runner.invoke(app, ["init", str(target)])
    assert again.exit_code == 1
    assert "already a Stelle workspace" in again.output


def test_not_a_workspace(runner: CliRunner, tmp_path: Path) -> None:
    result = runner.invoke(app, ["approvals", "list", "--workspace", str(tmp_path)])
    assert result.exit_code == 1
    assert "isn't a Stelle workspace" in result.output
    assert "Traceback" not in result.output


def test_workspace_from_environment(
    runner: CliRunner, workspace: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("STELLE_WORKSPACE", str(workspace.root))
    result = runner.invoke(app, ["audit", "verify"])
    assert result.exit_code == 0
    assert "intact: 0 entries" in result.output


def test_audit_show_and_verify(
    runner: CliRunner, workspace: Workspace, dispatcher: Dispatcher
) -> None:
    ws = ["--workspace", str(workspace.root)]
    dispatcher.call("stelle_ping", {}, "mcp:claude")
    pending = dispatcher.call("stelle_note", {"text": "x"}, "mcp:claude")
    assert isinstance(pending, Pending)
    dispatcher.reject(pending.approval_id, "cli")

    shown = runner.invoke(app, ["audit", "show", *ws])
    assert shown.exit_code == 0
    lines = shown.output.strip().splitlines()
    assert len(lines) == 3
    assert "mcp:claude" in lines[0]
    assert "stelle_ping" in lines[0]
    assert f"approval: pending {pending.approval_id}" in lines[1]
    assert f"approval: rejected {pending.approval_id}" in lines[2]

    entries = json.loads(runner.invoke(app, ["audit", "show", "--json", *ws]).output)
    assert [e["tool"] for e in entries] == ["stelle_ping", "stelle_note", "stelle_note"]
    by_tool = json.loads(
        runner.invoke(app, ["audit", "show", "--tool", "stelle_ping", "--json", *ws]).output
    )
    assert len(by_tool) == 1
    by_actor = json.loads(
        runner.invoke(app, ["audit", "show", "--actor", "cli", "--json", *ws]).output
    )
    assert len(by_actor) == 1
    last = json.loads(runner.invoke(app, ["audit", "show", "--limit", "1", "--json", *ws]).output)
    assert last[0]["actor"] == "cli"
    future = runner.invoke(app, ["audit", "show", "--since", "2999-01-01", *ws])
    assert "No audit entries match." in future.output

    verified = runner.invoke(app, ["audit", "verify", *ws])
    assert verified.exit_code == 0
    assert "The audit log is intact: 3 entries." in verified.output
    assert json.loads(runner.invoke(app, ["audit", "verify", "--json", *ws]).output)["ok"]

    lines = workspace.audit_file.read_text(encoding="utf-8").splitlines()
    lines[1] = lines[1].replace("mcp:claude", "mcp:other")
    workspace.audit_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
    broken = runner.invoke(app, ["audit", "verify", *ws])
    assert broken.exit_code == 1
    assert "broken at line 2" in broken.output


@pytest.fixture
def file_secrets(workspace: Workspace, monkeypatch: pytest.MonkeyPatch) -> Workspace:
    settings = workspace.load_settings()
    settings.secrets.backend = "file"
    settings.save(workspace.settings_file)
    monkeypatch.setenv("STELLE_SECRETS_PASSPHRASE", "a long test passphrase")
    return workspace


def test_secrets_round_trip(runner: CliRunner, file_secrets: Workspace) -> None:
    ws = ["--workspace", str(file_secrets.root)]
    empty = runner.invoke(app, ["secrets", "list", *ws])
    assert "No secrets yet" in empty.output

    saved = runner.invoke(app, ["secrets", "set", "db_pass", *ws], input=SECRET_VALUE + "\n")
    assert saved.exit_code == 0, saved.output
    assert "Saved db_pass. Refer to it as secret:db_pass." in saved.output
    runner.invoke(app, ["secrets", "set", "api", *ws], input="key-123456")

    listed = runner.invoke(app, ["secrets", "list", *ws])
    assert listed.output.split() == ["api", "db_pass"]
    as_json = json.loads(runner.invoke(app, ["secrets", "list", "--json", *ws]).output)
    assert as_json == {"names": ["api", "db_pass"]}

    from stelle.core.secrets import FileStore

    store = FileStore(
        file_secrets.secrets_file(file_secrets.load_settings()), "a long test passphrase"
    )
    assert store.get("db_pass") == SECRET_VALUE
    assert store.get("api") == "key-123456"

    deleted = runner.invoke(app, ["secrets", "delete", "api", *ws])
    assert deleted.exit_code == 0
    assert runner.invoke(app, ["secrets", "list", *ws]).output.split() == ["db_pass"]
    missing = runner.invoke(app, ["secrets", "delete", "api", *ws])
    assert missing.exit_code == 1
    assert "There's no secret called 'api'" in missing.output


def test_secret_value_is_never_an_argument(runner: CliRunner, file_secrets: Workspace) -> None:
    ws = ["--workspace", str(file_secrets.root)]
    result = runner.invoke(app, ["secrets", "set", "db_pass", SECRET_VALUE, *ws])
    # A usage error: there's no argument for the value. Nothing is saved.
    assert result.exit_code == 2
    assert not file_secrets.secrets_file(file_secrets.load_settings()).exists()


def test_secret_value_empty(runner: CliRunner, file_secrets: Workspace) -> None:
    result = runner.invoke(
        app, ["secrets", "set", "db_pass", "--workspace", str(file_secrets.root)], input=""
    )
    assert result.exit_code == 1
    assert "The value is empty" in result.output


def test_passphrase_needed_without_terminal(
    runner: CliRunner, file_secrets: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("STELLE_SECRETS_PASSPHRASE")
    result = runner.invoke(app, ["secrets", "list", "--workspace", str(file_secrets.root)])
    assert result.exit_code == 1
    assert "STELLE_SECRETS_PASSPHRASE" in result.output


def test_wrong_passphrase(
    runner: CliRunner, file_secrets: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = ["--workspace", str(file_secrets.root)]
    runner.invoke(app, ["secrets", "set", "a", *ws], input="value")
    monkeypatch.setenv("STELLE_SECRETS_PASSPHRASE", "wrong")
    result = runner.invoke(app, ["secrets", "list", *ws])
    assert result.exit_code == 1
    assert "passphrase doesn't unlock" in result.output


def test_env_backend_is_read_only(
    runner: CliRunner, workspace: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = workspace.load_settings()
    settings.secrets.backend = "env"
    settings.save(workspace.settings_file)
    monkeypatch.setenv("STELLE_SECRET_TOKEN", "x")
    ws = ["--workspace", str(workspace.root)]
    assert runner.invoke(app, ["secrets", "list", *ws]).output.split() == ["token"]
    result = runner.invoke(app, ["secrets", "set", "token", *ws], input="y")
    assert result.exit_code == 1
    assert "read-only" in result.output
    assert os.environ["STELLE_SECRET_TOKEN"] == "x"


def test_secret_changes_are_audited_when_asked(runner: CliRunner, file_secrets: Workspace) -> None:
    ws = ["--workspace", str(file_secrets.root)]
    runner.invoke(app, ["secrets", "set", "quiet", *ws], input="value-not-logged-1")
    assert not file_secrets.audit_file.exists()

    settings = file_secrets.load_settings()
    settings.audit.log_ui_and_cli = True
    settings.save(file_secrets.settings_file)
    runner.invoke(app, ["secrets", "set", "db_pass", *ws], input=SECRET_VALUE)
    runner.invoke(app, ["secrets", "delete", "db_pass", *ws])
    runner.invoke(app, ["secrets", "delete", "nope", *ws])

    text = file_secrets.audit_file.read_text(encoding="utf-8")
    assert SECRET_VALUE not in text
    entries = [json.loads(line) for line in text.splitlines()]
    assert [(e["actor"], e["tool"], e["args"], e["result"]["status"]) for e in entries] == [
        ("cli", "secret_set", {"name": "db_pass"}, "ok"),
        ("cli", "secret_delete", {"name": "db_pass"}, "ok"),
        ("cli", "secret_delete", {"name": "nope"}, "error"),
    ]
    assert entries[0]["action_class"] == "write"
    assert entries[1]["action_class"] == "destructive"
    assert entries[2]["result"]["code"] == "secret_not_found"
    assert runner.invoke(app, ["audit", "verify", *ws]).exit_code == 0
