"""Routes for the API client that aren't MCP tools: OAuth 2.0 sign-in and token status,
moving a written-out credential into the secret store, and the hosts each secret may go to.

Each route calls one core function. Sign-in, moving a credential and host lists are for
the UI and the CLI only. `/oauth/callback` is where the provider sends the browser back after
sign-in: it takes no Stelle token, because the provider's redirect doesn't carry
one, and the one-time `state` it brings is what lets it in.
"""

import html
from collections.abc import Callable

from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel, Field, JsonValue

from stelle.api.engine import ApiEngine, engine_of
from stelle.api.move import ACTION_CLASS, TOOL, Moved, move_to_secret_store
from stelle.api.oauth import LoginStarted, LoginStatus, TokenStatus
from stelle.api.uploads import MAX_UPLOAD_BYTES, save_upload
from stelle.core.actions import ActionClass
from stelle.core.dispatcher import Dispatcher
from stelle.core.errors import StelleError
from stelle.server.auth import Caller

CALLBACK_PATH = "/oauth/callback"
"""The same as `stelle.server.app.CALLBACK_PATH`, which the app checks without the extra."""


class LoginIn(BaseModel):
    request: str = Field(min_length=1, max_length=400)
    environment: str | None = Field(default=None, max_length=100)


class TokenStatusOut(TokenStatus):
    summary: str
    """`token set, expires at ...`, or why there's no token. Never the token."""


class HostsIn(BaseModel):
    hosts: list[str] = Field(max_length=50)
    """Exact hosts, or *.example.com for subdomains. Empty means the secret goes nowhere."""


class SecretHostsOut(BaseModel):
    hosts: dict[str, list[str]]
    """Each secret that has a list, and its hosts. Never a secret's value."""


class UploadedOut(BaseModel):
    path: str
    """Where the file was saved, relative to the workspace. Pass it to api_import."""


class MoveIn(BaseModel):
    request: str = Field(min_length=1, max_length=400)
    field: str = Field(min_length=1, max_length=200)
    name: str = Field(min_length=1, max_length=64)
    hosts: list[str] = Field(min_length=1, max_length=50)


_EXTENSIONS = {"json": ".json", "xml": ".xml", "html": ".html", "csv": ".csv", "pdf": ".pdf"}


def _extension(content_type: str | None) -> str:
    kind = (content_type or "").split(";")[0].strip().lower()
    for word, suffix in _EXTENSIONS.items():
        if word in kind:
            return suffix
    if kind.startswith("text/"):
        return ".txt"
    if kind.startswith("image/"):
        return "." + kind.removeprefix("image/").split("+")[0]
    return ".bin"


def callback_url(port: int) -> str:
    return f"http://127.0.0.1:{port}{CALLBACK_PATH}"


def api_router(
    dispatcher: Dispatcher,
    user: Callable[[Request], Caller],
    port: int,
    page: Callable[[str, str], str],
) -> APIRouter:
    """`user` lets the UI and the CLI in and refuses MCP clients."""
    router = APIRouter()
    as_user = Depends(user)

    def engine() -> ApiEngine:
        return engine_of(dispatcher.workspace, dispatcher.settings, dispatcher.secrets)

    @router.post("/api/oauth/logins")
    def start_login(body: LoginIn, caller: Caller = as_user) -> LoginStarted:  # pyright: ignore[reportUnusedFunction]
        """Start a browser sign-in. Open `authorization_url`, then poll the login."""
        fixed = dispatcher.settings.api.oauth_redirect_port
        if fixed is not None and fixed != port:
            raise StelleError(
                "oauth_redirect_port_mismatch",
                f"The OAuth redirect address is set to port {fixed} (api.oauth_redirect_port), "
                f"but Stelle is running on {port}. Stop it and start it again without --port.",
            )
        args = {"request": body.request, "environment": body.environment or ""}
        with dispatcher.user_change(caller.actor, "api_oauth_login", args, ActionClass.NETWORK):
            return engine().start_login(
                body.request, body.environment, caller.actor, callback_url(port)
            )

    @router.get("/api/oauth/logins/{login_id}")
    def login_status(login_id: str, caller: Caller = as_user) -> LoginStatus:  # pyright: ignore[reportUnusedFunction]
        return engine().logins.status(login_id)

    @router.post("/api/oauth/tokens")
    def fetch_token(body: LoginIn, caller: Caller = as_user) -> TokenStatusOut:  # pyright: ignore[reportUnusedFunction]
        """Get a new client credentials token now. Returns its status, never the token."""
        args = {"request": body.request, "environment": body.environment or ""}
        with dispatcher.user_change(caller.actor, "api_oauth_token", args, ActionClass.NETWORK):
            status = engine().fetch_token(body.request, body.environment, caller.actor)
        return TokenStatusOut(**status.model_dump(), summary=status.describe())

    @router.get("/api/oauth/token-status")
    def token_status(  # pyright: ignore[reportUnusedFunction]
        request: str, environment: str | None = None, caller: Caller = as_user
    ) -> TokenStatusOut:
        """Whether a request's OAuth 2.0 token is set and when it expires. Never the token."""
        status = engine().token_status(request, environment)
        return TokenStatusOut(**status.model_dump(), summary=status.describe())

    @router.post("/api/requests/move-secret")
    def move_secret(body: MoveIn, caller: Caller = as_user) -> Moved:  # pyright: ignore[reportUnusedFunction]
        """Put a credential written out in a request file in the secret store."""
        args = {"request": body.request, "field": body.field, "name": body.name}
        with dispatcher.user_change(
            caller.actor, TOOL, {**args, "hosts": [*body.hosts]}, ACTION_CLASS
        ):
            return move_to_secret_store(
                engine(), body.request, body.field, body.name, body.hosts, caller.actor
            )

    @router.get("/api/secret-hosts")
    def secret_hosts(caller: Caller = as_user) -> SecretHostsOut:  # pyright: ignore[reportUnusedFunction]
        """Where each secret may be sent."""
        return SecretHostsOut(hosts=engine().hosts.all())

    @router.put("/api/secret-hosts/{name}")
    def set_secret_hosts(  # pyright: ignore[reportUnusedFunction]
        name: str, body: HostsIn, caller: Caller = as_user
    ) -> SecretHostsOut:
        """Replace the hosts a secret may go to. Not open to MCP clients."""
        args: dict[str, JsonValue] = {"name": name, "hosts": [*body.hosts]}
        with dispatcher.user_change(caller.actor, "secret_hosts_set", args, ActionClass.WRITE):
            engine().hosts.set(name, body.hosts, caller.actor)
        return SecretHostsOut(hosts=engine().hosts.all())

    @router.get("/api/sends/{send_id}/body")
    def send_body(send_id: str, caller: Caller = as_user) -> FileResponse:  # pyright: ignore[reportUnusedFunction]
        """The whole response body of a send, as a download. Never shown as a page."""
        history = engine().history
        entry = history.get(send_id)
        body = entry.response.body if entry.response else None
        candidates = [history.cache_file(send_id), history.body_file(send_id)]
        found = next((p for p in candidates if p.is_file()), None)
        if body is None or found is None:
            raise StelleError("send_not_found", f"Send {send_id} has no stored body.")
        return FileResponse(
            found,
            media_type="application/octet-stream",
            filename=f"{send_id}{_extension(body.content_type)}",
            headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"},
        )

    @router.put("/api/imports/{filename}")
    async def upload_import(  # pyright: ignore[reportUnusedFunction]
        filename: str, request: Request, caller: Caller = as_user
    ) -> UploadedOut:
        """Save a file to import under imports/ in the workspace. The body is the file."""
        declared = request.headers.get("content-length")
        if declared is not None and declared.isdigit() and int(declared) > MAX_UPLOAD_BYTES:
            raise StelleError(
                "invalid_arguments",
                f"The file is over {MAX_UPLOAD_BYTES // 1024**2} MB. Put it in the workspace "
                "and import it by its path.",
            )
        data = await request.body()
        args: dict[str, JsonValue] = {"filename": filename, "bytes": len(data)}
        with dispatcher.user_change(caller.actor, "api_upload_import", args, ActionClass.WRITE):
            return UploadedOut(path=save_upload(dispatcher.workspace, filename, data))

    @router.get(CALLBACK_PATH, include_in_schema=False)
    def oauth_callback(  # pyright: ignore[reportUnusedFunction]
        state: str = "",
        code: str = "",
        error: str = "",
        error_description: str = "",
    ) -> HTMLResponse:
        """Where the provider sends the browser after sign-in. Hands the code to the core."""
        headers = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}
        try:
            engine().logins.complete(
                state, code, error=error or None, error_description=error_description or None
            )
        except StelleError as exc:
            body = (
                f"<h1>Sign-in didn't finish</h1><p>{html.escape(exc.message)}</p>"
                "<p>You can close this tab.</p>"
            )
            return HTMLResponse(page("Stelle", body), status_code=400, headers=headers)
        body = "<h1>Signed in</h1><p>Stelle has the token. You can close this tab.</p>"
        return HTMLResponse(page("Stelle", body), headers=headers)

    return router
