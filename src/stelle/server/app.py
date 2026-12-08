"""The FastAPI app: local auth, the HTTP API over the dispatcher, and the web UI.

Routes only call the dispatcher and the core objects it holds. No logic lives here.
"""

import contextlib
import html
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Annotated
from urllib.parse import urlencode

from fastapi import Body, Depends, FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from pydantic import BaseModel, Field, JsonValue
from starlette.exceptions import HTTPException as StarletteHTTPException

import stelle.core.builtin  # pyright: ignore[reportUnusedImport]  (registers actions)
from stelle import __version__
from stelle.core.actions import ActionClass, ActionContext, ActionInfo, Actor
from stelle.core.approvals import Approval, ApprovalStatus
from stelle.core.audit import AuditEntry, AuditFilter, VerifyResult
from stelle.core.dispatcher import Completed, Dispatcher, Pending
from stelle.core.errors import StelleError
from stelle.core.redact import SECRET_REF_PREFIX
from stelle.core.secrets import check_name
from stelle.core.settings import Settings
from stelle.core.workspace import Workspace
from stelle.server.auth import (
    CLIENT_HEADER,
    Caller,
    Credentials,
    LocalOrigin,
    LoginLinks,
    cookie_name,
)
from stelle.server.ui_state import EditorTabs, load_editor_tabs, save_editor_tabs
from stelle.server.workspace_files import DataFiles, list_data_files

# Each tool's actions register on import. A tool whose extra isn't installed is skipped.
with contextlib.suppress(ImportError):
    import stelle.data  # pyright: ignore[reportUnusedImport]
with contextlib.suppress(ImportError):
    import stelle.api  # noqa: F401  # pyright: ignore[reportUnusedImport]

CALLBACK_PATH = "/oauth/callback"
"""Where an OAuth 2.0 provider sends the browser back after sign-in."""
api_router = None
with contextlib.suppress(ImportError):
    from stelle.server.api_routes import api_router

notebook_router = None
with contextlib.suppress(ImportError):
    from stelle.server.notebook_routes import notebook_router

chart_router = None
with contextlib.suppress(ImportError):
    from stelle.server.chart_routes import chart_router

if TYPE_CHECKING:
    from stelle.data.engine import DataEngine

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
    "job_not_found": 404,
    "result_not_found": 404,
    "source_not_found": 404,
    "file_not_found": 404,
    "source_exists": 409,
    "file_exists": 409,
    "database_busy": 409,
    "path_not_allowed": 403,
    "notebook_not_found": 404,
    "cell_not_found": 404,
    "notebook_exists": 409,
    "notebook_changed": 409,
    "notebook_unsaved": 409,
    "oauth_state_invalid": 400,
    "oauth_login_required": 409,
    "oauth_token_failed": 502,
    "oauth_login_failed": 400,
    "login_not_found": 404,
    "secret_exists": 409,
    "literal_not_found": 404,
    "chart_template_not_found": 404,
    "chart_template_exists": 409,
}
"""HTTP status for each core error code. Anything else is 400."""

ARROW_STREAM = "application/vnd.apache.arrow.stream"
TOTAL_ROWS_HEADER = "X-Stelle-Total-Rows"
MAX_PAGE_ROWS = 10_000
MAX_AUDIT_PAGE = 500
MAX_BODY_BYTES = 64 * 1024**2
"""Bigger request bodies get 413. Notebooks and SQL are far smaller."""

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


class LoginLink(BaseModel):
    url: str
    """Opens the UI once. Expires after five minutes if nobody opens it."""


class Stopping(BaseModel):
    stopping: bool = True


class SecretValue(BaseModel):
    value: str = Field(min_length=1, max_length=10_000)


class SecretSaved(BaseModel):
    name: str
    reference: str
    """What to put in a source or action instead of the value: `secret:<name>`."""


class SecretNames(BaseModel):
    names: list[str]


class AuditPage(BaseModel):
    """One page of the audit log, newest first."""

    total: int
    """Entries that match the filters, across all pages."""

    offset: int
    entries: list[AuditEntry]
    tools: list[str]
    """Every tool in the log, for filtering. Ignores the filters."""

    actors: list[str]
    """Every actor in the log, for filtering. Ignores the filters."""


def _error(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(ApiError(code=code, message=message).model_dump(), status_code=status)


def _caller(request: Request) -> Caller:
    caller: Caller = request.state.caller
    return caller


NOT_FOR_MCP = (
    "MCP clients can't approve or reject changes, change allowances, read the audit log, "
    "fetch raw result pages or edit an open notebook. Do it in the Stelle UI or with the "
    "stelle command."
)


def _user(request: Request) -> Caller:
    """The UI or CLI. The MCP token gets 403."""
    caller = _caller(request)
    if not caller.is_user:
        raise _NotPermittedError(NOT_FOR_MCP)
    return caller


def _ui(request: Request) -> Caller:
    """The browser only."""
    caller = _caller(request)
    if caller.kind != "ui":
        raise _NotPermittedError("Only the Stelle UI in your browser can use this.")
    return caller


def _cli(request: Request) -> Caller:
    """The `stelle` command only."""
    caller = _caller(request)
    if caller.kind != "cli":
        raise _NotPermittedError("Only the stelle command can use this.")
    return caller


class _NotPermittedError(Exception):
    """A token asked for something it isn't allowed to do."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


AnyCaller = Annotated[Caller, Depends(_caller)]
UserCaller = Annotated[Caller, Depends(_user)]
UICaller = Annotated[Caller, Depends(_ui)]
CLICaller = Annotated[Caller, Depends(_cli)]


def create_app(
    workspace: Workspace,
    settings: Settings,
    dispatcher: Dispatcher,
    *,
    credentials: Credentials,
    port: int,
    static_dir: Path | None = None,
    links: LoginLinks | None = None,
) -> FastAPI:
    """The app for one launch. `port` is the port it's served on, for the `Host` check.

    Set `app.state.stop_server` to a function that stops the server, for `stelle stop`.
    """
    origin = LocalOrigin(port)
    login_links = links or LoginLinks()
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
    app.state.stop_server = None

    def set_ui_cookie(response: Response) -> None:
        response.set_cookie(
            cookie, credentials.ui_token, httponly=True, samesite="strict", path="/"
        )
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"

    def without_param(request: Request, name: str) -> str:
        query = [(k, v) for k, v in request.query_params.multi_items() if k != name]
        return request.url.path + (f"?{urlencode(query)}" if query else "")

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
            response = RedirectResponse(without_param(request, "token"), status_code=303)
            set_ui_cookie(response)
            return response

        login_code = request.query_params.get("login")
        if login_code is not None and request.method == "GET":
            if not login_links.redeem(login_code):
                return HTMLResponse(
                    _page(
                        "Stelle",
                        "<p>This link has been used or has expired. Run "
                        "<code>stelle open</code> again for a new one.</p>",
                    ),
                    status_code=401,
                    headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
                )
            # A page that moves on by itself, not a redirect. `stelle open` and `stelle
            # serve` open this link from a local file, so a redirect would keep counting
            # as a navigation from another site and the SameSite=Strict cookie it sets
            # wouldn't be sent to the next page. A refresh from this page is same-site.
            target = html.escape(without_param(request, "login"), quote=True)
            response = HTMLResponse(
                _page(
                    "Stelle",
                    f'<p>Signed in. <a href="{target}">Open Stelle</a>.</p>',
                    head=f'<meta http-equiv="refresh" content="0;url={target}">',
                ),
                headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
            )
            set_ui_cookie(response)
            return response

        if api_router is not None and request.url.path == CALLBACK_PATH:
            # The provider's redirect carries no Stelle token. The one-time `state` in
            # it is checked by the core, which refuses anything it didn't hand out.
            if request.method != "GET":
                return _error(405, "method_not_allowed", "The sign-in callback takes GET.")
            response = await call_next(request)
            response.headers["Cache-Control"] = "no-store"
            return response

        caller = _authenticate(request, credentials, cookie)
        if isinstance(caller, Response):
            return caller
        if _too_large(request.headers.get("content-length")):
            return _error(
                413,
                "request_too_large",
                f"Stelle takes request bodies up to {MAX_BODY_BYTES // 1024**2} MB.",
            )
        request.state.caller = caller
        try:
            return await call_next(request)
        except _NotPermittedError as exc:
            return _error(403, "not_permitted", exc.message)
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
        default = 404 if exc.code.endswith("_not_found") else 400
        return _error(STATUS.get(exc.code, default), exc.code, exc.message)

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

    @app.get("/api/audit/entries")
    def audit_page(  # pyright: ignore[reportUnusedFunction]
        caller: UserCaller,
        since: datetime | None = None,
        until: datetime | None = None,
        tool: str | None = None,
        actor: str | None = None,
        offset: Annotated[int, Query(ge=0)] = 0,
        limit: Annotated[int, Query(ge=1, le=MAX_AUDIT_PAGE)] = 50,
    ) -> AuditPage:
        """Audit entries newest first, a page at a time, for the audit screen."""
        everything = dispatcher.audit.read()
        wanted = AuditFilter(since=since, until=until, tool=tool, actor=actor)
        matching = [e for e in reversed(everything) if wanted.matches(e)]
        return AuditPage(
            total=len(matching),
            offset=offset,
            entries=matching[offset : offset + limit],
            tools=sorted({e.tool for e in everything}),
            actors=sorted({e.actor for e in everything}),
        )

    @app.get("/api/audit/verify")
    def verify(caller: UserCaller) -> VerifyResult:  # pyright: ignore[reportUnusedFunction]
        return dispatcher.audit.verify()

    @app.get(
        "/api/data/results/{result_id}/pages",
        response_class=Response,
        responses={200: {"content": {ARROW_STREAM: {}}}},
    )
    def result_page(  # pyright: ignore[reportUnusedFunction]
        result_id: str,
        caller: UserCaller,
        offset: Annotated[int, Query(ge=0)] = 0,
        limit: Annotated[int, Query(ge=1, le=MAX_PAGE_ROWS)] = 1000,
    ) -> Response:
        """A slice of a finished result as Arrow IPC stream bytes."""
        engine = _data_engine(dispatcher, caller)
        total = engine.results.info(result_id).total_rows
        body = engine.page_ipc(result_id, offset, limit)
        return Response(
            body,
            media_type=ARROW_STREAM,
            headers={TOTAL_ROWS_HEADER: str(total), "Cache-Control": "no-store"},
        )

    @app.get("/api/workspace/files")
    def workspace_files(caller: UICaller) -> DataFiles:  # pyright: ignore[reportUnusedFunction]
        return list_data_files(workspace)

    @app.get("/api/workspace/editor-tabs")
    def get_editor_tabs(caller: UICaller) -> EditorTabs:  # pyright: ignore[reportUnusedFunction]
        return load_editor_tabs(workspace)

    @app.put("/api/workspace/editor-tabs")
    def put_editor_tabs(  # pyright: ignore[reportUnusedFunction]
        tabs: EditorTabs, caller: UICaller
    ) -> EditorTabs:
        save_editor_tabs(workspace, tabs)
        return tabs

    @app.get("/api/secrets")
    def secret_names(caller: UICaller) -> SecretNames:  # pyright: ignore[reportUnusedFunction]
        return SecretNames(names=sorted(dispatcher.secrets.store.list()))

    @app.put("/api/secrets/{name}")
    def set_secret(  # pyright: ignore[reportUnusedFunction]
        name: str, body: SecretValue, caller: UICaller
    ) -> SecretSaved:
        """Save a value in the secret store. The response holds only its reference."""
        store = dispatcher.secrets.store
        # The audit entry, when there is one, names the secret. The value never goes in it.
        with dispatcher.user_change(caller.actor, "secret_set", {"name": name}, ActionClass.WRITE):
            store.set(check_name(name), body.value)
        dispatcher.secrets.remember(name, body.value)
        return SecretSaved(name=name, reference=f"{SECRET_REF_PREFIX}{name}")

    @app.post("/api/session/ui-link")
    def ui_link(caller: CLICaller) -> LoginLink:  # pyright: ignore[reportUnusedFunction]
        code = login_links.issue()
        return LoginLink(url=f"http://127.0.0.1:{port}/?login={code}")

    @app.post("/api/server/stop")
    def stop(caller: CLICaller) -> Stopping:  # pyright: ignore[reportUnusedFunction]
        stop_server: Callable[[], None] | None = app.state.stop_server
        if stop_server is None:
            raise StelleError(
                "server_not_started", "This server can't be stopped from here. Use Ctrl+C."
            )
        stop_server()
        return Stopping()

    if notebook_router is not None:
        app.include_router(notebook_router(dispatcher, _user))
    if chart_router is not None:
        app.include_router(chart_router(dispatcher, _user))

    if api_router is not None:
        app.include_router(api_router(dispatcher, _user, port, _page))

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
        # The built UI's file names never hold backslashes or colons or start with a
        # slash. Refusing those first keeps Windows from resolving a drive or network path.
        plain = bool(path) and not path.startswith("/") and not any(c in path for c in "\\:")
        wanted = (root / path).resolve() if plain else root
        if plain and wanted.is_relative_to(root) and wanted.is_file():
            return FileResponse(wanted)
        return FileResponse(index, headers={"Cache-Control": "no-store"})

    return app


def _too_large(length: str | None) -> bool:
    try:
        return length is not None and int(length) > MAX_BODY_BYTES
    except ValueError:
        return True


def _data_engine(dispatcher: Dispatcher, caller: Caller) -> "DataEngine":
    """The workspace's data engine, the same one the data actions use."""
    try:
        from stelle.data.engine import engine_for
    except ImportError:
        raise StelleError(
            "action_not_found",
            "The data workbench isn't installed. Install Stelle with the data extra.",
        ) from None
    ctx = ActionContext(
        workspace=dispatcher.workspace,
        settings=dispatcher.settings,
        secrets=dispatcher.secrets,
        actor=caller.actor,
        started_at=dispatcher.started_at,
    )
    return engine_for(ctx)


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
        "This needs Stelle's token. Run `stelle open` in the workspace folder to sign in "
        "with a new link."
    )
    if request.url.path.startswith("/api/"):
        return _error(401, "not_authenticated", message)
    return HTMLResponse(_page("Stelle", f"<p>{message}</p>"), status_code=401)


def _page(title: str, body: str, head: str = "") -> str:
    return f"""<!doctype html>
<html lang="en">
<head><meta charset="utf-8"><title>{title}</title>{head}
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{font-family:system-ui,sans-serif;max-width:36rem;margin:4rem auto;padding:0 1rem;
line-height:1.5}}code{{font-size:.95em}}</style></head>
<body>{body}</body>
</html>
"""


_PLACEHOLDER = _page(
    "Stelle",
    "<h1>Stelle is running</h1>"
    "<p>The web UI isn't built. From a clone of the repository, run "
    "<code>pnpm -C ui install</code> and then <code>pnpm -C ui build</code>, and reload "
    "this page.</p>"
    "<p>Meanwhile you can use the <code>stelle</code> command and the MCP tools.</p>",
)
