import json
from typing import Any

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from stelle.cli import app
from stelle.cli import approvals as approvals_cli
from stelle.cli.common import ServerClient
from stelle.core.dispatcher import Dispatcher, Pending
from stelle.core.workspace import Workspace
from stelle.server.app import create_app
from stelle.server.auth import Credentials
from stelle.server.runtime import CliInfo
from tests.cli.conftest import plain


def _pending(d: Dispatcher, text: str = "hello") -> str:
    result = d.call("stelle_note", {"text": text}, "mcp:claude")
    assert isinstance(result, Pending)
    return result.approval_id


def _run(runner: CliRunner, ws: Workspace, *args: str, input: str | None = None) -> Any:
    return runner.invoke(app, [*args, "--workspace", str(ws.root)], input=input)


def test_list_and_show(runner: CliRunner, workspace: Workspace, dispatcher: Dispatcher) -> None:
    result = _run(runner, workspace, "approvals", "list")
    assert result.exit_code == 0
    assert "No pending approvals." in result.output

    first = _pending(dispatcher, "one")
    second = _pending(dispatcher, "two")
    dispatcher.reject(second, "ui")

    result = _run(runner, workspace, "approvals", "list")
    assert first in result.output
    assert second not in result.output
    assert "mcp:claude" in result.output

    every = json.loads(
        _run(runner, workspace, "approvals", "list", "--status", "all", "--json").output
    )
    assert [a["id"] for a in every] == [first, second]

    shown = _run(runner, workspace, "approvals", "show", first)
    assert shown.exit_code == 0
    assert '"text": "one"' in shown.output
    assert "stelle_note (write)" in shown.output
    as_json = json.loads(_run(runner, workspace, "approvals", "show", first, "--json").output)
    assert as_json["status"] == "pending"


def test_show_unknown(runner: CliRunner, workspace: Workspace) -> None:
    result = _run(runner, workspace, "approvals", "show", "ap_000000000000")
    assert result.exit_code == 1
    assert "There's no approval with id 'ap_000000000000'" in result.output


def test_approve_refused_without_terminal(
    runner: CliRunner, workspace: Workspace, dispatcher: Dispatcher
) -> None:
    approval_id = _pending(dispatcher)
    # CliRunner's stdin is a pipe, as when an agent or script runs the command.
    result = _run(runner, workspace, "approvals", "approve", approval_id, input="y\n")
    assert result.exit_code == 1
    assert "needs you at a terminal" in result.output
    assert dispatcher.approval_status(approval_id).status == "pending"
    assert not workspace.notes_file.exists()


def test_approve_has_no_yes_flag(runner: CliRunner, workspace: Workspace) -> None:
    result = _run(runner, workspace, "approvals", "approve", "ap_000000000000", "--yes")
    assert result.exit_code == 2


@pytest.mark.usefixtures("at_terminal")
def test_approve_after_confirming(
    runner: CliRunner, workspace: Workspace, dispatcher: Dispatcher
) -> None:
    approval_id = _pending(dispatcher)
    result = _run(runner, workspace, "approvals", "approve", approval_id, input="y\n")
    assert result.exit_code == 0, result.output
    output = plain(result.output)
    assert "Add a line to .stelle/notes.txt: hello" in output
    assert '"text": "hello"' in output
    assert "Approve and run it? [y/N]" in output
    assert f"Approved {approval_id}. It ran." in output
    assert workspace.notes_file.read_text(encoding="utf-8") == "hello\n"
    approval = dispatcher.approval_status(approval_id)
    assert approval.decided_by == "cli"

    again = _run(runner, workspace, "approvals", "approve", approval_id, input="y\n")
    assert again.exit_code == 1
    assert "already approved" in again.output


@pytest.mark.usefixtures("at_terminal")
def test_approve_declined(runner: CliRunner, workspace: Workspace, dispatcher: Dispatcher) -> None:
    approval_id = _pending(dispatcher)
    result = _run(runner, workspace, "approvals", "approve", approval_id, input="n\n")
    assert result.exit_code == 1
    assert "Nothing was changed." in result.output
    assert dispatcher.approval_status(approval_id).status == "pending"


@pytest.mark.usefixtures("at_terminal")
def test_approve_json_keeps_stdout_for_the_result(
    workspace: Workspace, dispatcher: Dispatcher
) -> None:
    approval_id = _pending(dispatcher)
    result = CliRunner().invoke(
        app,
        ["approvals", "approve", approval_id, "--json", "--workspace", str(workspace.root)],
        input="y\n",
    )
    assert result.exit_code == 0
    # CliRunner echoes the typed "y" to stdout, as a terminal would show it.
    stdout = result.stdout.removeprefix(" y\n")
    assert json.loads(stdout)["result"] == {"file": ".stelle/notes.txt", "lines": 1}
    assert "Approve and run it?" in result.stderr


def test_reject(runner: CliRunner, workspace: Workspace, dispatcher: Dispatcher) -> None:
    approval_id = _pending(dispatcher)
    result = _run(runner, workspace, "approvals", "reject", approval_id)
    assert result.exit_code == 0
    assert f"Rejected {approval_id}" in result.output
    as_json = json.loads(_run(runner, workspace, "approvals", "show", approval_id, "--json").output)
    assert as_json["status"] == "rejected"
    assert as_json["decided_by"] == "cli"
    assert not workspace.notes_file.exists()


@pytest.mark.usefixtures("at_terminal")
def test_uses_the_running_server(
    runner: CliRunner,
    workspace: Workspace,
    dispatcher: Dispatcher,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With a server running, approving goes through it, so its held arguments apply."""
    credentials = Credentials()
    server_app = create_app(
        workspace, dispatcher.settings, dispatcher, credentials=credentials, port=7240
    )
    http = TestClient(
        server_app,
        base_url="http://127.0.0.1:7240",
        headers={"Authorization": f"Bearer {credentials.cli_token}"},
    )
    info = CliInfo(port=7240, pid=1, cli_token=credentials.cli_token)

    def remote(ws: Workspace) -> approvals_cli.Approvals:
        client = ServerClient(info)
        client._http = http  # pyright: ignore[reportAttributeAccessIssue, reportPrivateUsage]
        return approvals_cli.RemoteApprovals(client)

    monkeypatch.setattr(approvals_cli, "approvals_for", remote)
    # A password in plain text is only in this dispatcher's memory.
    result = dispatcher.call("db_write", {"host": "h", "password": "pw-in-memory"}, "mcp:claude")
    assert isinstance(result, Pending)
    approved = _run(runner, workspace, "approvals", "approve", result.approval_id, input="y\n")
    assert approved.exit_code == 0, approved.output
    assert "[redacted]" in approved.output
    assert "pw-in-memory" not in approved.output
    assert dispatcher.approval_status(result.approval_id).status == "approved"
    assert dispatcher.approval_status(result.approval_id).error is None
