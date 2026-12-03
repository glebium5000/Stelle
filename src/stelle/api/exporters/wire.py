"""A request as it would go on the wire, with each secret still a name.

Exports are built from the same plan a send uses, so they carry the same address,
headers and body, in the same order, with the variables of the chosen environment
filled in. Secrets are never resolved: each stays a `Secret` part, which curl writes
as `{{secret:name}}` and code reads from an environment variable.
"""

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal
from urllib.parse import quote, quote_plus

from stelle.api.models import (
    ApiKeyAuth,
    Auth,
    BasicAuth,
    BearerAuth,
    BinaryBody,
    DigestAuth,
    EffectiveSettings,
    FormBody,
    GraphQLBody,
    JsonBody,
    MultipartBody,
    RequestDef,
    TextBody,
)
from stelle.api.request import Pair, Plan, PlannedAuth, _graphql  # pyright: ignore[reportPrivateUsage]
from stelle.api.variables import TEMPLATE, WHOLE_SECRET, Resolved, SecretPart
from stelle.core.secrets import ENV_PREFIX
from stelle.core.workspace import Workspace

Encoding = Literal["none", "url", "form"]


@dataclass(frozen=True)
class Secret:
    name: str
    encoding: Encoding = "none"
    """How the value has to be encoded where it sits: as is, percent-encoded in a URL,
    or form-encoded in a form body."""

    @property
    def reference(self) -> str:
        return "{{secret:" + self.name + "}}"

    @property
    def env_var(self) -> str:
        return env_var(self.name)


def env_var(name: str) -> str:
    """The environment variable the code exports read a secret from: the one the `env`
    secret store reads too."""
    return ENV_PREFIX + name.upper().replace("-", "_")


Value = tuple[str | Secret, ...]


def value(resolved: Resolved | None, encoding: Encoding = "none") -> Value:
    if resolved is None:
        return ()
    return tuple(
        Secret(p.name, encoding) if isinstance(p, SecretPart) else _encode(p, encoding)
        for p in resolved.parts
        if not (isinstance(p, str) and not p)
    )


def _encode(text: str, encoding: Encoding) -> str:
    if encoding == "url":
        return quote(text, safe="")
    if encoding == "form":
        return quote_plus(text)
    return text


def literal(text: str) -> Value:
    return (text,) if text else ()


def join(*values: Value) -> Value:
    out: list[str | Secret] = []
    for item in values:
        for part in item:
            if isinstance(part, str) and out and isinstance(out[-1], str):
                out[-1] += part
            elif not (isinstance(part, str) and not part):
                out.append(part)
    return tuple(out)


def masked(item: Value) -> str:
    """The value with each secret as `{{secret:name}}`: what curl exports show."""
    return "".join(p.reference if isinstance(p, Secret) else p for p in item)


def secrets_in(item: Value) -> list[str]:
    return [p.name for p in item if isinstance(p, Secret)]


@dataclass
class WirePart:
    name: Value
    value: Value = ()
    file: str | None = None
    filename: Value | None = None
    content_type: Value | None = None


@dataclass
class Wire:
    method: str
    url: Value
    headers: list[tuple[Value, Value]] = field(default_factory=list[tuple[Value, Value]])
    body: Literal["none", "text", "form", "multipart", "file"] = "none"
    text: Value = ()
    form: list[tuple[Value, Value]] = field(default_factory=list[tuple[Value, Value]])
    parts: list[WirePart] = field(default_factory=list[WirePart])
    file: str | None = None
    basic: tuple[Value, Value] | None = None
    digest: tuple[Value, Value] | None = None
    settings: EffectiveSettings = field(default_factory=EffectiveSettings)

    def secrets(self) -> list[str]:
        """Every secret, in the order it first appears."""
        values: list[Value] = [self.url, self.text]
        for name, item in (*self.headers, *self.form):
            values += [name, item]
        for part in self.parts:
            values += [part.name, part.value, part.filename or (), part.content_type or ()]
        for pair in (self.basic, self.digest):
            if pair:
                values += list(pair)
        seen: list[str] = []
        for item in values:
            for name in secrets_in(item):
                if name not in seen:
                    seen.append(name)
        return seen

    def header_names(self) -> set[str]:
        return {masked(name).lower() for name, _ in self.headers}


_MARK = re.compile("⟦secret:([^⟧]+)⟧")


def _marked(text: str) -> Value:
    """Text with secrets marked by `_mark`, back as a value."""
    out: list[str | Secret] = []
    position = 0
    for match in _MARK.finditer(text):
        if match.start() > position:
            out.append(text[position : match.start()])
        out.append(Secret(match.group(1)))
        position = match.end()
    if position < len(text):
        out.append(text[position:])
    return tuple(out)


def _mark(resolved: Resolved) -> str:
    return resolved.reveal({name: f"⟦secret:{name}⟧" for name in resolved.secrets})


def relative_path(path: Path, workspace: Workspace) -> str:
    """A body file's path, relative to the workspace when it's inside."""
    try:
        return path.relative_to(workspace.root.resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def from_plan(plan: Plan, workspace: Workspace) -> Wire:
    wire = Wire(method=plan.method, url=(), settings=plan.settings)
    query = [(value(p.name, "url"), value(p.value, "url")) for p in plan.query]
    for pair in plan.headers:
        wire.headers.append((value(pair.name), value(pair.value)))
    named = wire.header_names()
    auth = plan.auth
    if auth.kind == "bearer" and "authorization" not in named:
        wire.headers.append((literal("Authorization"), join(literal("Bearer "), value(auth.first))))
    elif auth.kind == "basic" and "authorization" not in named:
        wire.basic = (value(auth.first), value(auth.second))
    elif auth.kind == "digest" and "authorization" not in named:
        wire.digest = (value(auth.first), value(auth.second))
    elif auth.kind == "api_key":
        if auth.add_to == "query":
            query.append((value(auth.first, "url"), value(auth.second, "url")))
        elif masked(value(auth.first)).lower() not in named:
            wire.headers.append((value(auth.first), value(auth.second)))

    url = value(plan.url)
    url_text = masked(url)
    if "#" in url_text:
        url = _before_fragment(url)
        url_text = masked(url)
    if query:
        joiner = "" if url_text.endswith(("?", "&")) else ("&" if "?" in url_text else "?")
        pieces: list[Value] = [url, literal(joiner)]
        for index, (name, item) in enumerate(query):
            if index:
                pieces.append(literal("&"))
            pieces += [name, literal("="), item]
        url = join(*pieces)
    wire.url = url

    if plan.content is not None:
        wire.body = "text"
        wire.text = value(plan.content)
    elif plan.graphql is not None:
        query_text, variables, operation = plan.graphql
        wire.body = "text"
        wire.text = _marked(
            _graphql(_mark(query_text), _mark(variables), _mark(operation) if operation else None)
        )
    elif plan.body_kind == "form":
        wire.body = "form"
        wire.form = [(value(p.name, "form"), value(p.value, "form")) for p in plan.form]
    elif plan.file is not None:
        wire.body = "file"
        wire.file = relative_path(plan.file, workspace)
    elif plan.body_kind == "multipart":
        wire.body = "multipart"
        for part in plan.parts:
            wire.parts.append(
                WirePart(
                    name=value(part.name),
                    value=value(part.value),
                    file=relative_path(part.file, workspace) if part.file else None,
                    filename=value(part.filename) if part.filename else None,
                    content_type=value(part.content_type) if part.content_type else None,
                )
            )
    if (
        plan.content_type is not None
        and "content-type" not in named
        and plan.body_kind not in ("none", "form", "multipart")
    ):
        wire.headers.append((literal("Content-Type"), value(plan.content_type)))
    return wire


def _before_fragment(item: Value) -> Value:
    out: list[str | Secret] = []
    for part in item:
        if isinstance(part, str) and "#" in part:
            out.append(part.split("#", 1)[0])
            break
        out.append(part)
    return tuple(out)


def from_definition(request: RequestDef) -> Wire:
    """A request as written, without a collection or variables: for re-writing a curl
    command with its credentials taken out. Text is taken as it is, except for secret
    references."""
    plan = Plan(
        method=request.method,
        url=_literal(request.url),
        query=[_pair(r.name, r.value) for r in request.query if r.enabled],
        headers=[_pair(r.name, r.value) for r in request.headers if r.enabled],
        auth=_auth(request.auth),
        settings=EffectiveSettings().over(request.settings),
        body_kind=request.body.type,
    )
    body = request.body
    match body:
        case JsonBody():
            plan.content = _literal(body.content)
            plan.content_type = Resolved.of("application/json")
        case TextBody():
            plan.content = _literal(body.content)
            plan.content_type = Resolved.of(body.content_type)
        case FormBody():
            plan.form = [_pair(r.name, r.value) for r in body.fields if r.enabled]
            plan.content_type = Resolved.of("application/x-www-form-urlencoded")
        case GraphQLBody():
            plan.graphql = (
                _literal(body.query),
                _literal(body.variables),
                _literal(body.operation_name) if body.operation_name else None,
            )
            plan.content_type = Resolved.of("application/json")
        case _:
            pass
    wire = from_plan(plan, Workspace(Path("/")))
    if isinstance(body, BinaryBody):
        wire.body = "file"
        wire.file = body.file
        wire.headers.append((literal("Content-Type"), literal(body.content_type)))
    elif isinstance(body, MultipartBody):
        wire.body = "multipart"
        for part in body.parts:
            if not part.enabled:
                continue
            wire.parts.append(
                WirePart(
                    name=_lit(part.name),
                    value=_lit(part.value) if part.file is None else (),
                    file=part.file,
                    filename=_lit(part.filename) if part.filename else None,
                    content_type=_lit(part.content_type) if part.content_type else None,
                )
            )
    return wire


def _literal(text: str) -> Resolved:
    """Text as it is, with only its secret references picked out."""
    whole = WHOLE_SECRET.match(text)
    if whole:
        return Resolved((SecretPart(whole.group(1)),))
    parts: list[str | SecretPart] = []
    position = 0
    for match in TEMPLATE.finditer(text):
        if match.group("secret"):
            parts.append(text[position : match.start()])
            parts.append(SecretPart(match.group("secret")))
            position = match.end()
    parts.append(text[position:])
    return Resolved(tuple(p for p in parts if p != ""))


def _auth(auth: Auth) -> PlannedAuth:
    match auth:
        case BearerAuth():
            return PlannedAuth("bearer", _literal(auth.token))
        case BasicAuth():
            return PlannedAuth("basic", _literal(auth.username), _literal(auth.password))
        case DigestAuth():
            return PlannedAuth("digest", _literal(auth.username), _literal(auth.password))
        case ApiKeyAuth():
            return PlannedAuth("api_key", _literal(auth.key), _literal(auth.value), auth.add_to)
        case _:
            return PlannedAuth()


def _pair(name: str, item: str) -> Pair:
    return Pair(_literal(name), _literal(item))


def _lit(text: str) -> Value:
    return value(_literal(text))


def json_string(text: str) -> str:
    """A string literal that Python, JavaScript and Go all read the same way."""
    out = json.dumps(text, ensure_ascii=False)
    return out.replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
