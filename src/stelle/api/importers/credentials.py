"""Taking credentials out of an import.

Every value that looks like a credential is replaced by `{{secret:<name>}}` before
anything is written. The value is kept only in this object's memory for the length of
one import, so the same token used in twenty requests becomes one secret.

What counts as a credential:

- the token of bearer auth, the password of basic and digest auth, an API key's value;
- the value of an `Authorization`, `Proxy-Authorization` or `Cookie` header, or of any
  header whose name the core's redactor treats as secret (`X-Api-Key`, `X-Auth-Token`);
- query parameters, form fields, multipart text parts and JSON body keys with such a name;
- variables with such a name, or that the source marks as secret;
- a password written into a URL (`https://user:pass@host`), which moves to basic auth.

A value that is a template, such as `{{token}}`, isn't a credential: the variable it
names is checked instead.
"""

import json
import re
from collections.abc import Iterable, Mapping
from typing import cast
from urllib.parse import unquote, urlsplit

from stelle.api.importers.draft import Draft, DraftFolder, DraftRequest, SecretFound
from stelle.api.models import (
    ApiKeyAuth,
    Auth,
    BasicAuth,
    BearerAuth,
    Body,
    DigestAuth,
    FormBody,
    GraphQLBody,
    JsonBody,
    MultipartBody,
    RequestDef,
    Row,
    TextBody,
)
from stelle.api.variables import references
from stelle.core.redact import is_secret_key

SECRET_HEADERS = frozenset({"authorization", "proxy-authorization", "cookie"})
SECRET_PARAMS = frozenset({"key", "apikey", "access_key", "accesskey", "sig", "signature"})
AUTH_SCHEMES = frozenset(
    {"bearer", "basic", "token", "digest", "apikey", "api-key", "key", "jwt", "bot", "ssws"}
)
_SCHEME = re.compile(r"^([A-Za-z][A-Za-z0-9_-]*)(\s+)(\S.*)\Z", re.DOTALL)
_JSON_PAIR = re.compile(r'"((?:[^"\\]|\\.)*)"(\s*:\s*)"((?:[^"\\]|\\.)*)"')
_NAME_PART = re.compile(r"[^A-Za-z0-9]+")
_TEMPLATE = re.compile(r"\{\{.*?\}\}|\{%.*?%\}", re.DOTALL)
_VARIABLE = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_.-]*)\s*\}\}")


def reference(name: str) -> str:
    return "{{secret:" + name + "}}"


def is_literal(value: str) -> bool:
    """A value someone typed in, not a template or a reference."""
    return bool(value.strip()) and not _TEMPLATE.search(value) and not value.startswith("secret:")


def secret_name_like(name: str) -> bool:
    return is_secret_key(name) or name.lower().replace("-", "_") in SECRET_PARAMS


def secret_header(name: str) -> bool:
    return name.lower() in SECRET_HEADERS or is_secret_key(name)


def split_userinfo(url: str) -> tuple[str, str | None, str | None]:
    """`https://user:pass@host/x` as the URL without them, the user and the password."""
    match = re.match(r"^([A-Za-z][A-Za-z0-9+.-]*://)([^/@?#]*)@(.*)\Z", url, re.DOTALL)
    if not match:
        return url, None, None
    scheme, userinfo, rest = match.groups()
    user, colon, password = userinfo.partition(":")
    return scheme + rest, unquote(user), (unquote(password) if colon else None)


class Credentials:
    def __init__(self, prefix: str) -> None:
        self.prefix = _NAME_PART.sub("_", prefix).strip("_").lower()[:30] or "imported"
        self._by_value: dict[str, str] = {}
        self._names: set[str] = set()

    def secret(self, value: str, kind: str) -> str:
        """The reference that replaces `value`. The same value always gets the same one."""
        name = self._by_value.get(value)
        if name is None:
            kind = _NAME_PART.sub("_", kind).strip("_").lower() or "secret"
            base = f"{self.prefix}_{kind}"[:60].strip("_")
            name = base
            n = 2
            while name in self._names:
                name = f"{base}_{n}"
                n += 1
            self._by_value[value] = name
            self._names.add(name)
        return reference(name)

    def forget(self) -> None:
        self._by_value.clear()

    # Pieces

    def value(self, value: str, kind: str) -> str:
        return self.secret(value, kind) if is_literal(value) else value

    def header_value(self, name: str, value: str) -> str:
        if not is_literal(value):
            return value
        match = _SCHEME.match(value)
        if match and match.group(1).lower() in AUTH_SCHEMES and name.lower() != "cookie":
            scheme, space, rest = match.groups()
            if not is_literal(rest):
                return value
            lowered = scheme.lower()
            kind = "token" if lowered in ("bearer", "token", "jwt") else lowered
            if lowered == "basic":
                kind = "basic_auth"
            return scheme + space + self.secret(rest, kind)
        return self.secret(value, name)

    def rows(self, rows: list[Row], *, headers: bool) -> list[Row]:
        out: list[Row] = []
        for row in rows:
            if headers and secret_header(row.name):
                row = row.model_copy(update={"value": self.header_value(row.name, row.value)})
            elif not headers and secret_name_like(row.name):
                row = row.model_copy(update={"value": self.value(row.value, row.name)})
            out.append(row)
        return out

    def json_text(self, text: str) -> str:
        """JSON text with the string values of secret-looking keys replaced, in place.

        Done on the text, so a body that only becomes JSON once its variables are filled
        in is covered too, and the layout stays as it was.
        """

        def replace(match: re.Match[str]) -> str:
            raw_key, colon, raw_value = match.groups()
            try:
                key = json.loads(f'"{raw_key}"')
                value = json.loads(f'"{raw_value}"')
            except ValueError:
                return match.group(0)
            if not isinstance(key, str) or not isinstance(value, str):
                return match.group(0)
            if not secret_name_like(key) or not is_literal(value):
                return match.group(0)
            return f'"{raw_key}"{colon}"{self.secret(value, key)}"'

        return _JSON_PAIR.sub(replace, text)

    def auth(self, auth: Auth) -> Auth:
        if isinstance(auth, BearerAuth):
            return auth.model_copy(update={"token": self.value(auth.token, "token")})
        if isinstance(auth, BasicAuth | DigestAuth):
            return auth.model_copy(update={"password": self.value(auth.password, "password")})
        if isinstance(auth, ApiKeyAuth):
            return auth.model_copy(update={"value": self.value(auth.value, auth.key or "api_key")})
        return auth

    def variables(self, variables: dict[str, str], marked: Iterable[str] = ()) -> dict[str, str]:
        marked = set(marked)
        out: dict[str, str] = {}
        for name, value in variables.items():
            if name in marked and not value.strip():
                # Marked secret with no value in the file: the value is kept elsewhere.
                # Each one gets its own name, since there's no value to match on.
                out[name] = self.secret(f"\0empty:{len(self._names)}", name)
            elif name in marked or secret_name_like(name):
                out[name] = self.value(value, name)
            else:
                out[name] = value
        return out

    def request(self, request: RequestDef) -> RequestDef:
        url, user, password = split_userinfo(request.url)
        auth = request.auth
        if user is not None:
            auth = BasicAuth(type="basic", username=user, password=password or "")
        body = request.body
        if isinstance(body, JsonBody):
            body = body.model_copy(update={"content": self.json_text(body.content)})
        elif isinstance(body, GraphQLBody):
            body = body.model_copy(update={"variables": self.json_text(body.variables)})
        elif isinstance(body, FormBody):
            body = body.model_copy(update={"fields": self.rows(body.fields, headers=False)})
        elif isinstance(body, MultipartBody):
            parts = [
                part.model_copy(update={"value": self.value(part.value, part.name)})
                if part.file is None and secret_name_like(part.name)
                else part
                for part in body.parts
            ]
            body = body.model_copy(update={"parts": parts})
        return request.model_copy(
            update={
                "url": url,
                "query": self.rows(request.query, headers=False),
                "headers": self.rows(request.headers, headers=True),
                "body": body,
                "auth": self.auth(auth),
                "variables": self.variables(request.variables),
            }
        )


def scrub(draft: Draft, credentials: Credentials) -> None:
    """Take every credential out of `draft`, in place."""
    marked = draft.marked

    def walk(nodes: list[DraftFolder | DraftRequest]) -> None:
        for node in nodes:
            if isinstance(node, DraftRequest):
                node.request = credentials.request(node.request)
            else:
                node.auth = credentials.auth(node.auth)
                node.variables = credentials.variables(node.variables)
                walk(node.children)

    walk(draft.children)
    draft.base_url, user, _password = split_userinfo(draft.base_url)
    if user is not None:
        draft.skip(
            "the collection",
            "the user and password in the base URL",
            "a base URL can't hold them; set auth on the collection instead",
        )
    draft.auth = credentials.auth(draft.auth)
    draft.variables = credentials.variables(draft.variables, marked.get("", set()))
    for env in draft.environments:
        env.variables = credentials.variables(env.variables, marked.get(env.name, set()))
    credentials.forget()


# What the report lists


def _host(url: str) -> str | None:
    authority = url.split("/")[2] if url.count("/") >= 2 else ""
    if _TEMPLATE.search(authority):
        return None
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return None
    return parts.hostname


def hosts_of(url: str, scopes: Iterable[Mapping[str, str]]) -> set[str]:
    """The hosts a URL goes to, filling in variables from each scope that defines them."""
    found: set[str] = set()
    for variables in scopes:
        text = url
        for _ in range(5):
            filled = _VARIABLE.sub(lambda m, v=variables: v.get(m.group(1), m.group(0)), text)
            if filled == text:
                break
            text = filled
        host = _host(text)
        if host:
            found.add(host)
    return found


def _texts(value: object, label: str) -> Iterable[tuple[str, str]]:
    if isinstance(value, str):
        yield label, value
    elif isinstance(value, dict):
        mapping = cast(dict[object, object], value)
        for key, item in mapping.items():
            yield from _texts(item, f"{label} {key}".strip())
    elif isinstance(value, list):
        for item in cast(list[object], value):
            yield from _texts(item, label)


def _fields(request: RequestDef) -> Iterable[tuple[str, str]]:
    yield "URL", request.url
    for row in request.query:
        yield from (("query " + row.name, t) for t in (row.name, row.value))
    for row in request.headers:
        yield from ((f"{row.name} header", t) for t in (row.name, row.value))
    yield from _body_fields(request.body)
    yield from _texts(request.auth.model_dump(exclude={"type"}), f"{request.auth.type} auth")
    for name, value in request.variables.items():
        yield f"variable {name}", value


def _body_fields(body: Body) -> Iterable[tuple[str, str]]:
    match body:
        case FormBody():
            for row in body.fields:
                yield from ((f"form field {row.name}", t) for t in (row.name, row.value))
        case MultipartBody():
            for part in body.parts:
                yield from (
                    (f"multipart field {part.name}", t)
                    for t in (part.name, part.value, part.filename or "")
                )
        case JsonBody() | TextBody():
            yield "body", body.content
        case GraphQLBody():
            yield "GraphQL query", body.query
            yield "GraphQL variables", body.variables
        case _:
            pass


def secrets_used(draft: Draft) -> list[SecretFound]:
    """Every secret the imported files refer to, where, and the hosts those requests go to."""
    found: dict[str, SecretFound] = {}
    hosts: dict[str, set[str]] = {}
    base = {"base_url": draft.base_url, **draft.variables}
    scopes = [base, *(base | env.variables for env in draft.environments)]
    all_hosts: set[str] = set()

    def note(text: str, where: str, request_hosts: set[str]) -> None:
        for name in sorted(references(text)):
            entry = found.setdefault(name, SecretFound(name=name, where=[]))
            if where not in entry.where:
                entry.where.append(where)
            hosts.setdefault(name, set()).update(request_hosts)

    def walk(
        nodes: list[DraftFolder | DraftRequest], trail: list[str], inherited: dict[str, str]
    ) -> None:
        for node in nodes:
            path = "/".join([*trail, node.name])
            if isinstance(node, DraftRequest):
                url = node.request.url
                if url.startswith("/"):
                    url = "{{base_url}}" + url
                request_hosts = hosts_of(
                    url, [s | inherited | node.request.variables for s in scopes]
                )
                all_hosts.update(request_hosts)
                for label, text in _fields(node.request):
                    note(text, f"{path}: {label}", request_hosts)
            else:
                walk(node.children, [*trail, node.name], inherited | node.variables)

    walk(draft.children, [], {})

    def folders(nodes: list[DraftFolder | DraftRequest], trail: list[str]) -> None:
        for node in nodes:
            if isinstance(node, DraftFolder):
                path = "/".join([*trail, node.name])
                for label, text in _texts(node.auth.model_dump(exclude={"type"}), "auth"):
                    note(text, f"folder {path}: {node.auth.type} {label}", all_hosts)
                for name, value in node.variables.items():
                    note(value, f"folder {path}: variable {name}", all_hosts)
                folders(node.children, [*trail, node.name])

    folders(draft.children, [])
    for label, text in _texts(draft.auth.model_dump(exclude={"type"}), "auth"):
        note(text, f"the collection: {draft.auth.type} {label}", all_hosts)
    for name, value in draft.variables.items():
        note(value, f"the collection: variable {name}", all_hosts)
    for env in draft.environments:
        env_hosts = hosts_of("{{base_url}}", [{"base_url": draft.base_url} | env.variables])
        for name, value in env.variables.items():
            note(value, f"environment {env.name}: variable {name}", env_hosts or all_hosts)
    return [
        entry.model_copy(update={"hosts": sorted(hosts.get(name, set()))})
        for name, entry in found.items()
    ]
