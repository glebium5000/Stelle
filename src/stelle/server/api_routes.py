"""Routes for the API client that aren't MCP tools: OAuth 2.0 sign-in and token status,
and moving a written-out credential into the secret store.

Each route calls one core function. Sign-in and moving a credential are for the UI and
the CLI only. `/oauth/callback` is where the provider sends the browser back after
sign-in: it takes no Stelle token, because the provider's redirect doesn't carry
one, and the one-time `state` it brings is what lets it in.
"""

import html
from collections.abc import Callable

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from stelle.api.engine import ApiEngine, engine_of
from stelle.api.move import ACTION_CLASS, TOOL, Moved, move_to_secret_store
from stelle.api.oauth import LoginStarted, LoginStatus, TokenStatus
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


class MoveIn(BaseModel):
    request: str = Field(min_length=1, max_length=400)
    field: str = Field(min_length=1, max_length=200)
    name: str = Field(min_length=1, max_length=64)
    hosts: list[str] = Field(min_length=1, max_length=50)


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
        args = {"request": body.request, "environment": body.environment or ""}
        with dispatcher.user_change(caller.actor, "api_oauth_login", args, ActionClass.NETWORK):
            return engine().start_login(
                body.request, body.environment, caller.actor, callback_url(port)
            )

    @router.get("/api/oauth/logins/{login_id}")
    def login_status(login_id: str, caller: Caller = as_user) -> LoginStatus:  # pyright: ignore[reportUnusedFunction]
        return engine().logins.status(login_id)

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
