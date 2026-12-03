"""OAuth 2.0: getting tokens, keeping them in the secret store and refreshing them.

Two grants: client credentials, and authorisation code with PKCE (S256). Authlib
builds the protocol's messages: the authorisation URL, the token request bodies,
the PKCE challenge and the expiry of a token response. Stelle sends them with its
own httpx client, so the checks every send gets apply here too: secret host lists,
Stelle's own server, TLS settings and quiet logs.

A token is kept in the secret store under a name made from the collection and the
auth settings, `oauth-<collection>-<hash>`, and its refresh token under the same
name with `-refresh`. Expiry and other details that aren't secret go in
`.stelle/api/oauth-tokens.json`. Nothing token-shaped goes into collection files or
the history.

Starting a browser sign-in is for the UI and the CLI only. `OAuthLogins` keeps the
sign-ins waiting for their redirect, in memory, each with its own `state`. The
server's `/oauth/callback` route hands the code it gets to `complete`, which
accepts each `state` once.
"""
# Authlib ships no type information.
# pyright: reportMissingTypeStubs=false, reportUnknownVariableType=false
# pyright: reportUnknownMemberType=false, reportUnknownArgumentType=false

import base64
import hashlib
import re
import secrets as random
import ssl
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal
from urllib.parse import quote

import httpx
from authlib.oauth2.rfc6749.parameters import prepare_grant_uri, prepare_token_request
from authlib.oauth2.rfc6749.wrappers import OAuth2Token
from authlib.oauth2.rfc7636 import create_s256_code_challenge
from pydantic import BaseModel, ValidationError

from stelle import __version__
from stelle.api.hosts import HostBindings
from stelle.api.quiet import quiet
from stelle.api.variables import Resolved
from stelle.core.actions import Actor
from stelle.core.errors import StelleError
from stelle.core.private_files import write_private
from stelle.core.secrets import Secrets
from stelle.core.workspace import Workspace

TOKEN_PREFIX = "oauth-"
REFRESH_SUFFIX = "-refresh"
EXPIRY_LEEWAY_SECONDS = 60
"""A token this close to expiry is refreshed before a send."""
LOGIN_SECONDS = 600
"""How long a browser sign-in waits for its redirect."""
MAX_LOGINS = 50
TOKEN_RESPONSE_BYTES = 1024**2

GrantType = Literal["client_credentials", "authorization_code"]


@dataclass(frozen=True)
class PlannedOAuth:
    """An OAuth 2.0 auth setting with its variables filled in and secrets as names."""

    grant: GrantType
    token_url: Resolved
    authorization_url: Resolved
    client_id: Resolved
    client_secret: Resolved
    scopes: tuple[Resolved, ...]
    audience: Resolved
    client_auth: Literal["basic", "body"]
    collection: str | None

    @property
    def secrets(self) -> frozenset[str]:
        """The secrets sent to the token URL to get a token."""
        found: set[str] = set()
        for item in (
            self.token_url,
            self.authorization_url,
            self.client_id,
            self.client_secret,
            self.audience,
            *self.scopes,
        ):
            found |= item.secrets
        return frozenset(found)


_SLUG = re.compile(r"[^a-z0-9]+")


def token_name(oauth: PlannedOAuth) -> str:
    """The secret a token is kept under: `oauth-<collection>-<12 hex digits>`.

    The digits are a hash of the collection and the settings that decide which token
    you get: the grant, the token and authorisation URLs, the client id, the scopes
    and the audience, as written once variables are filled in. The client secret
    isn't part of it, so changing the secret keeps the token. Two requests with the
    same settings share a token; a different token URL never does.
    """
    parts = [
        oauth.collection or "",
        oauth.grant,
        oauth.token_url.masked(),
        oauth.authorization_url.masked(),
        oauth.client_id.masked(),
        " ".join(sorted(s.masked() for s in oauth.scopes)),
        oauth.audience.masked(),
    ]
    digest = hashlib.sha256("\x00".join(parts).encode("utf-8")).hexdigest()[:12]
    slug = _SLUG.sub("-", (oauth.collection or "adhoc").lower()).strip("-")[:30] or "adhoc"
    return f"{TOKEN_PREFIX}{slug}-{digest}"


def refresh_name(name: str) -> str:
    return f"{name}{REFRESH_SUFFIX}"


# What is kept about a token, without its value


class TokenInfo(BaseModel):
    collection: str | None = None
    grant: GrantType
    token_host: str
    token_type: str = "Bearer"
    scope: str | None = None
    obtained_at: datetime
    expires_at: datetime | None = None
    has_refresh: bool = False


class _TokenFile(BaseModel):
    version: int = 1
    tokens: dict[str, TokenInfo] = {}


class TokenStatus(BaseModel):
    """What `stelle api auth status` shows. Never the token."""

    name: str
    reference: str
    collection: str | None = None
    grant: GrantType | None = None
    token_set: bool
    expires_at: datetime | None = None
    expired: bool = False
    has_refresh: bool = False
    hosts: list[str] = []

    def describe(self) -> str:
        if not self.token_set:
            return "no token yet"
        if self.expires_at is None:
            return "token set, no expiry given"
        when = self.expires_at.strftime("%Y-%m-%d %H:%M:%S UTC")
        if self.expired:
            after = " It's refreshed on the next send." if self.has_refresh else ""
            return f"token set, expired at {when}.{after}"
        return f"token set, expires at {when}"


def _expiring(info: TokenInfo, leeway: float = EXPIRY_LEEWAY_SECONDS) -> bool:
    if info.expires_at is None:
        return False
    return info.expires_at.timestamp() - leeway < time.time()


@dataclass(frozen=True)
class Fetched:
    """A token in hand for a send. `fresh` is true when this send got it."""

    name: str
    value: str
    fresh: bool


class TokenGuard:
    """What the engine lends the token client: the checks and TLS of its own sends."""

    def __init__(
        self,
        refuse_own_server: Callable[[httpx.URL], None],
        ssl_context: Callable[[bool], ssl.SSLContext],
        trust_env: Callable[[], bool],
    ) -> None:
        self.refuse_own_server = refuse_own_server
        self.ssl_context = ssl_context
        self.trust_env = trust_env


class OAuthTokens:
    """Getting, keeping and refreshing tokens for one workspace."""

    def __init__(
        self, workspace: Workspace, secrets: Secrets, hosts: HostBindings, guard: TokenGuard
    ) -> None:
        self._path = workspace.state / "api" / "oauth-tokens.json"
        self.secrets = secrets
        self.hosts = hosts
        self.guard = guard
        self._lock = threading.RLock()

    # Status

    def status(self, name: str) -> TokenStatus:
        info = self._read().tokens.get(name)
        token_set = self._stored(name) is not None
        return TokenStatus(
            name=name,
            reference=f"secret:{name}",
            collection=info.collection if info else None,
            grant=info.grant if info else None,
            token_set=token_set,
            expires_at=info.expires_at if info else None,
            expired=bool(info and token_set and _expiring(info, 0)),
            has_refresh=bool(info and info.has_refresh),
            hosts=self.hosts.get(name),
        )

    def statuses(self) -> list[TokenStatus]:
        return [self.status(name) for name in sorted(self._read().tokens)]

    # Getting a token for a send

    def ensure(
        self,
        oauth: PlannedOAuth,
        values: Mapping[str, str],
        timeout: float,
        verify: bool,
        actor: Actor,
        api_host: str,
        *,
        force: bool = False,
    ) -> Fetched:
        """A token for a send: the stored one while it's good, else a refreshed or new one.

        `force` skips the stored token, after the API refused it with 401. A grant that
        needs a browser sign-in and has no token to refresh raises `oauth_login_required`.
        """
        name = token_name(oauth)
        with self._lock:
            info = self._read().tokens.get(name)
            current = self._stored(name)
            if current is not None and not force and (info is None or not _expiring(info)):
                self.secrets.remember(name, current)
                return Fetched(name, current, fresh=False)
            refresh = self._stored(refresh_name(name)) if info and info.has_refresh else None
            if refresh is not None:
                self.secrets.remember(refresh_name(name), refresh)
                try:
                    token = self._request(
                        oauth,
                        values,
                        timeout,
                        verify,
                        [("refresh_token", refresh)],
                        "refresh_token",
                        also_sends=frozenset({refresh_name(name)}),
                    )
                except StelleError as exc:
                    if oauth.grant != "client_credentials":
                        raise _login_required(name, exc.message) from None
                else:
                    if "refresh_token" not in token:
                        token["refresh_token"] = refresh
                    return self._save(oauth, token, values, actor, api_host)
            if oauth.grant == "client_credentials":
                extra = [("scope", " ".join(s.reveal(values) for s in oauth.scopes))]
                if oauth.audience.parts:
                    extra.append(("audience", oauth.audience.reveal(values)))
                token = self._request(oauth, values, timeout, verify, extra, "client_credentials")
                return self._save(oauth, token, values, actor, api_host)
            raise _login_required(name, None)

    def exchange_code(
        self,
        oauth: PlannedOAuth,
        values: Mapping[str, str],
        timeout: float,
        verify: bool,
        code: str,
        verifier: str,
        redirect_uri: str,
        actor: Actor,
        api_host: str,
    ) -> Fetched:
        """Swap an authorisation code for a token and keep it."""
        with self._lock:
            token = self._request(
                oauth,
                values,
                timeout,
                verify,
                [("code", code), ("code_verifier", verifier), ("redirect_uri", redirect_uri)],
                "authorization_code",
            )
            return self._save(oauth, token, values, actor, api_host)

    # Internals

    def _request(
        self,
        oauth: PlannedOAuth,
        values: Mapping[str, str],
        timeout: float,
        verify: bool,
        params: list[tuple[str, str]],
        grant_type: str,
        also_sends: frozenset[str] = frozenset(),
    ) -> dict[str, Any]:
        url = token_url(oauth, values)
        # The client id and secret, and a refresh token, go to the token URL's host only.
        self.hosts.check(oauth.secrets | also_sends, url.host)
        self.guard.refuse_own_server(url)
        client_id = oauth.client_id.reveal(values)
        client_secret = oauth.client_secret.reveal(values)
        headers = {"Accept": "application/json", "User-Agent": f"stelle/{__version__}"}
        kwargs: dict[str, str] = {k: v for k, v in params if v and k != "redirect_uri"}
        redirect_uri = next((v for k, v in params if k == "redirect_uri"), None)
        if oauth.client_auth == "basic" and client_secret:
            # RFC 6749 2.3.1: both parts form-encoded, then joined and base64-encoded.
            pair = f"{quote(client_id, safe='')}:{quote(client_secret, safe='')}"
            basic = base64.b64encode(pair.encode("utf-8")).decode("ascii")
            headers["Authorization"] = f"Basic {basic}"
            if oauth.client_secret.secrets:
                self.secrets.remember(sorted(oauth.client_secret.secrets)[0], basic)
        else:
            kwargs["client_id"] = client_id
            if client_secret:
                kwargs["client_secret"] = client_secret
        body: str = prepare_token_request(grant_type, "", redirect_uri=redirect_uri, **kwargs)
        headers["Content-Type"] = "application/x-www-form-urlencoded"
        try:
            with (
                quiet(),
                httpx.Client(
                    verify=self.guard.ssl_context(verify),
                    timeout=httpx.Timeout(timeout),
                    follow_redirects=False,
                    trust_env=self.guard.trust_env(),
                ) as client,
            ):
                response = client.post(url, content=body.encode("utf-8"), headers=headers)
        except httpx.TimeoutException:
            raise _failed(url, f"didn't answer within {timeout:g} seconds") from None
        except (httpx.HTTPError, OSError, ssl.SSLError) as exc:
            raise _failed(url, f"couldn't be reached ({type(exc).__name__})") from None
        return _parse(url, response)

    def _save(
        self,
        oauth: PlannedOAuth,
        token: dict[str, Any],
        values: Mapping[str, str],
        actor: Actor,
        api_host: str,
    ) -> Fetched:
        name = token_name(oauth)
        store = self.secrets.store
        if store.read_only:
            raise StelleError(
                "secret_store_read_only",
                "Stelle keeps OAuth tokens in the secret store, and the env backend can't "
                'be written to. Set backend = "keyring" or "file" under [secrets] in '
                "stelle.toml.",
            )
        known = self._read()
        if name not in known.tokens and self._stored(name) is not None:
            raise StelleError(
                "secret_exists",
                f"There's already a secret called {name} that Stelle didn't get as an OAuth "
                "token, so it wasn't replaced. Rename that secret and send again.",
            )
        parsed = OAuth2Token(dict(token))
        access = str(parsed["access_token"])
        refresh = parsed.get("refresh_token")
        store.set(name, access)
        self.secrets.remember(name, access)
        host = token_url(oauth, values).host
        # A token may go to the token URL's host. The API's host is added only when you
        # send or sign in yourself: an MCP client can't give a token a new place to go.
        self.hosts.grant_token(name, [host, api_host] if actor.is_user else [host])
        if isinstance(refresh, str) and refresh:
            store.set(refresh_name(name), refresh)
            self.secrets.remember(refresh_name(name), refresh)
            self.hosts.grant_token(refresh_name(name), [host])
        expires = parsed.get("expires_at")
        scope = parsed.get("scope")
        known.tokens[name] = TokenInfo(
            collection=oauth.collection,
            grant=oauth.grant,
            token_host=host,
            token_type=str(parsed.get("token_type") or "Bearer"),
            scope=str(scope) if isinstance(scope, str) else None,
            obtained_at=datetime.now(UTC),
            expires_at=datetime.fromtimestamp(expires, UTC) if isinstance(expires, int) else None,
            has_refresh=isinstance(refresh, str) and bool(refresh),
        )
        self._write(known)
        return Fetched(name, access, fresh=True)

    def _stored(self, name: str) -> str | None:
        try:
            value = self.secrets.store.get(name)
        except StelleError:
            return None
        return value or None

    def _read(self) -> _TokenFile:
        try:
            return _TokenFile.model_validate_json(self._path.read_text(encoding="utf-8"))
        except (OSError, ValidationError, ValueError):
            return _TokenFile()

    def _write(self, data: _TokenFile) -> None:
        data.tokens = dict(sorted(data.tokens.items()))
        write_private(self._path, data.model_dump_json(indent=2).encode("utf-8"))


def token_url(oauth: PlannedOAuth, values: Mapping[str, str]) -> httpx.URL:
    return checked_url(oauth.token_url, values, "token URL")


def checked_url(value: Resolved, values: Mapping[str, str], what: str) -> httpx.URL:
    masked = value.masked()
    try:
        url = httpx.URL(value.reveal(values).strip())
    except (httpx.InvalidURL, ValueError, TypeError):
        url = None
    if url is None or url.scheme not in ("http", "https") or not url.host:
        raise StelleError(
            "invalid_url",
            f"The OAuth {what} {masked[:200]!r} isn't a URL Stelle can use. It has to start "
            "with http:// or https:// and name a host.",
        )
    if url.userinfo:
        raise StelleError(
            "invalid_url",
            f"The OAuth {what} holds a username or password. Put the client id and secret "
            "in the auth settings instead.",
        )
    return url


def _parse(url: httpx.URL, response: httpx.Response) -> dict[str, Any]:
    if 300 <= response.status_code < 400:
        raise _failed(
            url,
            f"answered with a redirect ({response.status_code}). Stelle doesn't follow "
            "redirects from a token URL. Check the address",
        )
    try:
        data: object = response.json() if len(response.content) <= TOKEN_RESPONSE_BYTES else None
    except ValueError:
        data = None
    if not isinstance(data, dict):
        raise _failed(url, f"answered {response.status_code} without a JSON token")
    body: dict[str, Any] = data  # pyright: ignore[reportUnknownVariableType]
    if "error" in body or response.status_code >= 400:
        error = str(body.get("error") or response.status_code)[:100]
        detail = body.get("error_description")
        said = f": {str(detail)[:300]}" if detail else ""
        raise _failed(url, f"refused the token request with {error}{said}")
    if not isinstance(body.get("access_token"), str) or not body["access_token"]:
        raise _failed(url, "answered without an access_token")
    return body


def _failed(url: httpx.URL, what: str) -> StelleError:
    return StelleError(
        "oauth_token_failed", f"The OAuth token URL at {url.host} {what}. Nothing else was sent."
    )


def _login_required(name: str, reason: str | None) -> StelleError:
    why = f" Refreshing the token failed: {reason}" if reason else ""
    return StelleError(
        "oauth_login_required",
        f"This request needs you to sign in through your browser first, and secret:{name} "
        f"holds no token to use.{why} Run `stelle api auth login <collection>/<path>`, then "
        "send again. Nothing was sent.",
    )


# Browser sign-ins (authorisation code with PKCE)


class LoginStarted(BaseModel):
    login_id: str
    authorization_url: str
    """Open this in the browser. It holds the state and the PKCE challenge, no secret."""
    expires_in: int = LOGIN_SECONDS


class LoginStatus(BaseModel):
    login_id: str
    status: Literal["waiting", "done", "failed", "expired"]
    token: TokenStatus | None = None
    error: str | None = None


@dataclass
class _Login:
    id: str
    state: str
    verifier: str
    oauth: PlannedOAuth
    values: Mapping[str, str] = field(repr=False)
    redirect_uri: str
    actor: Actor
    api_host: str
    timeout: float
    verify: bool
    started: float = field(default_factory=time.monotonic)
    status: Literal["waiting", "done", "failed", "expired"] = "waiting"
    error: str | None = None
    taken: bool = False
    """Its redirect has arrived. A second one with the same state is refused."""

    @property
    def expired(self) -> bool:
        return time.monotonic() - self.started > LOGIN_SECONDS


class OAuthLogins:
    """Browser sign-ins waiting for their redirect, kept in memory."""

    def __init__(self, tokens: OAuthTokens) -> None:
        self.tokens = tokens
        self._logins: dict[str, _Login] = {}
        self._lock = threading.Lock()

    def start(
        self,
        oauth: PlannedOAuth,
        values: Mapping[str, str],
        *,
        actor: Actor,
        redirect_uri: str,
        api_host: str,
        timeout: float,
        verify: bool,
    ) -> LoginStarted:
        """Make the authorisation URL for a sign-in. The UI and the CLI only."""
        if not actor.is_user:
            raise StelleError(
                "approval_not_allowed",
                "MCP clients can't start a browser sign-in. Ask the user to run "
                "`stelle api auth login <collection>/<path>`.",
            )
        if oauth.grant != "authorization_code":
            raise StelleError(
                "invalid_auth",
                "This request uses the client credentials grant, which needs no sign-in. "
                "Send it and Stelle gets a token itself.",
            )
        url = checked_url(oauth.authorization_url, values, "authorization URL")
        self.tokens.hosts.check(oauth.client_id.secrets, url.host)
        state = random.token_urlsafe(32)
        verifier = random.token_urlsafe(48)
        extra: dict[str, str] = {
            "code_challenge": create_s256_code_challenge(verifier),
            "code_challenge_method": "S256",
        }
        if oauth.audience.parts:
            extra["audience"] = oauth.audience.reveal(values)
        scopes = [s.reveal(values) for s in oauth.scopes]
        authorization_url: str = prepare_grant_uri(
            str(url),
            client_id=oauth.client_id.reveal(values),
            response_type="code",
            redirect_uri=redirect_uri,
            scope=scopes or None,
            state=state,
            **extra,
        )
        login = _Login(
            id="login_" + random.token_hex(6),
            state=state,
            verifier=verifier,
            oauth=oauth,
            values=dict(values),
            redirect_uri=redirect_uri,
            actor=actor,
            api_host=api_host,
            timeout=timeout,
            verify=verify,
        )
        with self._lock:
            self._forget_old()
            self._logins[login.id] = login
        return LoginStarted(login_id=login.id, authorization_url=authorization_url)

    def complete(
        self,
        state: str | None,
        code: str | None,
        error: str | None = None,
        error_description: str | None = None,
    ) -> LoginStatus:
        """Finish the sign-in a redirect belongs to. Each `state` is accepted once."""
        with self._lock:
            login = next(
                (
                    item
                    for item in self._logins.values()
                    if not item.taken
                    and state is not None
                    and random.compare_digest(item.state.encode(), state.encode())
                ),
                None,
            )
            if login is None:
                raise StelleError(
                    "oauth_state_invalid",
                    "This sign-in isn't one Stelle started, or it has already been used. "
                    "Start it again with `stelle api auth login <collection>/<path>`.",
                )
            # Taken now, so a second use of the same state finds nothing.
            login.taken = True
        if login.expired:
            login.status = "expired"
            login.error = "The sign-in took more than ten minutes. Start it again."
            raise StelleError("oauth_state_invalid", login.error)
        if error or not code:
            said = f" ({error_description[:300]})" if error_description else ""
            login.error = f"The provider didn't sign you in: {(error or 'no code')[:100]}{said}."
            login.status = "failed"
            raise StelleError("oauth_login_failed", login.error)
        try:
            fetched = self.tokens.exchange_code(
                login.oauth,
                login.values,
                login.timeout,
                login.verify,
                code,
                login.verifier,
                login.redirect_uri,
                login.actor,
                login.api_host,
            )
        except StelleError as exc:
            login.error = exc.message
            login.status = "failed"
            raise
        login.status = "done"
        return LoginStatus(login_id=login.id, status="done", token=self.tokens.status(fetched.name))

    def status(self, login_id: str) -> LoginStatus:
        with self._lock:
            login = self._logins.get(login_id)
        if login is None:
            raise StelleError(
                "login_not_found",
                f"There's no sign-in {login_id!r}. It may have been started before the "
                "server restarted. Start it again.",
            )
        if login.status == "waiting" and login.expired:
            login.status = "expired"
            login.error = "The sign-in took more than ten minutes. Start it again."
        token = self.tokens.status(token_name(login.oauth)) if login.status == "done" else None
        return LoginStatus(login_id=login.id, status=login.status, token=token, error=login.error)

    def _forget_old(self) -> None:
        now = time.monotonic()
        stale = [k for k, v in self._logins.items() if now - v.started > 2 * LOGIN_SECONDS]
        for key in stale:
            del self._logins[key]
        while len(self._logins) >= MAX_LOGINS:
            self._logins.pop(next(iter(self._logins)))
