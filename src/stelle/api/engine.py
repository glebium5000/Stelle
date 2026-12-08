"""The API client's engine: one per open workspace.

It owns the collections, the secret host lists, cookie jars, send jobs and the
history. A send is checked before anything goes out (variables, secrets and
their hosts, files, the URL), then runs as a job: httpx's async client on its
own event loop in the job's thread, so cancelling stops it at once wherever it
is waiting.
"""

import asyncio
import contextlib
import hashlib
import ipaddress
import logging
import re
import secrets as random
import socket
import ssl
import threading
import time
from collections import OrderedDict
from collections.abc import AsyncIterator, Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from http.cookiejar import CookieJar
from pathlib import Path
from typing import IO, Any, Literal

import httpx

from stelle import __version__
from stelle.api import sigv4
from stelle.api.cookies import CookieStore
from stelle.api.history import SendHistory
from stelle.api.hosts import HostBindings, normalise_host
from stelle.api.models import RequestDef
from stelle.api.oauth import (
    LoginStarted,
    OAuthLogins,
    OAuthTokens,
    TokenGuard,
    TokenStatus,
    token_name,
)
from stelle.api.quiet import quiet
from stelle.api.request import (
    AwsSigning,
    FilePart,
    Header,
    Plan,
    Prepared,
    effective_auth,
    effective_settings,
    plan,
    prepare,
    scope_for,
)
from stelle.api.results import (
    BodyInfo,
    HeaderOut,
    HistoryEntry,
    Hop,
    Outcome,
    ResponseInfo,
    SentRequest,
    Timing,
)
from stelle.api.store import CollectionStore, Loaded
from stelle.core.actions import ActionContext, Actor
from stelle.core.errors import ErrorInfo, StelleError
from stelle.core.jobs import JobCancelled, JobHandle, JobRunner, JobStatus
from stelle.core.private_files import restrict_folder_to_owner
from stelle.core.redact import MIN_SCRUB_LENGTH, REDACTED, SECRET_REF_PREFIX, Redactor
from stelle.core.secrets import Secrets
from stelle.core.settings import Settings
from stelle.core.workspace import Workspace

log = logging.getLogger(__name__)

USER_AGENT = f"stelle/{__version__}"
CHUNK = 64 * 1024
LARGE_BODY_KEEP = 1024**2
"""How much of a body too big for history is kept with the entry: its first megabyte."""

TRUST_ENV = True
"""Use the proxy and certificate settings in the environment, as other HTTP tools do.
Tests switch it off."""

TEXT_TYPES = ("json", "xml", "javascript", "html", "x-www-form-urlencoded", "yaml", "csv")

SendStatus = Literal["running", "done", "failed", "cancelled"]


@dataclass
class SendState:
    """Where a send stands. `entry` is set once it's in the history."""

    send_id: str
    status: SendStatus
    elapsed_seconds: float = 0.0
    entry: HistoryEntry | None = None
    error: ErrorInfo | None = None


@dataclass
class _Send:
    """Everything a send job needs. Built and checked before the job starts."""

    id: str
    actor: str
    prepared: Prepared
    plan: Plan
    collection: str | None
    environment: str | None
    request_path: str | None
    request_id: str | None
    started_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    renew: Callable[[], Prepared] | None = None
    """For a send with a stored OAuth token: gets a new token and builds the request
    again. Used once, when the API answers 401."""
    signatures: list[str] = field(default_factory=list[str])
    """SigV4 signatures sent so far. One works for a while, so it's scrubbed like a
    secret from what comes back."""


@dataclass
class _Progress:
    """What a send has done so far, so a failed or cancelled one can still be recorded."""

    request: httpx.Request | None = None
    hops: list[Hop] = field(default_factory=list[Hop])
    response: ResponseInfo | None = None
    timing: Timing | None = None
    warnings: list[str] = field(default_factory=list[str])
    started: float = field(default_factory=time.perf_counter)


class _Trace:
    """Timestamps of httpcore's trace events for one request."""

    def __init__(self) -> None:
        self.at: dict[str, float] = {}

    async def __call__(self, name: str, info: Mapping[str, Any]) -> None:
        self.at.setdefault(name, time.perf_counter())

    def span(self, event: str) -> float | None:
        start, end = self.at.get(f"{event}.started"), self.at.get(f"{event}.complete")
        if start is None or end is None:
            return None
        return max(0.0, (end - start) * 1000)


class _FileBody:
    """A file as a request body, read in pieces. Can be read again for a redirect or digest."""

    def __init__(self, path: Path) -> None:
        self._path = path

    async def __aiter__(self) -> AsyncIterator[bytes]:
        with self._path.open("rb") as fh:
            while chunk := fh.read(CHUNK):
                yield chunk


class Scrubber:
    """Replaces known secret values in a stream of bytes, across chunk boundaries."""

    def __init__(self, known: Mapping[str, str]) -> None:
        pairs = [
            (value.encode("utf-8"), reference.encode("utf-8"))
            for value, reference in known.items()
            if len(value) >= MIN_SCRUB_LENGTH
        ]
        self._pairs = sorted(pairs, key=lambda pair: len(pair[0]), reverse=True)
        self._hold = max((len(value) for value, _ in self._pairs), default=1) - 1
        self._tail = b""

    def feed(self, chunk: bytes) -> bytes:
        if not self._pairs:
            return chunk
        data = self._replace(self._tail + chunk)
        if self._hold == 0:
            self._tail = b""
            return data
        # The end of this chunk may be the start of a secret that the next one finishes.
        self._tail = data[-self._hold :]
        return data[: -self._hold]

    def flush(self) -> bytes:
        data, self._tail = self._replace(self._tail), b""
        return data

    def _replace(self, data: bytes) -> bytes:
        for value, reference in self._pairs:
            if value in data:
                data = data.replace(value, reference)
        return data


def is_text(content_type: str | None, sample: bytes) -> bool:
    """Whether a body should be shown as text."""
    kind = (content_type or "").split(";", 1)[0].strip().lower()
    if kind.startswith("text/") or any(word in kind for word in TEXT_TYPES):
        return True
    if kind and kind != "application/octet-stream":
        return False
    try:
        sample[:4096].decode("utf-8")
    except UnicodeDecodeError as exc:
        # A character cut off at the end of the sample is fine.
        return exc.start >= len(sample[:4096]) - 4 and b"\x00" not in sample[:4096]
    return b"\x00" not in sample[:4096] and bool(sample)


def _loopback(address: str) -> bool:
    try:
        ip = ipaddress.ip_address(address.split("%", 1)[0])
    except ValueError:
        return False
    mapped = getattr(ip, "ipv4_mapped", None)
    if mapped is not None:
        ip = mapped
    return ip.is_loopback or ip.is_unspecified


def _port(url: httpx.URL) -> int:
    return url.port or (443 if url.scheme == "https" else 80)


def _same_origin_or_upgrade(old: httpx.URL, new: httpx.URL) -> bool:
    if normalise_host(old.host) != normalise_host(new.host):
        return False
    if old.scheme == new.scheme and _port(old) == _port(new):
        return True
    return (old.scheme, new.scheme, _port(old), _port(new)) == ("http", "https", 80, 443)


class ApiEngine:
    def __init__(self, workspace: Workspace, settings: Settings, secrets: Secrets) -> None:
        self.workspace = workspace
        self.settings = settings
        self.secrets = secrets
        self.redactor = Redactor(secrets.resolved)
        self.dir = workspace.state / "api"
        self.dir.mkdir(parents=True, exist_ok=True)
        cache = workspace.cache_dir / "api"
        cache.mkdir(parents=True, exist_ok=True)
        restrict_folder_to_owner(self.dir)
        self.store = CollectionStore(workspace)
        self.hosts = HostBindings(workspace)
        self.cookies = CookieStore(self.dir / "cookies")
        self.history = SendHistory(
            self.dir / "history",
            cache,
            max_entries=settings.api.history_max_entries,
            max_bytes=settings.api.history_max_mb * 1024**2,
        )
        self.jobs = JobRunner(max_workers=8)
        self.own_ports: Callable[[], set[int]] = self._server_ports
        """The ports Stelle's own server listens on, which sends are refused to."""
        self.oauth = OAuthTokens(
            workspace,
            secrets,
            self.hosts,
            TokenGuard(self._refuse_own_server_now, self._ssl_context, lambda: TRUST_ENV),
        )
        self.logins = OAuthLogins(self.oauth)
        self._lock = threading.Lock()
        self._sends: OrderedDict[str, tuple[str, _Send]] = OrderedDict()
        self._ssl: dict[bool, ssl.SSLContext] = {}

    def close(self) -> None:
        self.jobs.shutdown()

    # Starting a send

    def start_saved(
        self,
        reference: str,
        environment: str | None,
        actor: Actor,
        declared: frozenset[str] = frozenset(),
        variables: Mapping[str, str] | None = None,
    ) -> str:
        """Check a saved request and start sending it. Returns the send's id."""
        loaded = self.store.load(reference)
        planned = self.plan_saved(loaded, environment, variables)
        return self._start(
            planned,
            actor,
            declared,
            collection=loaded.located.collection,
            environment=environment,
            request_path=loaded.located.path,
            request_id=loaded.request.id,
        )

    def start_adhoc(
        self,
        request: RequestDef,
        collection: str | None,
        environment: str | None,
        actor: Actor,
        declared: frozenset[str] = frozenset(),
    ) -> str:
        """Check a request that isn't saved and start sending it."""
        planned = self.plan_adhoc(request, collection, environment)
        return self._start(
            planned,
            actor,
            declared,
            collection=collection,
            environment=environment,
            request_path=None,
            request_id=None,
        )

    def plan_saved(
        self,
        loaded: Loaded,
        environment: str | None,
        variables: Mapping[str, str] | None = None,
    ) -> Plan:
        env = self._environment(loaded.located.collection, environment)
        scope = scope_for(loaded.request, loaded.folders, loaded.collection, env, variables)
        return plan(
            loaded.request,
            scope,
            effective_auth(loaded.request, loaded.folders, loaded.collection),
            effective_settings(loaded.request, loaded.folders, loaded.collection),
            self.workspace,
            self.settings,
            loaded.located.collection,
        )

    def plan_adhoc(
        self, request: RequestDef, collection: str | None, environment: str | None
    ) -> Plan:
        if environment is not None and collection is None:
            raise StelleError(
                "environment_not_found",
                "An environment belongs to a collection. Name the collection too, or leave "
                "the environment out.",
            )
        collection_file = self.store.collection(collection) if collection else None
        env = self._environment(collection, environment) if collection else None
        scope = scope_for(request, (), collection_file, env)
        return plan(
            request,
            scope,
            effective_auth(request, (), collection_file),
            effective_settings(request, (), collection_file),
            self.workspace,
            self.settings,
            collection,
        )

    def _environment(
        self, collection: str | None, environment: str | None
    ) -> tuple[str, Mapping[str, str]] | None:
        if collection is None or environment is None:
            return None
        return environment, self.store.environment(collection, environment).variables

    def _start(
        self,
        planned: Plan,
        actor: Actor,
        declared: frozenset[str],
        *,
        collection: str | None,
        environment: str | None,
        request_path: str | None,
        request_id: str | None,
    ) -> str:
        used = planned.all_secrets
        undeclared = sorted(used - declared)
        if actor.kind == "mcp" and undeclared:
            # Naming the secrets in the call is what makes the dispatcher ask the user,
            # whatever is allowed for the session. A call that left one out got here
            # without that approval, so it stops.
            listed = ", ".join(f'"{SECRET_REF_PREFIX}{name}"' for name in sorted(used))
            raise StelleError(
                "secret_not_declared",
                f"This request sends {_references(undeclared)}. Call again with uses set to "
                f"[{listed}]. The user is then asked to approve it. Nothing was sent.",
            )
        prepared, fresh = self._prepare(planned, actor)
        renew: Callable[[], Prepared] | None = None
        if planned.auth.oauth is not None and not fresh:
            # The stored token may have been revoked. One new token, one more try.
            def renew_token() -> Prepared:
                return self._prepare(planned, actor, force_token=True)[0]

            renew = renew_token

        send = _Send(
            id="send_" + random.token_hex(6),
            actor=str(actor),
            prepared=prepared,
            plan=planned,
            collection=collection,
            environment=environment,
            request_path=request_path,
            request_id=request_id,
            renew=renew,
        )
        job = self.jobs.submit("send", lambda handle: self._run(handle, send))
        with self._lock:
            self._sends[send.id] = (job.id, send)
            while len(self._sends) > 500:
                self._sends.popitem(last=False)
        return send.id

    def _prepare(
        self, planned: Plan, actor: Actor, *, force_token: bool = False
    ) -> tuple[Prepared, bool]:
        """Resolve the secrets, get an OAuth token when there is one, build the request and
        check where everything goes. Returns the request and whether its token is new."""
        values = {
            name: self.secrets.resolve(f"{SECRET_REF_PREFIX}{name}")
            for name in planned.all_secrets
            if planned.auth.oauth is None or name != token_name(planned.auth.oauth)
        }
        fresh = False
        oauth = planned.auth.oauth
        if oauth is not None:
            api_host = prepare(planned, {**values, token_name(oauth): "-"}).url.host
            settings = planned.settings
            fetched = self.oauth.ensure(
                oauth,
                values,
                settings.timeout_seconds,
                settings.verify_tls,
                actor,
                api_host,
                force=force_token,
            )
            values[fetched.name] = fetched.value
            fresh = fetched.fresh
        prepared = prepare(planned, values)
        for name, form in prepared.derived:
            self.secrets.remember(name, form)
        self.hosts.check(planned.secrets, prepared.url.host)
        if _port(prepared.url) in self.own_ports() and _local_name(prepared.url.host):
            raise _own_server(prepared.masked_url)
        return prepared, fresh

    # OAuth 2.0 sign-ins and tokens

    def start_login(
        self, reference: str, environment: str | None, actor: Actor, redirect_uri: str
    ) -> LoginStarted:
        """Start a browser sign-in for a saved request's OAuth 2.0 auth. UI and CLI only."""
        if not actor.is_user:
            # Checked before anything is read, as well as in OAuthLogins.start.
            raise StelleError(
                "approval_not_allowed",
                "MCP clients can't start a browser sign-in. Ask the user to run "
                "`stelle api auth login <collection>/<path>`.",
            )
        planned = self.plan_saved(self.store.load(reference), environment)
        oauth = planned.auth.oauth
        if oauth is None:
            raise StelleError(
                "invalid_auth",
                f"{reference} doesn't use OAuth 2.0, so there's nothing to sign in to.",
            )
        values = {
            name: self.secrets.resolve(f"{SECRET_REF_PREFIX}{name}") for name in oauth.secrets
        }
        api_host = prepare(planned, {**values, token_name(oauth): "-"}).url.host
        return self.logins.start(
            oauth,
            values,
            actor=actor,
            redirect_uri=redirect_uri,
            api_host=api_host,
            timeout=planned.settings.timeout_seconds,
            verify=planned.settings.verify_tls,
        )

    def fetch_token(self, reference: str, environment: str | None, actor: Actor) -> TokenStatus:
        """Get a new client credentials token for a saved request now, instead of on the
        next send. UI and CLI only. Returns its status, never the token."""
        if not actor.is_user:
            raise StelleError(
                "approval_not_allowed",
                "MCP clients can't fetch a token on their own. A send gets one when it needs it.",
            )
        planned = self.plan_saved(self.store.load(reference), environment)
        oauth = planned.auth.oauth
        if oauth is None or oauth.grant != "client_credentials":
            raise StelleError(
                "invalid_auth",
                f"{reference} doesn't use the OAuth 2.0 client credentials grant. For a sign-in "
                "grant, sign in instead.",
            )
        values = {
            name: self.secrets.resolve(f"{SECRET_REF_PREFIX}{name}") for name in oauth.secrets
        }
        api_host = prepare(planned, {**values, token_name(oauth): "-"}).url.host
        settings = planned.settings
        self.oauth.ensure(
            oauth,
            values,
            settings.timeout_seconds,
            settings.verify_tls,
            actor,
            api_host,
            force=True,
        )
        return self.oauth.status(token_name(oauth))

    def token_status(self, reference: str, environment: str | None) -> TokenStatus:
        """Whether a saved request's OAuth 2.0 token is set and when it expires."""
        planned = self.plan_saved(self.store.load(reference), environment)
        if planned.auth.oauth is None:
            raise StelleError(
                "invalid_auth", f"{reference} doesn't use OAuth 2.0, so it has no token."
            )
        return self.oauth.status(token_name(planned.auth.oauth))

    # Following a send

    def wait(self, send_id: str, timeout: float | None) -> SendState:
        """Wait up to `timeout` seconds for the send and say where it stands."""
        with self._lock:
            known = self._sends.get(send_id)
        if known is None:
            return self._from_history(send_id)
        job = self.jobs.wait(known[0], timeout)
        if job.status == JobStatus.DONE and isinstance(job.result, HistoryEntry):
            return SendState(send_id, "done", job.elapsed, entry=job.result)
        if job.status in (JobStatus.QUEUED, JobStatus.RUNNING):
            return SendState(send_id, "running", job.elapsed)
        state = self._recorded(send_id)
        if state is not None:
            return state
        if job.status == JobStatus.CANCELLED:
            return SendState(send_id, "cancelled", job.elapsed)
        return SendState(send_id, "failed", job.elapsed, error=job.error)

    def cancel(self, send_id: str) -> SendState:
        """Stop a send. It ends up in the history as cancelled."""
        with self._lock:
            known = self._sends.get(send_id)
        if known is None:
            return self._from_history(send_id)
        job_id, send = known
        self.jobs.cancel(job_id)
        job = self.jobs.wait(job_id, 2.0)
        if job.status == JobStatus.CANCELLED and self._recorded(send_id) is None:
            # It was still queued, so the job never ran and recorded nothing.
            self._record(send, _Progress(), "cancelled", None)
        return self.wait(send_id, 0)

    def _from_history(self, send_id: str) -> SendState:
        entry = self.history.get(send_id)
        elapsed = (entry.timing.total_ms / 1000) if entry.timing else 0.0
        return SendState(send_id, entry.outcome, elapsed, entry=entry, error=entry.error)

    def _recorded(self, send_id: str) -> SendState | None:
        try:
            return self._from_history(send_id)
        except StelleError:
            return None

    # The job

    def _run(self, handle: JobHandle, send: _Send) -> HistoryEntry:
        loop = asyncio.new_event_loop()
        task = loop.create_task(self._send(send))

        def stop() -> None:
            with contextlib.suppress(RuntimeError):  # the loop has already closed
                loop.call_soon_threadsafe(task.cancel)

        handle.on_cancel(stop)
        try:
            return loop.run_until_complete(task)
        except asyncio.CancelledError:
            raise JobCancelled from None
        finally:
            with contextlib.suppress(Exception):
                loop.run_until_complete(loop.shutdown_asyncgens())
            loop.close()

    async def _send(self, send: _Send) -> HistoryEntry:
        progress = _Progress()
        try:
            # The task's own context, so only its log records are dropped.
            with quiet():
                return await self._exchange(send, progress)
        except asyncio.CancelledError:
            self._record(send, progress, "cancelled", None)
            raise
        except StelleError as exc:
            error = exc
        except httpx.TimeoutException as exc:
            seconds = send.plan.settings.timeout_seconds
            error = StelleError(
                "request_timed_out",
                f"{_host_of(send)} didn't answer within {seconds:g} seconds "
                f"({type(exc).__name__}). Check the address, or raise the request's timeout.",
            )
        except httpx.TooManyRedirects:
            error = _too_many_redirects(send)
        except (httpx.HTTPError, httpx.InvalidURL, httpx.StreamError, OSError, ssl.SSLError) as exc:
            error = StelleError("request_failed", _failure(send, exc))
        except Exception as exc:
            # Never let a traceback out of here: it can hold the request's secrets.
            log.error("send %s failed with %s", send.id, type(exc).__name__)
            error = StelleError(
                "request_failed",
                f"The request to {_host_of(send)} failed inside Stelle ({type(exc).__name__}). "
                "Try again, and report it if it keeps happening.",
            )
        message = self.redactor.redact_text(error.message)
        scrubbed = StelleError(error.code, f"{message} It's in the history as {send.id}.")
        self._record(send, progress, "failed", scrubbed.info())
        raise scrubbed from None

    async def _exchange(self, send: _Send, progress: _Progress) -> HistoryEntry:
        prepared, settings = send.prepared, send.plan.settings
        jar = (
            self.cookies.load(send.collection, send.environment) if send.collection else CookieJar()
        )
        if not settings.verify_tls and prepared.url.scheme == "https":
            progress.warnings.append(
                "TLS verification is off for this request, so the server's certificate "
                "wasn't checked."
            )
        if (
            prepared.secrets
            and prepared.url.scheme == "http"
            and not _local_name(prepared.url.host)
        ):
            progress.warnings.append(
                "This request sent a secret over plain HTTP, where anyone on the network "
                "path can read it."
            )

        method, url = prepared.method, prepared.url
        headers = list(prepared.headers)
        body: Prepared | None = prepared
        digest = prepared.digest
        aws = prepared.aws
        retried = False
        connect_ms: float | None = None
        tls_ms: float | None = None
        async with httpx.AsyncClient(
            http2=settings.http2,
            verify=self._ssl_context(settings.verify_tls),
            timeout=httpx.Timeout(settings.timeout_seconds),
            follow_redirects=False,
            cookies=jar,
            trust_env=TRUST_ENV,
            headers={"User-Agent": USER_AGENT},
        ) as client:
            while True:
                await self._refuse_own_server(url)
                trace = _Trace()
                files: list[IO[bytes]] = []
                request = self._build(client, method, url, headers, body, trace, files, aws)
                if aws is not None:
                    send.signatures.append(_signature_of(request))
                hop_started = time.perf_counter()
                if progress.request is None:
                    # The clock starts when the first request goes out, not while the
                    # client is being set up.
                    progress.request = request
                    progress.started = hop_started
                try:
                    auth = httpx.DigestAuth(*digest) if digest else None
                    response = await client.send(request, stream=True, auth=auth)
                except BaseException:
                    _close(files)
                    raise
                try:
                    headers_at = time.perf_counter()
                    # A hop that reuses the connection has no connect of its own, so these
                    # stay as the last connection opened.
                    connect_ms = trace.span("connection.connect_tcp") or connect_ms
                    tls_ms = trace.span("connection.start_tls") or tls_ms
                    following = response.next_request if settings.follow_redirects else None
                    if response.status_code == 401 and send.renew is not None and not retried:
                        # A stored token the API refused. Get a new one and try once more.
                        # A token this send just got isn't retried, so this can't loop.
                        retried = True
                        try:
                            renewed = await asyncio.to_thread(send.renew)
                        except StelleError as exc:
                            progress.warnings.append(
                                "The server refused the OAuth token, and getting a new one "
                                f"failed: {self.redactor.redact_text(exc.message)}"
                            )
                        else:
                            progress.warnings.append(
                                "The server refused the stored OAuth token, so Stelle got a "
                                "new one and sent the request again."
                            )
                            send.prepared = prepared = renewed
                            method, url = prepared.method, prepared.url
                            headers, body = list(prepared.headers), prepared
                            digest, aws = prepared.digest, prepared.aws
                            progress.hops.clear()
                            continue
                    if following is None:
                        info = await self._read_body(send, response)
                        done = time.perf_counter()
                        progress.response = self._response_info(send, response, info)
                        progress.timing = Timing(
                            total_ms=(done - progress.started) * 1000,
                            ttfb_ms=(headers_at - hop_started) * 1000,
                            download_ms=(done - headers_at) * 1000,
                            connect_ms=connect_ms,
                            tls_ms=tls_ms,
                        )
                        break
                    if len(progress.hops) >= settings.max_redirects:
                        raise _too_many_redirects(send)
                    progress.hops.append(
                        Hop(
                            status=response.status_code,
                            method=method,
                            url=self._redactor(send).redact_text(str(url))
                            if progress.hops
                            else prepared.masked_url,
                            location=self._redactor(send).redact_text(
                                response.headers.get("location", "")
                            ),
                            elapsed_ms=(headers_at - hop_started) * 1000,
                        )
                    )
                    next_url = following.url
                    if next_url.scheme not in ("http", "https") or not next_url.host:
                        raise StelleError(
                            "request_failed",
                            f"{_host_of(send)} redirected to an address Stelle can't follow. "
                            "Turn off follow redirects to see the response itself.",
                        )
                    keeps_body = following.method == method and response.status_code in (307, 308)
                    crossing = not _same_origin_or_upgrade(url, next_url)
                    if crossing:
                        headers = [
                            h
                            for h in headers
                            if not h.sensitive
                            and h.name.lower()
                            not in ("authorization", "proxy-authorization", "cookie")
                        ]
                        digest = None
                        aws = None
                    if not keeps_body:
                        body = None
                        headers = [
                            h
                            for h in headers
                            if h.name.lower() not in ("content-type", "content-length")
                        ]
                    carried = set[str]()
                    for header in headers:
                        carried |= header.secrets
                    if body is not None:
                        carried |= prepared.body_secrets
                    if digest is not None or aws is not None:
                        carried |= send.plan.auth.secrets
                    # Whatever still holds a secret has to be allowed where it's going now.
                    self.hosts.check(carried, next_url.host)
                    method, url = following.method, next_url
                finally:
                    await response.aclose()
                    _close(files)
            if send.collection:
                self.cookies.save(send.collection, send.environment, client.cookies.jar)
        return self._record(send, progress, "done", None)

    def _build(
        self,
        client: httpx.AsyncClient,
        method: str,
        url: httpx.URL,
        headers: list[Header],
        body: Prepared | None,
        trace: _Trace,
        files: list[IO[bytes]],
        aws: AwsSigning | None = None,
    ) -> httpx.Request:
        # As bytes: httpx only takes ASCII in a header given as text, and the values were
        # checked to fit Latin-1, which is what a header can carry.
        pairs = [(h.name.encode("ascii"), h.value.encode("latin-1")) for h in headers]
        kwargs: dict[str, Any] = {}
        if body is not None:
            if body.content is not None:
                kwargs["content"] = body.content
            elif body.file is not None:
                kwargs["content"] = _FileBody(body.file)
                pairs.append((b"Content-Length", str(body.file.stat().st_size).encode("ascii")))
            elif body.parts:
                fields: list[tuple[str, Any]] = []
                for part in body.parts:
                    if isinstance(part, FilePart):
                        handle = part.path.open("rb")
                        files.append(handle)
                        spec: tuple[Any, ...] = (part.filename, handle)
                        if part.content_type:
                            spec = (*spec, part.content_type)
                        fields.append((part.name, spec))
                    else:
                        fields.append((part.name, (None, part.value.encode("utf-8"))))
                kwargs["files"] = fields
        request = client.build_request(
            method, url, headers=pairs, extensions={"trace": trace}, **kwargs
        )
        if aws is not None:
            _sign(request, body, aws)
        return request

    async def _read_body(self, send: _Send, response: httpx.Response) -> BodyInfo:
        """Read the body with known secrets replaced. A big one goes to the cache folder."""
        limit = self.settings.api.max_body_mb * 1024**2
        scrubber = Scrubber(self._known(send))
        kept = bytearray()
        size = 0
        spill: IO[bytes] | None = None
        spill_path = self.history.cache_file(send.id)
        content_type = response.headers.get("content-type")
        try:
            async for chunk in _chunks(response, scrubber):
                size += len(chunk)
                if spill is None:
                    kept += chunk
                    if len(kept) > limit:
                        spill = spill_path.open("wb")
                        spill.write(kept)
                        del kept[LARGE_BODY_KEEP:]
                else:
                    spill.write(chunk)
        except BaseException:
            if spill is not None:
                spill.close()
                spill_path.unlink(missing_ok=True)
            raise
        if spill is not None:
            spill.close()
        if kept:
            self.history.body_file(send.id).write_bytes(kept)
        text = is_text(content_type, bytes(kept[:4096]))
        return BodyInfo(
            size_bytes=size,
            wire_bytes=response.num_bytes_downloaded,
            content_type=content_type,
            is_text=text,
            charset=(response.charset_encoding or "utf-8") if text else None,
            stored_bytes=len(kept),
            truncated=spill is not None,
            path=spill_path.relative_to(self.workspace.root).as_posix() if spill else None,
        )

    def _known(self, send: _Send) -> dict[str, str]:
        """Values to scrub from what comes back: resolved secrets, and credentials the
        request had written out in full."""
        known = {value: REDACTED for value in send.prepared.literals}
        known.update({value: REDACTED for value in send.signatures if value})
        known.update(self.secrets.resolved())
        return known

    def _redactor(self, send: _Send) -> Redactor:
        return Redactor(lambda: self._known(send))

    def _response_info(self, send: _Send, response: httpx.Response, body: BodyInfo) -> ResponseInfo:
        redactor = self._redactor(send)
        return ResponseInfo(
            status=response.status_code,
            reason=response.reason_phrase,
            http_version=response.http_version,
            url=redactor.redact_text(str(response.url)),
            headers=[
                HeaderOut(name=name, value=redactor.redact_text(value))
                for name, value in response.headers.multi_items()
            ],
            body=body,
        )

    def _record(
        self, send: _Send, progress: _Progress, outcome: Outcome, error: ErrorInfo | None
    ) -> HistoryEntry:
        timing = progress.timing or Timing(total_ms=(time.perf_counter() - progress.started) * 1000)
        entry = HistoryEntry(
            id=send.id,
            started_at=send.started_at,
            actor=send.actor,
            outcome=outcome,
            error=error,
            collection=send.collection,
            request_path=send.request_path,
            request_id=send.request_id,
            environment=send.environment,
            request=self._sent_request(send, progress.request),
            response=progress.response if outcome == "done" else None,
            timing=timing,
            redirects=progress.hops,
            uses=[f"{SECRET_REF_PREFIX}{name}" for name in sorted(send.prepared.secrets)],
            warnings=progress.warnings,
        )
        # One more pass with everything the core has resolved, in case a secret got
        # somewhere the masked build doesn't cover.
        cleaned = self._redactor(send).redact(entry.model_dump(mode="json"))
        entry = HistoryEntry.model_validate(cleaned)
        try:
            self.history.record(entry)
        except Exception as exc:
            log.error("couldn't write send %s to the history: %s", send.id, type(exc).__name__)
        return entry

    def _sent_request(self, send: _Send, request: httpx.Request | None) -> SentRequest:
        """The first request as it went out, masked."""
        prepared = send.prepared
        masked = {
            (h.name.lower().encode("ascii"), h.value.encode("latin-1")): h.masked
            for h in prepared.headers
        }
        headers: list[HeaderOut] = []
        if request is None:
            headers = [HeaderOut(name=h.name, value=h.masked) for h in prepared.headers]
        else:
            # Matched on the bytes that went out, so a value is masked whatever its
            # characters decode to.
            for raw_name, raw_value in request.headers.raw:
                name = raw_name.decode("latin-1")
                shown = masked.get((raw_name.lower(), raw_value), raw_value.decode("latin-1"))
                if name.lower() == "authorization" and prepared.digest and send.plan.auth.secrets:
                    secret = sorted(send.plan.auth.second.secrets or send.plan.auth.secrets)[0]
                    shown = f"Digest {SECRET_REF_PREFIX}{secret}"
                elif prepared.aws is not None and name.lower() == "authorization":
                    shown = _masked_signature(shown, prepared.aws)
                elif prepared.aws is not None and name.lower() == "x-amz-security-token":
                    shown = prepared.aws.masked_session_token
                headers.append(HeaderOut(name=name, value=shown))
        return SentRequest(
            method=prepared.method,
            url=prepared.masked_url,
            headers=headers,
            body=prepared.masked_body,
        )

    # Guards

    def _ssl_context(self, verify: bool) -> ssl.SSLContext:
        with self._lock:
            context = self._ssl.get(verify)
            if context is None:
                context = httpx.create_ssl_context(verify=verify, trust_env=TRUST_ENV)
                self._ssl[verify] = context
            return context

    def _server_ports(self) -> set[int]:
        # Imported here: the server imports this package to register its actions.
        from stelle.server.runtime import running_cli, running_server

        ports: set[int] = set()
        for info in (running_server(self.workspace), running_cli(self.workspace)):
            if info is not None:
                ports.add(info.port)
        return ports

    def _refuse_own_server_now(self, url: httpx.URL) -> None:
        """`_refuse_own_server` for code that isn't async, such as an OAuth token request."""
        port = _port(url)
        if port not in self.own_ports():
            return
        if _local_name(url.host):
            raise _own_server(self.redactor.redact_text(str(url)))
        try:
            found = socket.getaddrinfo(url.host, port)
        except OSError:
            return
        if any(_loopback(str(item[4][0])) for item in found):
            raise _own_server(self.redactor.redact_text(str(url)))

    async def _refuse_own_server(self, url: httpx.URL) -> None:
        """Refuse an address that leads to Stelle's own server, by name or by lookup."""
        port = _port(url)
        if port not in self.own_ports():
            return
        if _local_name(url.host):
            raise _own_server(self.redactor.redact_text(str(url)))
        try:
            found = await asyncio.get_running_loop().getaddrinfo(url.host, port)
        except OSError:
            return  # it doesn't resolve, so the send fails on its own
        if any(_loopback(str(item[4][0])) for item in found):
            raise _own_server(self.redactor.redact_text(str(url)))


async def _chunks(response: httpx.Response, scrubber: Scrubber) -> AsyncIterator[bytes]:
    async for chunk in response.aiter_bytes(CHUNK):
        cleaned = scrubber.feed(chunk)
        if cleaned:
            yield cleaned
    rest = scrubber.flush()
    if rest:
        yield rest


def _sign(request: httpx.Request, body: Prepared | None, aws: AwsSigning) -> None:
    """Sign the request as it's about to go out, and add the signature's headers."""
    if body is None or (body.content is None and body.file is None and not body.parts):
        payload = sigv4.EMPTY_SHA256
    elif body.content is not None:
        payload = hashlib.sha256(body.content).hexdigest()
    elif body.file is not None:
        digest = hashlib.sha256()
        with body.file.open("rb") as fh:
            while chunk := fh.read(CHUNK):
                digest.update(chunk)
        payload = digest.hexdigest()
    else:
        # A multipart body is only known once httpx has built it, so read it here.
        payload = hashlib.sha256(request.read()).hexdigest()
    path, query = sigv4.split_target(request.url.raw_path.decode("ascii"))
    signed = sigv4.sign(
        method=request.method,
        host=request.headers["host"],
        path=path,
        query=query,
        headers=[(k, v) for k, v in request.headers.multi_items() if k.lower() != "host"],
        payload_hash=payload,
        credentials=aws.credentials,
        region=aws.region,
        service=aws.service,
    )
    for name, value in signed.headers:
        request.headers[name] = value


_CREDENTIAL = re.compile(r"Credential=[^/,\s]*/")
_SIGNATURE = re.compile(r"Signature=[0-9a-f]+")


def _signature_of(request: httpx.Request) -> str:
    match = _SIGNATURE.search(request.headers.get("authorization", ""))
    return match.group(0).removeprefix("Signature=") if match else ""


def _masked_signature(value: str, aws: AwsSigning) -> str:
    """A SigV4 Authorization header with the access key masked and the signature hidden.

    The signature isn't a secret, but anyone holding it can replay the request for a
    few minutes."""
    value = _CREDENTIAL.sub(lambda _: f"Credential={aws.masked_access_key}/", value)
    return _SIGNATURE.sub(f"Signature={REDACTED}", value)


def _close(files: list[IO[bytes]]) -> None:
    for handle in files:
        with contextlib.suppress(OSError):
            handle.close()
    files.clear()


def _local_name(host: str) -> bool:
    name = normalise_host(host)
    return name == "localhost" or name.endswith(".localhost") or _loopback(name)


def _references(names: list[str]) -> str:
    return ", ".join(f"{SECRET_REF_PREFIX}{name}" for name in names)


def _host_of(send: _Send) -> str:
    url = send.prepared.url
    return f"{url.host}:{url.port}" if url.port else url.host


def _own_server(masked_url: str) -> StelleError:
    return StelleError(
        "own_server_refused",
        f"{masked_url[:200]} is Stelle's own server. Stelle doesn't send requests to itself. "
        "Nothing was sent.",
    )


def _too_many_redirects(send: _Send) -> StelleError:
    limit = send.plan.settings.max_redirects
    return StelleError(
        "too_many_redirects",
        f"{_host_of(send)} redirected more than {limit} times. Raise the request's "
        "max_redirects, or turn off follow redirects to see where it points.",
    )


_REASONS: dict[type[Exception], str] = {
    httpx.ConnectError: "couldn't be reached",
    httpx.ConnectTimeout: "didn't accept the connection in time",
    httpx.ReadError: "closed the connection before answering in full",
    httpx.WriteError: "closed the connection while the request was being sent",
    httpx.RemoteProtocolError: "sent something that isn't valid HTTP",
    httpx.DecodingError: "sent a body that doesn't match its Content-Encoding",
    httpx.ProxyError: "couldn't be reached through the proxy",
    httpx.UnsupportedProtocol: "uses a protocol Stelle doesn't send",
}


def _failure(send: _Send, exc: Exception) -> str:
    reason = _REASONS.get(type(exc), "couldn't be reached")
    cause: BaseException | None = exc
    while cause is not None:
        if isinstance(cause, ssl.SSLCertVerificationError):
            return (
                f"{_host_of(send)}'s certificate couldn't be verified "
                f"({cause.verify_message}). If you trust the server, turn off verify_tls "
                "for this request."
            )
        if isinstance(cause, ssl.SSLError):
            reason = "couldn't complete the TLS handshake"
            break
        cause = cause.__cause__ or cause.__context__
    return f"{_host_of(send)} {reason} ({type(exc).__name__}). Check the address and try again."


# Engines per workspace

_engines: dict[Path, ApiEngine] = {}
_engines_lock = threading.Lock()


def engine_for(ctx: ActionContext) -> ApiEngine:
    """The engine for the action's workspace, created on first use."""
    return engine_of(ctx.workspace, ctx.settings, ctx.secrets)


def engine_of(workspace: Workspace, settings: Settings, secrets: Secrets) -> ApiEngine:
    with _engines_lock:
        engine = _engines.get(workspace.root)
        if engine is None:
            engine = ApiEngine(workspace, settings, secrets)
            _engines[workspace.root] = engine
        return engine


def close_engine(workspace: Workspace) -> None:
    with _engines_lock:
        engine = _engines.pop(workspace.root, None)
    if engine is not None:
        engine.close()


def close_all() -> None:
    with _engines_lock:
        engines = list(_engines.values())
        _engines.clear()
    for engine in engines:
        engine.close()
