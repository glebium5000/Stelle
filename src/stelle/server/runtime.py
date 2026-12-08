"""Running the server: the port, `.stelle/server.json` and `.stelle/cli.json`, and uvicorn.

`server.json` holds the port, PID and MCP token, for the MCP bridge. `cli.json`
holds the port, PID and CLI token, for `stelle approvals`. Both are written with
mode 0600 and removed on a clean shutdown. A file whose PID isn't running is
stale and gets replaced.
"""

import contextlib
import errno
import os
import signal
import socket
import subprocess
import sys
import threading
import webbrowser
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from types import FrameType

import uvicorn
from pydantic import BaseModel, ValidationError

from stelle.core import private_files
from stelle.core.dispatcher import Dispatcher
from stelle.core.errors import StelleError
from stelle.core.secrets import Secrets, open_store
from stelle.core.workspace import Workspace
from stelle.server.app import create_app
from stelle.server.auth import Credentials

HOST = "127.0.0.1"
DEFAULT_PORT = 7240
PORT_TRIES = 50


class ServerInfo(BaseModel):
    """`.stelle/server.json`. Only the MCP bridge reads it."""

    port: int
    pid: int
    mcp_token: str
    started_at: datetime

    @property
    def url(self) -> str:
        return f"http://{HOST}:{self.port}"


class CliInfo(BaseModel):
    """`.stelle/cli.json`. Only the `stelle` command reads it."""

    port: int
    pid: int
    cli_token: str

    @property
    def url(self) -> str:
        return f"http://{HOST}:{self.port}"


def pid_alive(pid: int) -> bool:
    """Whether a process with this PID is running. Never signals it."""
    if pid <= 0:
        return False
    if sys.platform == "win32":
        return _windows_pid_alive(pid)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True  # it exists, owned by someone else
    except OSError as exc:
        return exc.errno == errno.EPERM
    return not _zombie(pid)


def _zombie(pid: int) -> bool:
    """A process that has exited but whose parent hasn't collected it yet.

    The MCP bridge starts the server as its child and never waits for it, so a
    server stopped from another terminal stays a zombie while the bridge runs.
    """
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="ascii", errors="replace")
    except OSError:
        stat = None
    if stat is not None:
        # pid (comm) state ...: comm can hold spaces and brackets, so split after the last ")".
        return stat.rpartition(")")[2].split()[:1] == ["Z"]
    if sys.platform == "darwin":
        try:
            out = subprocess.run(
                ["ps", "-o", "stat=", "-p", str(pid)],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            ).stdout
        except (OSError, subprocess.SubprocessError):
            return False
        return out.strip().startswith("Z")
    return False


if sys.platform == "win32":

    def _windows_pid_alive(pid: int) -> bool:
        # os.kill on Windows terminates the process, so ask the kernel instead.
        import ctypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        query_limited_information = 0x1000
        still_active = 259
        handle = kernel32.OpenProcess(query_limited_information, False, pid)
        if not handle:
            return False
        try:
            code = ctypes.c_ulong()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return False
            return code.value == still_active
        finally:
            kernel32.CloseHandle(handle)


def write_private(path: Path, model: BaseModel) -> None:
    """Write JSON only the current user can read, replacing the file in one step."""
    private_files.write_private(path, model.model_dump_json(indent=2).encode("utf-8"))


def _read[M: BaseModel](path: Path, model: type[M]) -> M | None:
    try:
        return model.model_validate_json(path.read_text(encoding="utf-8"))
    except (OSError, ValidationError):
        return None


def running_server(workspace: Workspace) -> ServerInfo | None:
    """The server running for this workspace, from `server.json`. None if there's none
    or the file is stale."""
    info = _read(workspace.server_file, ServerInfo)
    if info is None or not pid_alive(info.pid):
        return None
    return info


def running_cli(workspace: Workspace) -> CliInfo | None:
    """How the `stelle` command reaches the running server, from `cli.json`."""
    info = _read(workspace.cli_file, CliInfo)
    if info is None or not pid_alive(info.pid):
        return None
    return info


def bind(port: int | None, *, exact: bool = False) -> socket.socket:
    """A listening socket on 127.0.0.1: `port` (7240 by default) or the next free one.
    With `exact`, only `port`."""
    start = DEFAULT_PORT if port is None else port
    last: OSError | None = None
    end = start + 1 if exact else min(start + PORT_TRIES, 65536)
    for candidate in range(start, end):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        if sys.platform == "win32":
            # Stop another process from binding the same port alongside us.
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        else:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((HOST, candidate))
        except OSError as exc:
            sock.close()
            last = exc
            continue
        sock.listen(128)
        sock.set_inheritable(False)
        return sock
    if exact:
        raise StelleError(
            "no_free_port",
            f"Port {start} is taken ({last}). It's set as api.oauth_redirect_port in "
            "stelle.toml, so Stelle needs that one. Stop what's using it, or change the setting.",
        )
    raise StelleError(
        "no_free_port",
        f"No free port between {start} and {start + PORT_TRIES - 1} ({last}). "
        "Pick another with --port.",
    )


def open_dispatcher(workspace: Workspace, passphrase: str | None = None) -> Dispatcher:
    """A dispatcher for this workspace, with its settings and secret store."""
    settings = workspace.load_settings()
    store = open_store(workspace, settings, passphrase=passphrase)
    return Dispatcher(workspace, settings=settings, secrets=Secrets(store))


def serve(
    workspace: Workspace,
    *,
    port: int | None = None,
    passphrase: str | None = None,
    on_ready: Callable[[str], None] | None = None,
) -> None:
    """Run the server until it's stopped. `on_ready` gets the browser URL, token included."""
    existing = running_server(workspace)
    if existing is not None and existing.pid != os.getpid():
        raise StelleError(
            "server_already_running",
            f"Stelle is already running for this workspace at {existing.url} "
            f"(process {existing.pid}). Stop it first, or use that one.",
        )

    dispatcher = open_dispatcher(workspace, passphrase)
    credentials = Credentials()
    fixed = dispatcher.settings.api.oauth_redirect_port
    sock = bind(fixed, exact=True) if port is None and fixed is not None else bind(port)
    actual_port: int = sock.getsockname()[1]
    app = create_app(
        workspace, dispatcher.settings, dispatcher, credentials=credentials, port=actual_port
    )
    config = uvicorn.Config(
        app,
        log_level="warning",
        access_log=False,  # the first request's URL carries the UI token
        server_header=False,
        lifespan="off",
    )
    server = uvicorn.Server(config)

    def stop() -> None:
        # Same graceful shutdown as Ctrl+C: finish open requests, then return from run().
        server.should_exit = True

    app.state.stop_server = stop
    pid = os.getpid()
    started = datetime.now(UTC)
    write_private(
        workspace.server_file,
        ServerInfo(port=actual_port, pid=pid, mcp_token=credentials.mcp_token, started_at=started),
    )
    write_private(
        workspace.cli_file, CliInfo(port=actual_port, pid=pid, cli_token=credentials.cli_token)
    )

    if on_ready is not None:
        url = f"http://{HOST}:{actual_port}/?token={credentials.ui_token}"
        threading.Thread(target=_when_started, args=(server, on_ready, url), daemon=True).start()
    restore = _stop_on_signals()
    try:
        server.run(sockets=[sock])
    except _Stopped:
        pass
    finally:
        restore()
        sock.close()
        _remove_if_ours(workspace.server_file, ServerInfo, pid)
        _remove_if_ours(workspace.cli_file, CliInfo, pid)


class _Stopped(Exception):
    """Ctrl+C or SIGTERM, after uvicorn's graceful shutdown."""


def _stop_on_signals() -> Callable[[], None]:
    """uvicorn shuts down gracefully on SIGINT and SIGTERM, then raises the signal again
    with the handler it found. With the default SIGTERM handler that kills the process
    before `server.json` is removed, so the handler raises `_Stopped` instead."""
    if threading.current_thread() is not threading.main_thread():
        return lambda: None

    def stop(signum: int, frame: FrameType | None) -> None:
        raise _Stopped

    previous = {sig: signal.signal(sig, stop) for sig in (signal.SIGINT, signal.SIGTERM)}

    def restore() -> None:
        for sig, handler in previous.items():
            signal.signal(sig, handler)

    return restore


def _when_started(server: uvicorn.Server, callback: Callable[[str], None], url: str) -> None:
    for _ in range(600):
        if server.started:
            callback(url)
            return
        if server.should_exit:
            return
        threading.Event().wait(0.05)


def _remove_if_ours(path: Path, model: type[ServerInfo] | type[CliInfo], pid: int) -> None:
    info = _read(path, model)
    if info is not None and info.pid == pid:
        with contextlib.suppress(FileNotFoundError):
            path.unlink()


def open_browser(url: str) -> None:
    webbrowser.open(url)
