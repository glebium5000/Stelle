"""The API client's actions, registered with the core action registry.

Each function's docstring says when to use the action and what it returns;
the MCP layer shows it to the model as the tool description.
"""

import base64
import contextlib
import hashlib
import json

from pydantic import JsonValue

from stelle.api import literals
from stelle.api.engine import ApiEngine, SendState, engine_for
from stelle.api.models import RequestFile
from stelle.api.request import SENSITIVE_HEADERS
from stelle.api.results import HeaderOut, HistoryEntry, SentRequest
from stelle.api.schema import (
    MCP_MAX_CHARS,
    MCP_MAX_ITEMS,
    USER_MAX_BINARY,
    USER_MAX_CHARS,
    EnvironmentOut,
    GetResponseIn,
    HistoryIn,
    HistoryOut,
    ListCollectionsIn,
    ListCollectionsOut,
    ListEnvironmentsIn,
    ListEnvironmentsOut,
    ReadRequestIn,
    ReadRequestOut,
    ResponseOut,
    SaveRequestIn,
    SaveRequestOut,
    SendIn,
    SendOut,
    SendRefIn,
    SendSavedIn,
)
from stelle.api.store import Loaded
from stelle.core.actions import ActionContext, AuditResult, action
from stelle.core.errors import StelleError
from stelle.core.redact import REDACTED, SECRET_REF_PREFIX

MAX_PARSED_JSON = 4 * 1024**2
"""Bodies up to this size are parsed to cut long arrays for MCP clients."""


def _mcp(ctx: ActionContext) -> bool:
    return ctx.actor.kind == "mcp"


def _headers(headers: list[HeaderOut], mcp: bool) -> list[HeaderOut]:
    if not mcp:
        return headers
    return [
        HeaderOut(name=h.name, value=REDACTED if h.name.lower() in SENSITIVE_HEADERS else h.value)
        for h in headers
    ]


def _cut_arrays(value: JsonValue) -> tuple[JsonValue, int]:
    """`value` with every array cut to its first 200 items, and how many arrays were cut."""
    if isinstance(value, list):
        cut = 1 if len(value) > MCP_MAX_ITEMS else 0
        items: list[JsonValue] = []
        for item in value[:MCP_MAX_ITEMS]:
            child, more = _cut_arrays(item)
            items.append(child)
            cut += more
        return items, cut
    if isinstance(value, dict):
        out: dict[str, JsonValue] = {}
        cut = 0
        for key, item in value.items():
            out[key], more = _cut_arrays(item)
            cut += more
        return out, cut
    return value, 0


def response_out(
    engine: ApiEngine, entry: HistoryEntry, *, mcp: bool, offset: int = 0, raw: bool = False
) -> ResponseOut | None:
    """A stored response shaped for the caller: capped, and for MCP with sensitive headers
    redacted and no binary."""
    response = entry.response
    if response is None:
        return None
    body = response.body
    out = ResponseOut(
        status=response.status,
        reason=response.reason,
        http_version=response.http_version,
        url=response.url,
        headers=_headers(response.headers, mcp),
        size_bytes=body.size_bytes,
        content_type=body.content_type,
        body_path=body.path,
    )
    notes: list[str] = []
    if body.truncated:
        notes.append(
            f"The body is {body.size_bytes:,} bytes, too big to keep in the history. This is "
            f"its first {body.stored_bytes:,} bytes; all of it is in {body.path}."
        )
    stored = engine.history.read_body(entry.id)
    if not stored:
        out.body_note = " ".join(notes) or None
        return out
    if not body.is_text:
        if mcp:
            notes.append(
                f"The body is {body.size_bytes:,} bytes of {body.content_type or 'binary data'} "
                "and isn't shown. The user can open it in Stelle."
            )
        else:
            out.body_base64 = base64.b64encode(stored[:USER_MAX_BINARY]).decode("ascii")
            if len(stored) > USER_MAX_BINARY:
                notes.append(f"Only the first {USER_MAX_BINARY:,} bytes are included.")
        out.body_note = " ".join(notes) or None
        return out

    text = stored.decode(body.charset or "utf-8", errors="replace")
    limit = MCP_MAX_CHARS if mcp else USER_MAX_CHARS
    is_json = "json" in (body.content_type or "").lower()
    if mcp and is_json and not raw and offset == 0 and len(stored) <= MAX_PARSED_JSON:
        try:
            parsed, cut = _cut_arrays(json.loads(text))
        except ValueError:
            cut = 0
        else:
            if cut:
                text = json.dumps(parsed, ensure_ascii=False)
                notes.append(
                    f"{cut} array{'s were' if cut > 1 else ' was'} cut to the first "
                    f"{MCP_MAX_ITEMS} items. Call api_get_response with send_id {entry.id} "
                    "and raw set to true to read the body as it is."
                )
    page = text[offset : offset + limit]
    out.body_text = page
    if offset + limit < len(text):
        notes.append(
            f"This is characters {offset:,} to {offset + len(page):,} of {len(text):,}. Call "
            f"api_get_response with send_id {entry.id}, raw set to true and offset "
            f"{offset + len(page)} to read on."
        )
    out.body_note = " ".join(notes) or None
    return out


def _request_out(request: SentRequest, mcp: bool) -> SentRequest:
    return request.model_copy(update={"headers": _headers(request.headers, mcp)})


def send_out(engine: ApiEngine, state: SendState, *, mcp: bool) -> SendOut:
    out = SendOut(status=state.status, send_id=state.send_id, elapsed_seconds=state.elapsed_seconds)
    entry = state.entry
    if state.status == "running":
        out.note = (
            f"The request is still running. Call api_send_status with send_id {state.send_id} "
            "to check on it, or api_cancel_send to stop it."
        )
    if entry is None:
        out.error = state.error
        return out
    out.request = _request_out(entry.request, mcp)
    out.response = response_out(engine, entry, mcp=mcp)
    out.timing = entry.timing
    out.redirects = entry.redirects
    out.uses = entry.uses
    out.warnings = entry.warnings
    out.error = entry.error
    return out


def _finished(engine: ApiEngine, send_id: str, wait_seconds: float, *, mcp: bool) -> SendOut:
    state = engine.wait(send_id, wait_seconds)
    if state.status == "failed" and state.error is not None:
        # A send that fails raises, like a query that fails. It's in the history either way.
        raise StelleError(state.error.code, state.error.message)  # pyright: ignore[reportArgumentType]
    return send_out(engine, state, mcp=mcp)


def _send_audit(out: SendOut) -> AuditResult:
    summary: dict[str, str | int | float | bool | None] = {
        "status": out.status,
        "send_id": out.send_id,
    }
    if out.request is not None:
        summary["method"] = out.request.method
        summary["url"] = out.request.url
    if out.response is not None:
        summary["http_status"] = out.response.status
        summary["size_bytes"] = out.response.size_bytes
    if out.timing is not None:
        summary["total_ms"] = round(out.timing.total_ms, 1)
    return AuditResult(summary=summary)


# Reading


@action(
    "api_list_collections",
    action_class="read",
    input=ListCollectionsIn,
    output=ListCollectionsOut,
    summary=lambda a: "List API collections",
    audit=lambda a, out: AuditResult(summary={"collections": len(out.collections)}),
)
def api_list_collections(ctx: ActionContext, args: ListCollectionsIn) -> ListCollectionsOut:
    """List the API collections in the workspace with their folders, requests and environments.
    Use it first, to see which requests exist; it's read-only. Each request comes with its path
    (<collection>/<folders>/<name>), its id, its method and its URL as written, variables not
    filled in. Pass the path or the id to api_read_request and api_send_saved.
    """
    return ListCollectionsOut(collections=engine_for(ctx).store.infos())


@action(
    "api_read_request",
    action_class="read",
    input=ReadRequestIn,
    output=ReadRequestOut,
    summary=lambda a: f"Read request {a.request}",
    audit=lambda a, out: AuditResult(summary={"path": out.path, "uses": len(out.uses)}),
)
def api_read_request(ctx: ActionContext, args: ReadRequestIn) -> ReadRequestOut:
    """Read one saved request: method, URL, query, headers, body, auth, variables and settings,
    as its file has them. Read-only. {{variables}} and {{secret:name}} references come as
    written; a password, token or key written out in full comes as [redacted], and
    `written_out` lists where those are. Sending back [redacted] in api_save_request
    keeps the file's value. Also returns `uses`, the secrets that sending it with the given
    environment would send, counting auth, OAuth tokens and variables it inherits; pass that
    list to api_send_saved.
    """
    engine = engine_for(ctx)
    loaded = engine.store.load(args.request)
    out = read_request_out(loaded, mcp=_mcp(ctx))
    try:
        planned = engine.plan_saved(loaded, args.environment)
    except StelleError as exc:
        out.problem = exc.message
    else:
        out.uses = [f"{SECRET_REF_PREFIX}{name}" for name in sorted(planned.all_secrets)]
    return out


@action(
    "api_list_environments",
    action_class="read",
    input=ListEnvironmentsIn,
    output=ListEnvironmentsOut,
    summary=lambda a: f"List environments of {a.collection}",
    audit=lambda a, out: AuditResult(summary={"environments": len(out.environments)}),
)
def api_list_environments(ctx: ActionContext, args: ListEnvironmentsIn) -> ListEnvironmentsOut:
    """List a collection's environments and the variables each one sets. Read-only. Use it to
    pick the `environment` for api_send_saved. Values come as the file has them, so a secret
    shows as its {{secret:name}} reference and its value is never returned. A variable
    named like a credential, such as `api_token`, whose value is written out comes as
    [redacted].
    """
    store = engine_for(ctx).store
    environments: list[EnvironmentOut] = []
    for name in store.environment_names(args.collection):
        try:
            env = store.environment(args.collection, name)
        except StelleError as exc:
            environments.append(EnvironmentOut(name=name, title=name, error=exc.message))
        else:
            environments.append(
                EnvironmentOut(name=name, title=env.name or name, variables=env.variables)
            )
    return ListEnvironmentsOut(collection=args.collection, environments=environments)


@action(
    "api_history",
    action_class="read",
    input=HistoryIn,
    output=HistoryOut,
    summary=lambda a: "Search the send history",
    audit=lambda a, out: AuditResult(summary={"total": out.total, "returned": len(out.sends)}),
)
def api_history(ctx: ActionContext, args: HistoryIn) -> HistoryOut:
    """Search the requests that were sent, newest first: by text in the URL, method, HTTP status
    and date. Read-only. Returns each send's id, method, URL with secrets as references,
    status, duration, size and who sent it. Read a response with api_get_response.
    """
    total, sends = engine_for(ctx).history.search(
        url=args.url,
        method=args.method,
        status=args.status,
        since=args.since,
        until=args.until,
        limit=args.limit,
        offset=args.offset,
    )
    return HistoryOut(total=total, sends=sends)


@action(
    "api_get_response",
    action_class="read",
    input=GetResponseIn,
    output=SendOut,
    summary=lambda a: f"Read the response of {a.send_id}",
    audit=lambda a, out: _send_audit(out),
)
def api_get_response(ctx: ActionContext, args: GetResponseIn) -> SendOut:
    """Read a stored send by its id: the request as sent, the response's status, headers and
    body, and the timing. Read-only. The body comes 20,000 characters at a time, with JSON
    arrays cut to 200 items; the note says how to read on with `offset` and `raw`. The values
    of Authorization, Cookie, Set-Cookie and Proxy-Authorization headers are redacted, and
    binary bodies aren't included.
    """
    engine = engine_for(ctx)
    entry = engine.history.get(args.send_id)
    state = SendState(args.send_id, entry.outcome, entry=entry, error=entry.error)
    out = send_out(engine, state, mcp=_mcp(ctx))
    out.response = response_out(engine, entry, mcp=_mcp(ctx), offset=args.offset, raw=args.raw)
    if entry.timing is not None:
        out.elapsed_seconds = entry.timing.total_ms / 1000
    return out


@action(
    "api_send_status",
    action_class="read",
    input=SendRefIn,
    output=SendOut,
    summary=lambda a: f"Check send {a.send_id}",
    audit=lambda a, out: _send_audit(out),
)
def api_send_status(ctx: ActionContext, args: SendRefIn) -> SendOut:
    """Check on a send that api_send or api_send_saved returned as "running". Read-only.
    Returns its status, and once it's done the same result the send would have returned.
    """
    engine = engine_for(ctx)
    return send_out(engine, engine.wait(args.send_id, 0), mcp=_mcp(ctx))


@action(
    "api_cancel_send",
    action_class="read",
    input=SendRefIn,
    output=SendOut,
    summary=lambda a: f"Cancel send {a.send_id}",
    audit=lambda a, out: _send_audit(out),
)
def api_cancel_send(ctx: ActionContext, args: SendRefIn) -> SendOut:
    """Stop a send that is still running. Needs no approval, since it only stops work. The
    send is kept in the history as cancelled. Returns its status.
    """
    engine = engine_for(ctx)
    return send_out(engine, engine.cancel(args.send_id), mcp=_mcp(ctx))


# Sending


def _uses(values: list[str]) -> str:
    return f" with {', '.join(values)}" if values else ""


@action(
    "api_send_saved",
    action_class="network",
    input=SendSavedIn,
    output=SendOut,
    summary=lambda a: (
        f"Send {a.request}" + (f" in {a.environment}" if a.environment else "") + _uses(a.uses)
    ),
    audit=lambda a, out: _send_audit(out),
)
def api_send_saved(ctx: ActionContext, args: SendSavedIn) -> SendOut:
    """Send a saved request, by path or id, with an environment if the collection has them.
    This makes a real HTTP call. If the request sends secrets, list them in `uses`
    (api_read_request gives the list): the user is then asked every time, even when network
    actions are allowed, and a call that leaves one out is refused with secret_not_declared.
    Each secret only goes to the hosts the user listed for it; any other host is refused with
    secret_host_not_allowed and nothing is sent. Returns the status, headers, timing and the
    body, cut to 20,000 characters and 200 array items, with a send_id for api_get_response.
    A request still running after wait_seconds returns status "running".
    With OAuth 2.0 auth, `uses` holds the token's own name (secret:oauth-...) as well as
    the client secret. Stelle gets and refreshes the token itself, but only the user can
    sign in through the browser: when that's needed the send fails with
    oauth_login_required, and the user runs `stelle api auth login <collection>/<path>`.
    AWS SigV4 requests are signed just before they go out; list the key secrets in `uses`.
    """
    engine = engine_for(ctx)
    declared = frozenset(u.removeprefix(SECRET_REF_PREFIX) for u in args.uses)
    send_id = engine.start_saved(args.request, args.environment, ctx.actor, declared)
    return _finished(engine, send_id, args.wait_seconds, mcp=_mcp(ctx))


@action(
    "api_send",
    action_class="network",
    input=SendIn,
    output=SendOut,
    summary=lambda a: f"Send {a.request.method} {a.request.url[:120]}" + _uses(a.uses),
    audit=lambda a, out: _send_audit(out),
)
def api_send(ctx: ActionContext, args: SendIn) -> SendOut:
    """Send a request that isn't saved: give the method, URL, query, headers, body and auth.
    This makes a real HTTP call. Name a `collection`, and an `environment`, to use its base
    URL, variables, auth and cookies. Refer to a secret as {{secret:name}} inside a value, or
    secret:name as a whole value; never pass the secret itself. A request that sends a secret
    always asks the user, and secrets that come from the collection or environment have to
    be listed in `uses`. Each secret only goes to the hosts the user listed for it. Returns
    what api_send_saved returns.
    """
    engine = engine_for(ctx)
    declared = frozenset(u.removeprefix(SECRET_REF_PREFIX) for u in args.uses)
    send_id = engine.start_adhoc(
        args.request, args.collection, args.environment, ctx.actor, declared
    )
    return _finished(engine, send_id, args.wait_seconds, mcp=_mcp(ctx))


# Saving


@action(
    "api_request_diff",
    action_class="read",
    input=SaveRequestIn,
    output=SaveRequestOut,
    summary=lambda a: f"Preview saving {a.request}",
    audit=lambda a, out: AuditResult(summary={"path": out.path, "changed": out.changed}),
)
def api_request_diff(ctx: ActionContext, args: SaveRequestIn) -> SaveRequestOut:
    """Show what api_save_request would change, as a unified diff against the file as it is
    now. Read-only: it writes nothing. The approvals screen uses it to show a pending save.
    """
    engine = engine_for(ctx)
    saved = engine.store.preview(args.request, args.definition)
    return SaveRequestOut(
        **saved.model_dump(exclude={"diff"}),
        diff=literals.scrub(saved.diff, _hidden_values(ctx, engine, args)),
    )


@action(
    "api_save_request",
    action_class="write",
    input=SaveRequestIn,
    output=SaveRequestOut,
    summary=lambda a: f"Save request {a.request}: {a.definition.method} {a.definition.url[:100]}",
    audit=lambda a, out: AuditResult(
        summary={"path": out.path, "created": out.created, "changed": out.changed},
        hashes={out.path: out.sha256} if out.sha256 else {},
    ),
)
def api_save_request(ctx: ActionContext, args: SaveRequestIn) -> SaveRequestOut:
    """Create a request file or change one. `request` is where it goes, as
    <collection>/<path>, or the id of an existing request; `definition` is the whole request,
    so read it first and send back everything you want to keep. The user sees the change as a
    diff before approving. Only that one file is written, comments and untouched lines stay
    as they are, and an existing request keeps its id. Refer to secrets as secret:<name> or
    {{secret:name}}; never write a secret's value into a request. Returns the path, the id
    and the diff.
    """
    engine = engine_for(ctx)
    hide = _hidden_values(ctx, engine, args)
    saved = engine.store.save(args.request, args.definition)
    file = engine.store.locate(saved.path).file
    digest = hashlib.sha256(file.read_bytes()).hexdigest()
    diff = literals.scrub(saved.diff, hide)
    return SaveRequestOut(**saved.model_dump(exclude={"diff"}), diff=diff, sha256=digest)


# Credentials written out in request files (STL-12)


def read_request_out(loaded: Loaded, *, mcp: bool) -> ReadRequestOut:
    """A request as its file has it. For MCP clients, credentials written out in full are
    `[redacted]`, found by where they sit."""
    definition = loaded.request.definition()
    found = literals.find(definition)
    if mcp and found:
        shown = literals.hidden(definition)
        request = RequestFile(id=loaded.request.id, **shown.model_dump())
    else:
        request = loaded.request
    return ReadRequestOut(path=loaded.located.path, request=request, written_out=found)


def _hidden_values(ctx: ActionContext, engine: ApiEngine, args: SaveRequestIn) -> list[str]:
    """Credentials written out in a request file, as it is and as a save would leave it,
    to hide from a diff shown to MCP clients. Lines a save doesn't change are hidden too."""
    if not _mcp(ctx):
        return []
    values = literals.literal_values(args.definition)
    with contextlib.suppress(StelleError):
        values += literals.literal_values(engine.store.load(args.request).request.definition())
    return values
