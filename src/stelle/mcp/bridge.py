"""`stelle mcp`: a stdio MCP server that forwards every tool call to the running Stelle server.

The bridge holds no logic. It lists tools from `GET /api/tools`, which comes from
the action registry, and sends each call to `POST /api/actions/{name}` with the
MCP token from `.stelle/server.json`. If no server is running for the workspace,
it starts `stelle serve --no-browser` in the background and waits for it.
"""

import json
import re
import subprocess
import sys
import time
from typing import Any
from urllib.parse import quote

import anyio
import httpx
import mcp.types as types
from mcp.server import Server, ServerRequestContext
from mcp.server.stdio import stdio_server

from stelle import __version__
from stelle.core.errors import StelleError
from stelle.core.workspace import Workspace
from stelle.server.auth import CLIENT_HEADER
from stelle.server.runtime import ServerInfo, running_server

START_TIMEOUT = 30.0
"""Seconds to wait for a background server to answer."""

INSTRUCTIONS = (
    "Stelle's tools work on the user's local workspace. Read-only tools run straight away. "
    "Tools that change something return a pending result with an approval_id until the user "
    "approves them in Stelle. Nothing has run until then. Tell the user what you asked for, "
    "and check later with approval_status."
)

_CLIENT_NAME = re.compile(r"[^A-Za-z0-9._-]+")

type Context = ServerRequestContext[dict[str, Any]]


def client_name(ctx: Context) -> str:
    """The MCP client's name from its handshake, cut down to what an actor allows."""
    params = ctx.session.client_params
    raw = params.client_info.name if params is not None else ""
    name = _CLIENT_NAME.sub("-", raw).strip("-")[:64]
    return name or "unknown"


def start_server(workspace: Workspace) -> subprocess.Popen[bytes]:
    """Start `stelle serve --no-browser` for the workspace, detached from this process."""
    command = [
        sys.executable,
        "-m",
        "stelle",
        "serve",
        "--workspace",
        str(workspace.root),
        "--no-browser",
    ]
    with workspace.server_log.open("ab") as log:
        if sys.platform == "win32":
            flags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS
            # An MCP client may run the bridge in a Windows job that ends every process in
            # it when the client closes; the Python MCP SDK does. Leaving the job keeps the
            # server running after the bridge, as on Linux and macOS. A job that doesn't
            # allow leaving refuses with access denied, and then the server stops with the
            # client. Approvals are files, so they still work after a restart.
            try:
                return subprocess.Popen(
                    command,
                    stdin=subprocess.DEVNULL,
                    stdout=log,
                    stderr=log,
                    creationflags=flags | subprocess.CREATE_BREAKAWAY_FROM_JOB,
                )
            except OSError:  # access denied: the job doesn't allow it
                log.write(
                    b"stelle mcp: the MCP client's job doesn't let the server leave it, "
                    b"so the server stops when the client does.\n"
                )
                log.flush()
            return subprocess.Popen(
                command, stdin=subprocess.DEVNULL, stdout=log, stderr=log, creationflags=flags
            )
        return subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=log,
            start_new_session=True,  # keeps running when the bridge stops
        )


def find_or_start(workspace: Workspace, timeout: float = START_TIMEOUT) -> ServerInfo:
    """The running server for the workspace, started in the background if there's none."""
    info = running_server(workspace)
    if info is not None and _healthy(info):
        return info
    process = start_server(workspace)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        info = running_server(workspace)
        if info is not None and _healthy(info):
            return info
        # Another bridge may have won the race, so only give up once nothing answers.
        if process.poll() is not None and running_server(workspace) is None:
            break
        time.sleep(0.1)
    raise StelleError(
        "server_not_started",
        f"Stelle's server didn't start for {workspace.root}. See .stelle/server.log, "
        "or run `stelle serve` there yourself and try again.",
    )


def _healthy(info: ServerInfo) -> bool:
    try:
        response = httpx.get(
            f"{info.url}/api/health",
            headers={"Authorization": f"Bearer {info.mcp_token}"},
            timeout=2.0,
            trust_env=False,
        )
    except httpx.HTTPError:
        return False
    return response.status_code == 200


class Upstream:
    """The connection to the running server. Finds it again if it restarts."""

    def __init__(self, workspace: Workspace) -> None:
        self._workspace = workspace
        self._info: ServerInfo | None = None
        self._lock = anyio.Lock()

    async def request(
        self, method: str, path: str, client: str, body: dict[str, Any] | None = None
    ) -> httpx.Response:
        for attempt in range(2):
            info = await self._server(fresh=attempt > 0)
            try:
                async with httpx.AsyncClient(trust_env=False, timeout=300.0) as http:
                    response = await http.request(
                        method,
                        f"{info.url}{path}",
                        json=body,
                        headers={
                            "Authorization": f"Bearer {info.mcp_token}",
                            CLIENT_HEADER: client,
                        },
                    )
            except httpx.TransportError:
                if attempt == 0:
                    continue
                raise
            # 401 means the server restarted with a new token.
            if response.status_code == 401 and attempt == 0:
                continue
            return response
        raise AssertionError("unreachable")

    async def _server(self, *, fresh: bool) -> ServerInfo:
        async with self._lock:
            if fresh or self._info is None:
                self._info = await anyio.to_thread.run_sync(find_or_start, self._workspace)
            return self._info


def _error_text(response: httpx.Response) -> str:
    try:
        body = response.json()
        return f"{body['code']}: {body['message']}"
    except (ValueError, KeyError, TypeError):
        return f"Stelle answered {response.status_code}."


def make_server(workspace: Workspace) -> Server[dict[str, Any]]:
    upstream = Upstream(workspace)

    async def list_tools(
        ctx: Context, params: types.PaginatedRequestParams | None
    ) -> types.ListToolsResult:
        response = await upstream.request("GET", "/api/tools", client_name(ctx))
        if not response.is_success:
            raise StelleError("internal_error", _error_text(response))
        tools: list[types.Tool] = []
        for item in response.json():
            action_class = item["action_class"]
            tools.append(
                types.Tool(
                    name=item["name"],
                    description=item["description"],
                    input_schema=item["input_schema"],
                    annotations=types.ToolAnnotations(
                        read_only_hint=action_class == "read",
                        destructive_hint=action_class == "destructive",
                        open_world_hint=action_class == "network",
                    ),
                )
            )
        return types.ListToolsResult(tools=tools)

    async def call_tool(ctx: Context, params: types.CallToolRequestParams) -> types.CallToolResult:
        try:
            response = await upstream.request(
                "POST",
                f"/api/actions/{quote(params.name, safe='')}",
                client_name(ctx),
                dict(params.arguments or {}),
            )
        except StelleError as exc:
            return _error_result(f"{exc.code}: {exc.message}")
        except httpx.HTTPError as exc:
            return _error_result(f"Couldn't reach Stelle's server ({type(exc).__name__}).")
        if not response.is_success:
            return _error_result(_error_text(response))
        body: dict[str, Any] = response.json()
        return types.CallToolResult(
            content=[types.TextContent(type="text", text=json.dumps(body, ensure_ascii=False))],
            structured_content=body,
        )

    return Server(
        "stelle",
        version=__version__,
        instructions=INSTRUCTIONS,
        on_list_tools=list_tools,
        on_call_tool=call_tool,
    )


def _error_result(text: str) -> types.CallToolResult:
    return types.CallToolResult(content=[types.TextContent(type="text", text=text)], is_error=True)


async def serve_stdio(workspace: Workspace) -> None:
    server = make_server(workspace)
    async with stdio_server() as (read_stream, write_stream):
        await server.run(read_stream, write_stream, server.create_initialization_options())


def run(workspace: Workspace) -> None:
    anyio.run(serve_stdio, workspace)
