"""The FastAPI app: local auth, the HTTP API over the dispatcher, and the web UI.

Routes only call the dispatcher and the core objects it holds. No logic lives here.
"""

import contextlib
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime
from pathlib import Path
from typing import Annotated
from urllib.parse import urlencode

from fastapi import Body, Depends, FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from pydantic import BaseModel, JsonValue
from starlette.exceptions import HTTPException as StarletteHTTPException

import stelle.core.builtin  # pyright: ignore[reportUnusedImport]  (registers actions)
from stelle import __version__
from stelle.core.actions import ActionClass, ActionInfo, Actor
from stelle.core.approvals import Approval, ApprovalStatus
from stelle.core.audit import AuditEntry, AuditFilter, VerifyResult
from stelle.core.dispatcher import Completed, Dispatcher, Pending
from stelle.core.errors import StelleError
from stelle.core.settings import Settings
from stelle.core.workspace import Workspace
from stelle.server.auth import CLIENT_HEADER, Caller, Credentials, LocalOrigin, cookie_name

# Each tool's actions register on import. A tool whose extra isn't installed is skipped.
with contextlib.suppress(ImportError):
    import stelle.data  # noqa: F401  # pyright: ignore[reportUnusedImport]

log = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).parent / "static"
"""Where the built web UI goes (`pnpm -C ui build`). Not in git."""

STATUS: dict[str, int] = {
    "not_a_workspace": 500,
    "invalid_settings": 500,
    "invalid_actor": 400,
    "action_not_found": 404,
    "invalid_arguments": 422,
    "approval_not_found": 404,
    "approval_already_decided": 409,
    "approval_not_allowed": 403,
    "approval_expired": 409,
    "allowance_not_permitted": 400,
    "secret_not_found": 404,
    "invalid_secret_name": 400,
    "secret_backend_unavailable": 503,
    "secret_store_read_only": 400,
    "wrong_passphrase": 500,
    "audit_chain_broken": 500,
    "server_already_running": 409,
    "server_not_started": 503,
    "no_free_port": 503,
    "internal_error": 500,
}
"""HTTP status for each core error code. Anything else is 400."""

INTERNAL_ERROR = (
    "Something went wrong inside Stelle. The details are in the server's log. "
    "Try again, and report it if it keeps happening."
)


class ApiError(BaseModel):
    code: str
    message: str


class Health(BaseModel):
    status: str = "ok"
    version: str
    workspace: str


class Allowances(BaseModel):
    allowed: list[ActionClass]


class AllowanceChange(BaseModel):
    action_class: ActionClass


def _error(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(ApiError(code=code, message=message).model_dump(), status_code=status)


def _caller(request: Request) -> Caller:
    caller: Caller = request.state.caller
    return caller


def _user(request: Request) -> Caller:
    """The UI or CLI. The MCP token gets 403."""
    caller = _caller(request)
    if not caller.is_user:
        raise _NotPermittedError
    return caller


class _NotPermittedError(Exception):
    """The MCP token asked for something only the user can do."""


AnyCaller = Annotated[Caller, Depends(_caller)]
UserCaller = Annotated[Caller, Depends(_user)]


def create_app(
    workspace: Workspace,
    settings: Settings,
    dispatcher: Dispatcher,
    *,
    credentials: Credentials,
    port: int,
    static_dir: Path | None = None,
) -> FastAPI:
    """The app for one launch. `port` is the port it's served on, for the `Host` check."""
    origin = LocalOrigin(port)
    cookie = cookie_name(port)
    ui_dir = STATIC_DIR if static_dir is None else static_dir
    app = FastAPI(
        title="Stelle",
        version=__version__,
        docs_url=None,
        redoc_url=None,
        openapi_url="/api/openapi.json",
    )
    app.state.settings = settings

    @app.middleware("http")
    async def guard(  # pyright: ignore[reportUnusedFunction]
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        if not origin.host_ok(request.headers.get("host")):
            return _error(403, "forbidden_host", "Stelle only answers requests to its own address.")
        if not origin.origin_ok(request.headers.get("origin")):
            return _error(
                403, "forbidden_origin", "Stelle doesn't accept requests from other websites."
            )

        url_token = request.query_params.get("token")
        if url_token is not None and request.method == "GET":
            if credentials.kind_of(url_token) != "ui":
                return _unauthenticated(request)
            # Swap the token in the URL for a cookie, then drop it from the address bar.
            query = [(k, v) for k, v in request.query_params.multi_items() if k != "token"]
            target = request.url.path + (f"?{urlencode(query)}" if query else "")
            response = RedirectResponse(target, status_code=303)
            response.set_cookie(
                cookie, credentials.ui_token, httponly=True, samesite="strict", path="/"
            )
            response.headers["Cache-Control"] = "no-store"
            response.headers["Referrer-Policy"] = "no-referrer"
            return response

        caller = _authenticate(request, credentials, cookie)
        if isinstance(caller, Response):
            return caller
        request.state.caller = caller
        try:
            return await call_next(request)
        except _NotPermittedError:
            return _error(
                403,
                "not_permitted",
                "MCP clients can't approve or reject changes, change allowances or read the "
                "audit log. Do it in the Stelle UI or with the stelle command.",
            )
        except Exception as exc:
            # Log the scrubbed message only: a traceback can hold secret values.
            info = dispatcher.error_info(exc)
            log.error(
                "unexpected error on %s %s: %s", request.method, request.url.path, info.message
            )
            return _error(500, "internal_error", INTERNAL_ERROR)

    @app.exception_handler(StelleError)
    async def stelle_error(  # pyright: ignore[reportUnusedFunction]
        request: Request, exc: StelleError
    ) -> JSONResponse:
        if exc.code == "internal_error":
            # The core has scrubbed the message, but it's for the log, not the client.
            log.error("error on %s %s: %s", request.method, request.url.path, exc.message)
            return _error(500, "internal_error", INTERNAL_ERROR)
        return _error(STATUS.get(exc.code, 400), exc.code, exc.message)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(  # pyright: ignore[reportUnusedFunction]
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        # Locations and messages only: the rejected values may be secrets.
        problems = "; ".join(
            f"{'.'.join(str(p) for p in err.get('loc', ()))}: {err.get('msg', 'invalid')}"
            for err in exc.errors()
        )
        return _error(422, "invalid_request", f"The request isn't valid: {problems}.")

    @app.exception_handler(StarletteHTTPException)
    async def http_error(  # pyright: ignore[reportUnusedFunction]
        request: Request, exc: StarletteHTTPException
    ) -> JSONResponse:
        if exc.status_code == 404:
            return _error(404, "not_found", "There's nothing at this address.")
        if exc.status_code == 405:
            return _error(405, "method_not_allowed", "This address doesn't take that method.")
        return _error(exc.status_code, "http_error", str(exc.detail))

    # Any token

    @app.get("/api/health")
    def health(caller: AnyCaller) -> Health:  # pyright: ignore[reportUnusedFunction]
        return Health(version=__version__, workspace=workspace.root.name)

    @app.get("/api/tools")
    def tools(caller: AnyCaller) -> list[ActionInfo]:  # pyright: ignore[reportUnusedFunction]
        return dispatcher.registry.describe()

    @app.post("/api/actions/{name}")
    def call_action(  # pyright: ignore[reportUnusedFunction]
        name: str,
        caller: AnyCaller,
        args: Annotated[dict[str, JsonValue] | None, Body()] = None,
    ) -> Completed | Pending:
        return dispatcher.call(name, args or {}, caller.actor)

    @app.get("/api/approvals/{approval_id}")
    def get_approval(  # pyright: ignore[reportUnusedFunction]
        approval_id: str, caller: AnyCaller
    ) -> Approval:
        return dispatcher.approval_status(approval_id)

    # UI and CLI only

    @app.get("/api/approvals")
    def list_approvals(  # pyright: ignore[reportUnusedFunction]
        caller: UserCaller, status: ApprovalStatus | None = None
    ) -> list[Approval]:
        return dispatcher.approvals.list(status)

    @app.post("/api/approvals/{approval_id}/approve")
    def approve(approval_id: str, caller: UserCaller) -> Approval:  # pyright: ignore[reportUnusedFunction]
        return dispatcher.approve(approval_id, caller.actor)

    @app.post("/api/approvals/{approval_id}/reject")
    def reject(approval_id: str, caller: UserCaller) -> Approval:  # pyright: ignore[reportUnusedFunction]
        return dispatcher.reject(approval_id, caller.actor)

    def _allowances() -> Allowances:
        return Allowances(allowed=sorted(dispatcher.allowances.allowed))

    @app.get("/api/allowances")
    def get_allowances(caller: UserCaller) -> Allowances:  # pyright: ignore[reportUnusedFunction]
        return _allowances()

    @app.post("/api/allowances")
    def grant(  # pyright: ignore[reportUnusedFunction]
        change: AllowanceChange, caller: UserCaller
    ) -> Allowances:
        dispatcher.allowances.grant(change.action_class, caller.actor)
        return _allowances()

    @app.delete("/api/allowances")
    def revoke(  # pyright: ignore[reportUnusedFunction]
        action_class: ActionClass, caller: UserCaller
    ) -> Allowances:
        dispatcher.allowances.revoke(action_class, caller.actor)
        return _allowances()

    @app.get("/api/audit")
    def audit(  # pyright: ignore[reportUnusedFunction]
        caller: UserCaller,
        since: datetime | None = None,
        until: datetime | None = None,
        tool: str | None = None,
        actor: str | None = None,
        limit: Annotated[int | None, Query(ge=1)] = None,
    ) -> list[AuditEntry]:
        entries = dispatcher.audit.read(
            AuditFilter(since=since, until=until, tool=tool, actor=actor)
        )
        return entries[-limit:] if limit else entries

    @app.get("/api/audit/verify")
    def verify(caller: UserCaller) -> VerifyResult:  # pyright: ignore[reportUnusedFunction]
        return dispatcher.audit.verify()

    @app.api_route("/api/{rest:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
    def unknown_api(rest: str, caller: AnyCaller) -> Response:  # pyright: ignore[reportUnusedFunction]
        return _error(404, "not_found", "There's no API endpoint at this address.")

    # The web UI

    @app.get("/{path:path}", include_in_schema=False)
    def ui(path: str, caller: AnyCaller) -> Response:  # pyright: ignore[reportUnusedFunction]
        index = ui_dir / "index.html"
        if not index.is_file():
            return HTMLResponse(_PLACEHOLDER, headers={"Cache-Control": "no-store"})
        root = ui_dir.resolve()
        wanted = (root / path).resolve()
        if path and wanted.is_relative_to(root) and wanted.is_file():
            return FileResponse(wanted)
        return FileResponse(index, headers={"Cache-Control": "no-store"})

    return app


def _authenticate(request: Request, credentials: Credentials, cookie: str) -> Caller | Response:
    token: str | None = None
    header = request.headers.get("authorization", "")
    scheme, _, value = header.partition(" ")
    if scheme.lower() == "bearer" and value:
        token = value.strip()
    kind = credentials.kind_of(token) if token else None
    if kind is None:
        from_cookie = request.cookies.get(cookie)
        if from_cookie and credentials.kind_of(from_cookie) == "ui":
            kind = "ui"
    if kind is None:
        return _unauthenticated(request)
    if kind == "mcp":
        client = request.headers.get(CLIENT_HEADER) or "unknown"
        try:
            actor = Actor.parse(f"mcp:{client}")
        except StelleError as exc:
            return _error(400, exc.code, exc.message)
        return Caller("mcp", actor)
    return Caller(kind, Actor.parse(kind))


def _unauthenticated(request: Request) -> Response:
    message = (
        "This needs Stelle's token. Open the link `stelle serve` printed, or use the "
        "stelle command."
    )
    if request.url.path.startswith("/api/"):
        return _error(401, "not_authenticated", message)
    return HTMLResponse(_page("Stelle", f"<p>{message}</p>"), status_code=401)


def _page(title: str, body: str) -> str:
    return f"""<!doctype html>
<html lang="en">
<head><meta charset="utf-8"><title>{title}</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{font-family:system-ui,sans-serif;max-width:36rem;margin:4rem auto;padding:0 1rem;
line-height:1.5}}code{{font-size:.95em}}</style></head>
<body>{body}</body>
</html>
"""


_PLACEHOLDER = _page(
    "Stelle",
    "<h1>Stelle is running</h1>"
    "<p>The web UI isn't built. Build it with <code>pnpm -C ui build</code> and reload "
    "this page.</p>"
    "<p>Meanwhile you can use the <code>stelle</code> command and the MCP tools.</p>",
)
