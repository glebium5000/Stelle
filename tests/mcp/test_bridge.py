"""The MCP bridge end to end: the SDK's own client over stdio, a real `stelle serve`
started in the background by the bridge, and `stelle approvals approve` against it."""

import json
import os
import signal
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import anyio
import pytest
from mcp import Client, StdioServerParameters
from typer.testing import CliRunner

from stelle.cli import app
from stelle.cli import approvals as approvals_cli
from stelle.core.workspace import Workspace
from stelle.mcp.bridge import client_name
from stelle.server.runtime import pid_alive, running_cli, running_server


@pytest.fixture
def workspace(tmp_path: Path) -> Iterator[Workspace]:
    ws = Workspace.init(tmp_path / "bridge-ws")
    settings = ws.load_settings()
    settings.secrets.backend = "env"  # CI has no keychain
    settings.save(ws.settings_file)
    yield ws
    info = running_server(ws)
    if info is not None:
        _stop(info.pid)


def _stop(pid: int) -> None:
    os.kill(pid, signal.SIGTERM if os.name == "posix" else signal.SIGINT)
    deadline = time.monotonic() + 10
    while pid_alive(pid) and time.monotonic() < deadline:
        time.sleep(0.05)


def _client_job_may_stop_server() -> bool:
    """Whether the MCP SDK's client may end the bridge's server with itself (Windows)."""
    return os.name == "nt"


def _bridge(ws: Workspace) -> Client:
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "stelle", "mcp", "--workspace", str(ws.root)],
        cwd=str(ws.root),
    )
    return Client(params, read_timeout_seconds=60)


def _text(result: Any) -> str:
    text: str = result.content[0].text
    return text


def _body(result: Any) -> dict[str, Any]:
    assert not result.is_error, result.content
    body: dict[str, Any] = json.loads(_text(result))
    assert result.structured_content == body
    return body


def test_bridge_end_to_end(workspace: Workspace, monkeypatch: pytest.MonkeyPatch) -> None:
    async def first_session() -> str:
        async with _bridge(workspace) as client:
            tools = {t.name: t for t in (await client.list_tools()).tools}
            assert {"stelle_ping", "approval_status", "stelle_note"} <= set(tools)
            note = tools["stelle_note"]
            assert note.annotations is not None
            assert note.annotations.read_only_hint is False
            assert "approval_status" in (note.description or "")
            assert note.input_schema["required"] == ["text"]
            ping_tool = tools["stelle_ping"]
            assert ping_tool.annotations is not None
            assert ping_tool.annotations.read_only_hint is True

            ping = _body(await client.call_tool("stelle_ping", {}))
            assert ping["output"]["workspace"] == "bridge-ws"

            pending = _body(await client.call_tool("stelle_note", {"text": "from claude"}))
            assert pending["status"] == "pending"

            bad = await client.call_tool("stelle_note", {"text": ""})
            assert bad.is_error
            assert "invalid_arguments" in _text(bad)
            return pending["approval_id"]

    approval_id = anyio.run(first_session)
    assert not workspace.notes_file.exists()

    # The bridge started the server in the background, and it outlives the bridge.
    # On Windows the MCP SDK's client runs the bridge in a job that ends every process
    # in it when the client closes, and doesn't let the server leave. Claude Code
    # doesn't, so there the server survives. Approvals are files, so the rest of the
    # flow works either way: the CLI decides without a server, and the next bridge
    # starts a new one.
    server = running_server(workspace)
    if not _client_job_may_stop_server():
        assert server is not None
    if server is not None:
        assert running_cli(workspace) is not None

    # Piped stdin is refused; at a terminal it goes through the running server.
    runner = CliRunner()
    args = ["approvals", "approve", approval_id, "--workspace", str(workspace.root)]
    refused = runner.invoke(app, args, input="y\n")
    assert refused.exit_code == 1
    monkeypatch.setattr(approvals_cli, "stdin_is_tty", lambda: True)
    approved = runner.invoke(app, args, input="y\n")
    assert approved.exit_code == 0, approved.output
    assert workspace.notes_file.read_text(encoding="utf-8") == "from claude\n"

    async def second_session() -> None:
        async with _bridge(workspace) as client:
            status = _body(await client.call_tool("approval_status", {"approval_id": approval_id}))
            output = status["output"]
            assert output["status"] == "approved"
            assert output["decided_by"] == "cli"
            assert output["result"] == {"file": ".stelle/notes.txt", "lines": 1}

    anyio.run(second_session)
    again = running_server(workspace)
    if server is not None:
        # The second bridge reused the same server.
        assert again is not None
        assert again.pid == server.pid

    audit = [json.loads(line) for line in workspace.audit_file.read_text("utf-8").splitlines()]
    assert {e["actor"] for e in audit} >= {"cli"}
    assert any(e["actor"].startswith("mcp:") and e["actor"] != "mcp:unknown" for e in audit)

    if again is None:
        return
    _stop(again.pid)
    assert not pid_alive(again.pid)
    if os.name == "posix":
        # A clean shutdown removes both files.
        assert not workspace.server_file.exists()
        assert not workspace.cli_file.exists()


class _Params:
    def __init__(self, name: str) -> None:
        self.client_info = type("Info", (), {"name": name})()


class _Session:
    def __init__(self, name: str | None) -> None:
        self.client_params = None if name is None else _Params(name)


class _Ctx:
    def __init__(self, name: str | None) -> None:
        self.session = _Session(name)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("claude-code", "claude-code"),
        ("Claude Code", "Claude-Code"),
        ("a/b:c", "a-b-c"),
        ("", "unknown"),
        (None, "unknown"),
        ("x" * 100, "x" * 64),
    ],
)
def test_client_name(raw: str | None, expected: str) -> None:
    assert client_name(_Ctx(raw)) == expected  # pyright: ignore[reportArgumentType]
