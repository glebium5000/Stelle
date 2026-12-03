import os
import socket
import stat
import subprocess
import sys
import time
from datetime import UTC, datetime

import pytest

from stelle.core.errors import StelleError
from stelle.core.workspace import Workspace
from stelle.server.runtime import (
    CliInfo,
    ServerInfo,
    bind,
    pid_alive,
    running_cli,
    running_server,
    serve,
    write_private,
)


def _info(pid: int, port: int = 7240) -> ServerInfo:
    return ServerInfo(port=port, pid=pid, mcp_token="t", started_at=datetime.now(UTC))


def test_pid_alive() -> None:
    assert pid_alive(os.getpid())
    assert not pid_alive(0)
    assert not pid_alive(-1)
    assert not pid_alive(2**22 + 12345)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX zombies")
def test_an_exited_child_nobody_waited_for_is_not_alive() -> None:
    # The MCP bridge starts the server as its child and never waits for it.
    child = subprocess.Popen([sys.executable, "-c", "pass"])
    deadline = time.monotonic() + 10
    while pid_alive(child.pid) and time.monotonic() < deadline:
        time.sleep(0.05)
    try:
        assert not pid_alive(child.pid)
    finally:
        child.wait()


def test_bind_takes_the_next_free_port() -> None:
    first = bind(None)
    try:
        port = first.getsockname()[1]
        assert first.getsockname()[0] == "127.0.0.1"
        second = bind(port)
        try:
            assert second.getsockname()[1] > port
        finally:
            second.close()
    finally:
        first.close()


def test_bind_gives_up(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("stelle.server.runtime.PORT_TRIES", 1)
    taken = socket.socket()
    taken.bind(("127.0.0.1", 0))
    taken.listen()
    try:
        with pytest.raises(StelleError) as err:
            bind(taken.getsockname()[1])
        assert err.value.code == "no_free_port"
    finally:
        taken.close()


@pytest.mark.skipif(os.name != "posix", reason="POSIX permissions")
def test_files_are_private(workspace: Workspace) -> None:
    write_private(workspace.server_file, _info(os.getpid()))
    assert stat.S_IMODE(workspace.server_file.stat().st_mode) == 0o600
    # Replacing keeps it private.
    write_private(workspace.server_file, _info(os.getpid(), 7241))
    assert stat.S_IMODE(workspace.server_file.stat().st_mode) == 0o600


def test_stale_file_is_ignored(workspace: Workspace) -> None:
    assert running_server(workspace) is None
    write_private(workspace.server_file, _info(2**22 + 12345))
    assert running_server(workspace) is None
    write_private(workspace.server_file, _info(os.getpid()))
    info = running_server(workspace)
    assert info is not None
    assert info.url == "http://127.0.0.1:7240"
    workspace.server_file.write_text("not json", encoding="utf-8")
    assert running_server(workspace) is None


def test_cli_file(workspace: Workspace) -> None:
    write_private(workspace.cli_file, CliInfo(port=7240, pid=2**22 + 12345, cli_token="t"))
    assert running_cli(workspace) is None
    write_private(workspace.cli_file, CliInfo(port=7240, pid=os.getpid(), cli_token="t"))
    assert running_cli(workspace) is not None


def test_refuses_to_start_twice(workspace: Workspace) -> None:
    # The parent process stands in for another server that's running.
    write_private(workspace.server_file, _info(os.getppid()))
    with pytest.raises(StelleError) as err:
        serve(workspace, port=None)
    assert err.value.code == "server_already_running"
