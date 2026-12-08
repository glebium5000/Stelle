"""`stelle stop`, `stelle open` and `stelle status`: reach the server already running for a
workspace."""

import contextlib
import os
import signal
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel

from stelle.cli.common import ClientError, ServerClient
from stelle.core.workspace import Workspace
from stelle.server.runtime import CliInfo, ServerInfo, pid_alive, running_cli, running_server

STOP_TIMEOUT = 15.0


class NotRunningError(Exception):
    def __init__(self, workspace: Workspace, hint: str) -> None:
        message = f"No Stelle server is running for {workspace.root}. {hint}"
        super().__init__(message)
        self.message = message


def stop_server(
    workspace: Workspace, timeout: float = STOP_TIMEOUT, client: ServerClient | None = None
) -> int:
    """Stop the workspace's server and wait for it to exit. Returns its PID.

    Asks the server to shut down through its API, the same graceful path as Ctrl+C.
    Falls back to SIGTERM when only `server.json` is left, or the API doesn't answer.
    """
    cli = running_cli(workspace)
    server = running_server(workspace)
    found = cli or server
    if found is None:
        raise NotRunningError(workspace, "There's nothing to stop.")
    pid = found.pid
    asked = False
    if cli is not None:
        http = client or ServerClient(cli)
        try:
            http.request("POST", "/api/server/stop")
            asked = True
        except ClientError:
            asked = False
        finally:
            http.close()
    if not asked:
        _terminate(pid)
    if not _wait_for_exit(pid, timeout):
        raise ClientError(
            "server_still_running",
            f"Stelle's server (process {pid}) didn't stop within {timeout:.0f} seconds. "
            "Try again, or end the process yourself.",
        )
    # A clean shutdown removes these. A server that was killed leaves them behind.
    _remove_if_pid(workspace.server_file, ServerInfo, pid)
    _remove_if_pid(workspace.cli_file, CliInfo, pid)
    return pid


class ServerStatus(BaseModel):
    """Whether a server is running for a workspace, for `stelle status`."""

    workspace: str
    running: bool
    answering: bool = False
    url: str | None = None
    pid: int | None = None
    started_at: datetime | None = None


def server_status(workspace: Workspace, client: ServerClient | None = None) -> ServerStatus:
    """What `.stelle/server.json` and `.stelle/cli.json` say, and whether the server answers."""
    server = running_server(workspace)
    cli = running_cli(workspace)
    found = cli or server
    status = ServerStatus(workspace=str(workspace.root), running=found is not None)
    if found is None:
        return status
    status.url = found.url
    status.pid = found.pid
    status.started_at = server.started_at if server is not None else None
    if cli is not None:
        http = client or ServerClient(cli)
        try:
            http.request("GET", "/api/health")
            status.answering = True
        except ClientError:
            status.answering = False
        finally:
            http.close()
    return status


def ui_link(workspace: Workspace, client: ServerClient | None = None) -> str:
    """A fresh one-time link that signs the browser in to the running server."""
    cli = running_cli(workspace)
    if cli is None:
        raise NotRunningError(workspace, "Start one with `stelle serve`.")
    http = client or ServerClient(cli)
    try:
        body = http.request("POST", "/api/session/ui-link")
    finally:
        http.close()
    return str(body["url"])


def _terminate(pid: int) -> None:
    if sys.platform == "win32":
        raise ClientError(
            "server_unreachable",
            f"Couldn't ask Stelle's server (process {pid}) to stop. End the process yourself.",
        )
    if not _looks_like_stelle(pid):
        # server.json outlived its server and the process id went to something else.
        raise ClientError(
            "server_unreachable",
            f"Stelle's server didn't answer, and process {pid} isn't Stelle, so it was left "
            "alone. If no server is running, delete .stelle/server.json and .stelle/cli.json.",
        )
    with contextlib.suppress(ProcessLookupError):
        os.kill(pid, signal.SIGTERM)


def _looks_like_stelle(pid: int) -> bool:
    """Whether the process is `stelle serve`: its arguments hold `serve` and mention stelle.

    True when they can't be read, as for a process that has already exited.
    """
    try:
        raw = Path(f"/proc/{pid}/cmdline").read_bytes()
        args = [a.decode("utf-8", "replace") for a in raw.split(b"\0") if a]
    except OSError:
        try:
            out = subprocess.run(
                ["ps", "-o", "command=", "-p", str(pid)],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            ).stdout
        except (OSError, subprocess.SubprocessError):
            return True
        args = out.split()
    if not args:
        return True
    return "serve" in args and any("stelle" in a.lower() for a in args)


def _wait_for_exit(pid: int, timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not pid_alive(pid):
            return True
        _reap(pid)
        time.sleep(0.05)
    return not pid_alive(pid)


def _reap(pid: int) -> None:
    """Collect the exit status if the server is our own child, so it doesn't linger."""
    if sys.platform == "win32":
        return
    with contextlib.suppress(ChildProcessError, OSError):
        os.waitpid(pid, os.WNOHANG)


def _remove_if_pid(path: Path, model: type[ServerInfo] | type[CliInfo], pid: int) -> None:
    try:
        info = model.model_validate_json(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if info.pid == pid:
        with contextlib.suppress(FileNotFoundError):
            path.unlink()
