"""From a request definition to what goes on the wire.

`plan()` applies inheritance and fills in variables, leaving secrets as names.
`prepare()` then builds the request twice from that plan: once with the secret
values, to send, and once masked, to keep in history and show to callers. The
masked form is built from the plan, not by searching the real one for secrets,
so it's right however a secret was encoded on the way out.
"""

import base64
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal
from urllib.parse import quote, quote_plus

import httpx

from stelle.api.models import (
    ApiKeyAuth,
    Auth,
    BasicAuth,
    BearerAuth,
    BinaryBody,
    CollectionFile,
    DigestAuth,
    EffectiveSettings,
    FolderFile,
    FormBody,
    GraphQLBody,
    InheritAuth,
    JsonBody,
    MultipartBody,
    NoAuth,
    RequestDef,
    Row,
    TextBody,
)
from stelle.api.variables import Layer, Resolved, Scope
from stelle.core.errors import StelleError
from stelle.core.settings import Settings
from stelle.core.workspace import STATE_DIR, Workspace

HEADER_NAME = re.compile(r"^[A-Za-z0-9!#$%&'*+.^_`|~-]+\Z")
SENSITIVE_HEADERS = frozenset({"authorization", "cookie", "set-cookie", "proxy-authorization"})
"""Headers an MCP caller never sees the value of."""

MASKED_BODY_CHARS = 100_000
"""How much of a request body history keeps."""

Source = Literal["request", "auth"]


@dataclass(frozen=True)
class Pair:
    name: Resolved
    value: Resolved
    source: Source = "request"

    @property
    def secrets(self) -> frozenset[str]:
        return self.name.secrets | self.value.secrets


@dataclass(frozen=True)
class PlannedPart:
    name: Resolved
    value: Resolved
    file: Path | None = None
    file_label: str = ""
    filename: Resolved | None = None
    content_type: Resolved | None = None


EMPTY = Resolved()


@dataclass(frozen=True)
class PlannedAuth:
    kind: Literal["none", "bearer", "basic", "api_key", "digest"] = "none"
    first: Resolved = EMPTY
    """The token, the username, or the API key's name."""
    second: Resolved = EMPTY
    """The password, or the API key's value."""
    add_to: Literal["header", "query"] = "header"

    @property
    def secrets(self) -> frozenset[str]:
        return self.first.secrets | self.second.secrets


@dataclass
class Plan:
    method: str
    url: Resolved
    query: list[Pair]
    headers: list[Pair]
    auth: PlannedAuth
    settings: EffectiveSettings
    body_kind: str = "none"
    content: Resolved | None = None
    content_type: Resolved | None = None
    form: list[Pair] = field(default_factory=list[Pair])
    parts: list[PlannedPart] = field(default_factory=list[PlannedPart])
    file: Path | None = None
    file_label: str = ""
    graphql: tuple[Resolved, Resolved, Resolved | None] | None = None

    @property
    def body_secrets(self) -> frozenset[str]:
        found: set[str] = set()
        for item in (self.content, self.content_type):
            if item is not None:
                found |= item.secrets
        for pair in self.form:
            found |= pair.secrets
        for part in self.parts:
            found |= part.name.secrets | part.value.secrets
            for extra in (part.filename, part.content_type):
                if extra is not None:
                    found |= extra.secrets
        if self.graphql is not None:
            query, variables, operation = self.graphql
            found |= query.secrets | variables.secrets
            if operation is not None:
                found |= operation.secrets
        return frozenset(found)

    @property
    def secrets(self) -> frozenset[str]:
        """Every secret the request would send, wherever it sits."""
        found = set(self.url.secrets | self.auth.secrets | self.body_secrets)
        for pair in (*self.query, *self.headers):
            found |= pair.secrets
        return frozenset(found)


def effective_auth(
    request: RequestDef, folders: tuple[FolderFile, ...], collection: CollectionFile | None
) -> Auth:
    """The request's own auth, or the nearest one above it."""
    if not isinstance(request.auth, InheritAuth):
        return request.auth
    for folder in reversed(folders):
        if not isinstance(folder.auth, InheritAuth):
            return folder.auth
    if collection is not None and not isinstance(collection.auth, InheritAuth):
        return collection.auth
    return NoAuth(type="none")


def effective_settings(
    request: RequestDef, folders: tuple[FolderFile, ...], collection: CollectionFile | None
) -> EffectiveSettings:
    settings = EffectiveSettings()
    if collection is not None:
        settings = settings.over(collection.settings)
    for folder in folders:
        settings = settings.over(folder.settings)
    return settings.over(request.settings)


def scope_for(
    request: RequestDef,
    folders: tuple[FolderFile, ...],
    collection: CollectionFile | None,
    environment: tuple[str, Mapping[str, str]] | None,
    extra: Mapping[str, str] | None = None,
) -> Scope:
    """Collection variables, then folders, then the environment, then the request. Later wins."""
    layers: list[Layer] = []
    if collection is not None:
        variables = dict(collection.variables)
        if collection.base_url and "base_url" not in variables:
            variables["base_url"] = collection.base_url
        layers.append(Layer("the collection", variables))
    for folder in folders:
        if folder.variables:
            layers.append(Layer("its folders", folder.variables))
    if environment is not None:
        layers.append(Layer(f"the environment {environment[0]}", environment[1]))
    layers.append(Layer("the request", request.variables))
    if extra:
        layers.append(Layer("the call", extra))
    return Scope(layers)


def plan(
    request: RequestDef,
    scope: Scope,
    auth: Auth,
    settings: EffectiveSettings,
    workspace: Workspace,
    app_settings: Settings,
) -> Plan:
    """Fill in the request's variables. Raises `variable_not_found` before anything is sent."""
    url_text = request.url.strip()
    if not url_text:
        raise StelleError("invalid_url", "The request has no URL. Give it one and send again.")
    if url_text.startswith("/"):
        base = scope.resolve("{{base_url}}", "the URL, which needs the collection's base URL")
        url = _without_trailing_slash(base) + scope.resolve(url_text, "the URL")
    else:
        url = scope.resolve(url_text, "the URL")

    out = Plan(
        method=request.method,
        url=url,
        query=_pairs(request.query, scope, "query parameter"),
        headers=_pairs(request.headers, scope, "header"),
        auth=_plan_auth(auth, scope),
        settings=settings,
        body_kind=request.body.type,
    )
    body = request.body
    if isinstance(body, JsonBody):
        out.content = scope.resolve(body.content, "the body")
        out.content_type = Resolved.of("application/json")
    elif isinstance(body, TextBody):
        out.content = scope.resolve(body.content, "the body")
        out.content_type = scope.resolve(body.content_type, "the body's content type")
    elif isinstance(body, FormBody):
        out.form = _pairs(body.fields, scope, "form field")
        out.content_type = Resolved.of("application/x-www-form-urlencoded")
    elif isinstance(body, GraphQLBody):
        out.graphql = (
            scope.resolve(body.query, "the GraphQL query"),
            scope.resolve(body.variables, "the GraphQL variables"),
            scope.resolve(body.operation_name, "the GraphQL operation name")
            if body.operation_name
            else None,
        )
        out.content_type = Resolved.of("application/json")
    elif isinstance(body, BinaryBody):
        label = scope.resolve(body.file, "the body's file").masked()
        out.file = resolve_file(workspace, app_settings, label)
        out.file_label = label
        out.content_type = scope.resolve(body.content_type, "the body's content type")
    elif isinstance(body, MultipartBody):
        for part in body.parts:
            if not part.enabled:
                continue
            where = f"the part {part.name}"
            planned = PlannedPart(
                name=scope.resolve(part.name, "a part's name"),
                value=scope.resolve(part.value, where),
                filename=scope.resolve(part.filename, where) if part.filename else None,
                content_type=scope.resolve(part.content_type, where) if part.content_type else None,
            )
            if part.file:
                label = scope.resolve(part.file, where).masked()
                planned = PlannedPart(
                    name=planned.name,
                    value=Resolved(),
                    file=resolve_file(workspace, app_settings, label),
                    file_label=label,
                    filename=planned.filename,
                    content_type=planned.content_type,
                )
            out.parts.append(planned)
    return out


def _without_trailing_slash(base: Resolved) -> Resolved:
    if base.parts and isinstance(base.parts[-1], str):
        return Resolved((*base.parts[:-1], base.parts[-1].rstrip("/")))
    return base


def _pairs(rows: list[Row], scope: Scope, what: str) -> list[Pair]:
    return [
        Pair(
            scope.resolve(r.name, f"a {what}'s name"),
            scope.resolve(r.value, f"the {what} {r.name}"),
        )
        for r in rows
        if r.enabled
    ]


def _plan_auth(auth: Auth, scope: Scope) -> PlannedAuth:
    if isinstance(auth, BearerAuth):
        return PlannedAuth("bearer", scope.resolve(auth.token, "the bearer token"))
    if isinstance(auth, BasicAuth):
        return PlannedAuth(
            "basic",
            scope.resolve(auth.username, "the basic auth username"),
            scope.resolve(auth.password, "the basic auth password"),
        )
    if isinstance(auth, DigestAuth):
        return PlannedAuth(
            "digest",
            scope.resolve(auth.username, "the digest auth username"),
            scope.resolve(auth.password, "the digest auth password"),
        )
    if isinstance(auth, ApiKeyAuth):
        return PlannedAuth(
            "api_key",
            scope.resolve(auth.key, "the API key's name"),
            scope.resolve(auth.value, "the API key's value"),
            auth.add_to,
        )
    return PlannedAuth()


# Files for multipart and binary bodies


def allowed_roots(workspace: Workspace, settings: Settings) -> list[Path]:
    roots = [workspace.root.resolve()]
    for folder in settings.api.allowed_folders:
        path = Path(folder).expanduser()
        if not path.is_absolute():
            path = workspace.root / path
        roots.append(path.resolve())
    return roots


def resolve_file(workspace: Workspace, settings: Settings, value: str) -> Path:
    """A body file's path, checked: inside the workspace or an allowed folder, never `.stelle/`.

    The rules are the data workbench's, with `[api] allowed_folders` as the list.
    """
    head = value.strip()[:2]
    if len(head) == 2 and all(c in "\\/" for c in head):
        raise StelleError(
            "path_not_allowed",
            f"{value} is a network or device path. Copy the file into the workspace first.",
        )
    path = Path(value).expanduser()
    if path.drive and not path.root:
        raise StelleError(
            "path_not_allowed",
            f"{value} is relative to a drive's current folder. "
            "Give a path inside the workspace, or a full path.",
        )
    if not path.is_absolute():
        path = workspace.root / path
    resolved = path.resolve()
    state = [p.casefold() for p in (workspace.root / STATE_DIR).resolve().parts]
    if [p.casefold() for p in resolved.parts][: len(state)] == state:
        raise StelleError(
            "path_not_allowed",
            f"{value} is inside .stelle/, which holds Stelle's own state. "
            "Use a file elsewhere in the workspace.",
        )
    if not any(resolved.is_relative_to(root) for root in allowed_roots(workspace, settings)):
        raise StelleError(
            "path_not_allowed",
            f"{value} is outside the workspace. Move the file into the workspace, or add its "
            "folder to [api] allowed_folders in stelle.toml.",
        )
    if not resolved.is_file():
        raise StelleError(
            "file_not_found", f"There's no file at {value}. Check the path and send again."
        )
    return resolved


# Building what's sent


@dataclass(frozen=True)
class Header:
    name: str
    value: str
    masked: str
    sensitive: bool
    """It held a secret or came from the auth settings, so it doesn't follow a redirect
    to another origin."""
    secrets: frozenset[str] = frozenset()


@dataclass(frozen=True)
class FilePart:
    name: str
    path: Path
    filename: str
    content_type: str | None


@dataclass(frozen=True)
class TextPart:
    name: str
    value: str


@dataclass
class Prepared:
    method: str
    url: httpx.URL
    masked_url: str
    headers: list[Header]
    secrets: frozenset[str]
    body_secrets: frozenset[str]
    content: bytes | None = None
    file: Path | None = None
    parts: list[FilePart | TextPart] | None = None
    masked_body: str | None = None
    digest: tuple[str, str] | None = None
    derived: list[tuple[str, str]] = field(default_factory=list[tuple[str, str]])
    """Forms of a secret that go out encoded, each with the secret's name, so the redactor
    knows them too."""

    def header(self, name: str) -> str | None:
        for item in self.headers:
            if item.name.lower() == name.lower():
                return item.value
        return None


_URL_SAFE_SETS = ("/", "!$&'()*+,;=:@/", "!$&'()*+,;=:@/?")


def _enc(text: str) -> str:
    return quote(text, safe="")


def prepare(plan: Plan, values: Mapping[str, str]) -> Prepared:
    """Build the request to send and its masked twin. `values` holds each secret's value."""
    derived: list[tuple[str, str]] = []
    for name in plan.secrets:
        value = values[name]
        forms = {
            quote(value, safe=""),
            quote_plus(value),
            json.dumps(value)[1:-1],
            json.dumps(value, ensure_ascii=False)[1:-1],
            # How a URL's path and query carry it, which is how a server tends to quote
            # the address back.
            *(quote(value, safe=safe) for safe in _URL_SAFE_SETS),
        }
        derived.extend((name, form) for form in sorted(forms - {value}))

    query = list(plan.query)
    headers: list[Header] = []
    for pair in plan.headers:
        headers.append(
            Header(
                _header_name(pair.name.reveal(values)),
                _header_value(pair.value.reveal(values), pair.name.masked()),
                pair.value.masked(),
                sensitive=bool(pair.secrets),
                secrets=pair.secrets,
            )
        )
    named = {h.name.lower() for h in headers}
    digest: tuple[str, str] | None = None
    auth = plan.auth
    if auth.kind == "bearer" and "authorization" not in named:
        headers.append(
            Header(
                "Authorization",
                _header_value("Bearer " + auth.first.reveal(values), "Authorization"),
                "Bearer " + auth.first.masked(),
                sensitive=True,
                secrets=auth.secrets,
            )
        )
    elif auth.kind == "basic" and "authorization" not in named:
        pair_text = f"{auth.first.reveal(values)}:{auth.second.reveal(values)}"
        token = base64.b64encode(pair_text.encode("utf-8")).decode("ascii")
        masked = token
        if auth.secrets:
            name = sorted(auth.second.secrets or auth.first.secrets)[0]
            masked = f"secret:{name}"
            derived.append((name, token))
        headers.append(
            Header(
                "Authorization",
                f"Basic {token}",
                f"Basic {masked}",
                sensitive=True,
                secrets=auth.secrets,
            )
        )
    elif auth.kind == "api_key":
        if auth.add_to == "query":
            query.append(Pair(auth.first, auth.second, "auth"))
        elif auth.first.reveal(values).lower() not in named:
            headers.append(
                Header(
                    _header_name(auth.first.reveal(values)),
                    _header_value(auth.second.reveal(values), auth.first.masked()),
                    auth.second.masked(),
                    sensitive=True,
                    secrets=auth.secrets,
                )
            )
    elif auth.kind == "digest" and "authorization" not in named:
        digest = (auth.first.reveal(values), auth.second.reveal(values))

    real_url = _with_query(
        plan.url.reveal(values),
        [(p.name.reveal(values, _enc), p.value.reveal(values, _enc)) for p in query],
    )
    masked_url = _with_query(
        plan.url.masked(), [(p.name.masked(_enc), p.value.masked(_enc)) for p in query]
    )
    try:
        url = httpx.URL(real_url)
    except (httpx.InvalidURL, ValueError, TypeError):
        raise _invalid_url(masked_url) from None
    if url.scheme not in ("http", "https") or not url.host:
        raise _invalid_url(masked_url)
    if url.userinfo:
        raise StelleError(
            "invalid_url",
            "The URL holds a username or password. Put them in the request's auth instead.",
        )

    out = Prepared(
        method=plan.method,
        url=url,
        masked_url=masked_url,
        headers=headers,
        secrets=plan.secrets,
        body_secrets=plan.body_secrets,
        digest=digest,
        derived=derived,
    )
    _prepare_body(plan, values, out)
    if plan.content_type is not None and "content-type" not in named and plan.body_kind != "none":
        ctype = _header_value(plan.content_type.reveal(values), "Content-Type")
        out.headers.append(
            Header("Content-Type", ctype, plan.content_type.masked(), sensitive=False)
        )
    return out


def _prepare_body(plan: Plan, values: Mapping[str, str], out: Prepared) -> None:
    if plan.content is not None:
        out.content = plan.content.reveal(values).encode("utf-8")
        out.masked_body = plan.content.masked()
    elif plan.body_kind == "form":
        out.content = "&".join(
            f"{p.name.reveal(values, quote_plus)}={p.value.reveal(values, quote_plus)}"
            for p in plan.form
        ).encode("ascii")
        out.masked_body = "&".join(
            f"{p.name.masked(quote_plus)}={p.value.masked(quote_plus)}" for p in plan.form
        )
    elif plan.graphql is not None:
        query, variables, operation = plan.graphql
        out.content = _graphql(
            query.reveal(values),
            variables.reveal(values),
            operation.reveal(values) if operation else None,
            strict=True,
        ).encode("utf-8")
        out.masked_body = _graphql(
            query.masked(), variables.masked(), operation.masked() if operation else None
        )
    elif plan.file is not None:
        out.file = plan.file
        out.masked_body = f"[the file {plan.file_label}, {plan.file.stat().st_size} bytes]"
    elif plan.body_kind == "multipart":
        out.parts = []
        lines: list[str] = []
        for part in plan.parts:
            name = part.name.reveal(values)
            if part.file is not None:
                filename = part.filename.reveal(values) if part.filename else part.file.name
                ctype = part.content_type.reveal(values) if part.content_type else None
                out.parts.append(FilePart(name, part.file, filename, ctype))
                size = part.file.stat().st_size
                lines.append(f"{part.name.masked()}: [the file {part.file_label}, {size} bytes]")
            else:
                out.parts.append(TextPart(name, part.value.reveal(values)))
                lines.append(f"{part.name.masked()}: {part.value.masked()}")
        out.masked_body = "\n".join(lines)
    if out.masked_body is not None and len(out.masked_body) > MASKED_BODY_CHARS:
        cut = len(out.masked_body) - MASKED_BODY_CHARS
        out.masked_body = out.masked_body[:MASKED_BODY_CHARS] + f"... [{cut} more characters]"


def _graphql(query: str, variables: str, operation: str | None, *, strict: bool = False) -> str:
    body: dict[str, object] = {"query": query}
    if variables.strip():
        try:
            body["variables"] = json.loads(variables)
        except ValueError:
            if strict:
                raise StelleError(
                    "invalid_body",
                    "The GraphQL variables aren't valid JSON once their variables are filled "
                    "in. Fix them and send again.",
                ) from None
            body["variables"] = variables
    if operation:
        body["operationName"] = operation
    return json.dumps(body, ensure_ascii=False)


def _with_query(url: str, pairs: list[tuple[str, str]]) -> str:
    url = url.split("#", 1)[0]
    if not pairs:
        return url
    joined = "&".join(f"{name}={value}" for name, value in pairs)
    if "?" not in url:
        return f"{url}?{joined}"
    return f"{url}{'' if url.endswith(('?', '&')) else '&'}{joined}"


def _header_name(name: str) -> str:
    if not HEADER_NAME.match(name):
        raise StelleError(
            "invalid_header",
            "A header name can only hold letters, digits and a few symbols such as - and _. "
            "Fix the header's name and send again.",
        )
    return name


def _header_value(value: str, masked_name: str) -> str:
    stripped = value.strip(" \t")
    if any(c in stripped for c in "\r\n"):
        raise StelleError(
            "invalid_header",
            f"The value of the header {masked_name} holds a line break, which could add "
            "headers of its own. Remove it and send again.",
        )
    if any((ord(c) < 0x20 and c != "\t") or ord(c) == 0x7F for c in stripped):
        raise StelleError(
            "invalid_header",
            f"The value of the header {masked_name} holds a control character, which a "
            "header can't carry. Remove it and send again.",
        )
    try:
        stripped.encode("latin-1")
    except UnicodeEncodeError:
        raise StelleError(
            "invalid_header",
            f"The value of the header {masked_name} holds characters a header can't carry. "
            "Encode them, for example as percent escapes, and send again.",
        ) from None
    return stripped


def _invalid_url(masked: str) -> StelleError:
    return StelleError(
        "invalid_url",
        f"{masked[:200]!r} isn't a URL Stelle can send to. It has to start with http:// or "
        "https:// and name a host.",
    )
