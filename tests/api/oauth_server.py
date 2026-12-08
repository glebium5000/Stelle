"""A fake OAuth 2.0 provider for the API client's tests.

It issues tokens for the client credentials grant and for the authorisation code
grant with PKCE (S256), refreshes them, and guards `/api/me`, which answers 401
without a token it issued and hasn't expired. Sign-in needs no person: `/authorize`
redirects straight back with a code.

Tests change its behaviour through `Provider`: tokens that expire soon or have
expired, no refresh tokens, a wrong `state` or a refusal on the redirect back, and
a resource that refuses every token. `Provider.requests` records each call to
`/token` with its form, so tests can check what Stelle sent.
"""

import base64
import contextlib
import hashlib
import secrets
import time
from collections.abc import Generator
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlencode

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response

from tests.api import server

CLIENT_ID = "stelle-test-client"
CLIENT_SECRET = "cs-9fK2pQ7vL3xZ8wR4"
"""The client secret the provider expects. Tests store it as a Stelle secret."""


@dataclass
class _Code:
    challenge: str
    redirect_uri: str
    scope: str


@dataclass
class Provider:
    """The provider's state and the knobs tests turn."""

    url: str = ""
    expires_in: int = 3600
    issue_refresh: bool = True
    wrong_state: bool = False
    deny: bool = False
    refuse_all: bool = False
    tokens: dict[str, float] = field(default_factory=dict[str, float])
    """Access token to the time it expires."""
    refresh_tokens: set[str] = field(default_factory=set[str])
    codes: dict[str, _Code] = field(default_factory=dict[str, _Code])
    requests: list[dict[str, str]] = field(default_factory=list[dict[str, str]])
    """Each call to /token: the form, plus `auth` for the client's Basic credentials."""
    api_calls: list[str] = field(default_factory=list[str])
    """The bearer token of each call to /api/me, valid or not."""
    every_token: list[str] = field(default_factory=list[str])
    """Every access and refresh token ever issued, including revoked ones."""

    def expire_all(self) -> None:
        """Every access token the provider issued expires now."""
        for token in self.tokens:
            self.tokens[token] = 0.0

    def forget_all(self) -> None:
        """The provider forgets every access token, as when it revokes them."""
        self.tokens.clear()

    def issued(self) -> list[str]:
        """Every access and refresh token issued, for leak checks."""
        return list(self.every_token)

    def grants(self) -> list[str]:
        return [r.get("grant_type", "") for r in self.requests]

    def reset(self) -> None:
        self.expires_in = 3600
        self.issue_refresh = True
        self.wrong_state = self.deny = self.refuse_all = False
        self.requests.clear()
        self.api_calls.clear()


def _client(request: Request, form: dict[str, str]) -> tuple[str, str]:
    header = request.headers.get("authorization", "")
    if header.lower().startswith("basic "):
        decoded = base64.b64decode(header[6:]).decode()
        user, _, password = decoded.partition(":")
        return user, password
    return form.get("client_id", ""), form.get("client_secret", "")


def _error(code: str, status: int = 400) -> JSONResponse:
    return JSONResponse({"error": code}, status_code=status)


def create_app(provider: Provider) -> FastAPI:
    app = FastAPI()

    def issue(scope: str) -> dict[str, Any]:
        access = f"at-{secrets.token_urlsafe(24)}"
        provider.tokens[access] = time.time() + provider.expires_in
        provider.every_token.append(access)
        out: dict[str, Any] = {
            "access_token": access,
            "token_type": "Bearer",
            "expires_in": provider.expires_in,
            "scope": scope,
        }
        if provider.issue_refresh:
            refresh = f"rt-{secrets.token_urlsafe(24)}"
            provider.refresh_tokens.add(refresh)
            provider.every_token.append(refresh)
            out["refresh_token"] = refresh
        return out

    @app.post("/token")
    async def token(request: Request) -> Response:  # pyright: ignore[reportUnusedFunction]
        form = {k: str(v) for k, v in (await request.form()).items()}
        client_id, client_secret = _client(request, form)
        provider.requests.append(
            {**form, "auth": "basic" if "authorization" in request.headers else "body"}
        )
        if client_id != CLIENT_ID:
            return _error("invalid_client", 401)
        grant = form.get("grant_type")
        if grant == "client_credentials":
            if client_secret != CLIENT_SECRET:
                return _error("invalid_client", 401)
            return JSONResponse(issue(form.get("scope", "")))
        if grant == "authorization_code":
            found = provider.codes.pop(form.get("code", ""), None)
            if found is None or found.redirect_uri != form.get("redirect_uri"):
                return _error("invalid_grant")
            verifier = form.get("code_verifier", "")
            digest = hashlib.sha256(verifier.encode()).digest()
            if base64.urlsafe_b64encode(digest).rstrip(b"=").decode() != found.challenge:
                return _error("invalid_grant")
            return JSONResponse(issue(found.scope))
        if grant == "refresh_token":
            refresh = form.get("refresh_token", "")
            if refresh not in provider.refresh_tokens:
                return _error("invalid_grant")
            provider.refresh_tokens.discard(refresh)
            return JSONResponse(issue(form.get("scope", "")))
        return _error("unsupported_grant_type")

    @app.get("/authorize")
    def authorize(request: Request) -> Response:  # pyright: ignore[reportUnusedFunction]
        query = request.query_params
        if (
            query.get("response_type") != "code"
            or query.get("client_id") != CLIENT_ID
            or query.get("code_challenge_method") != "S256"
            or not query.get("code_challenge")
        ):
            return _error("invalid_request")
        redirect_uri = query.get("redirect_uri", "")
        state = "forged-state" if provider.wrong_state else query.get("state", "")
        if provider.deny:
            params = {"error": "access_denied", "error_description": "No.", "state": state}
        else:
            code = secrets.token_urlsafe(16)
            provider.codes[code] = _Code(
                query["code_challenge"], redirect_uri, query.get("scope", "")
            )
            params = {"code": code, "state": state}
        return RedirectResponse(f"{redirect_uri}?{urlencode(params)}", status_code=302)

    @app.get("/api/me")
    def me(request: Request) -> Response:  # pyright: ignore[reportUnusedFunction]
        header = request.headers.get("authorization", "")
        token = header.removeprefix("Bearer ").strip()
        provider.api_calls.append(token)
        expires = provider.tokens.get(token)
        if provider.refuse_all or expires is None or expires < time.time():
            return JSONResponse(
                {"error": "invalid_token"},
                status_code=401,
                headers={"WWW-Authenticate": 'Bearer error="invalid_token"'},
            )
        return JSONResponse({"ok": True})

    return app


@contextlib.contextmanager
def running() -> Generator[Provider]:
    provider = Provider()
    with server.running(make=lambda port: create_app(provider)) as started:
        provider.url = started.url
        yield provider


if __name__ == "__main__":
    # For the browser tests: serve until stopped, and print the address.
    import threading

    with running() as started:
        print(started.url, flush=True)
        threading.Event().wait()
