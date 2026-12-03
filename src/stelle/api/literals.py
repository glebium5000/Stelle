"""Secrets written straight into a request file, found by where they sit.

A value is a literal secret when it sits where a credential goes and is written out
in full, with no `{{variables}}` or `{{secret:name}}` references in it. Where a
credential goes:

- the secret fields of each auth type: a bearer token, a password, an API key's
  value, an OAuth client secret, AWS keys and session token;
- header rows named `Authorization`, `Cookie`, `Proxy-Authorization` or a name the
  core's redactor treats as secret, such as `X-Api-Key`;
- query rows, form fields, multipart text parts and request variables with such a
  name, and query parameters with such a name written into the URL.

The place decides, not the value's own key, so an API key's `value` counts though
"value" means nothing to the redactor. MCP callers get these values as
`[redacted]`. `move_to_secret_store` puts one in the secret store and leaves
`{{secret:name}}` in the file.
"""

import re
from collections.abc import Iterable
from typing import Any

from pydantic import BaseModel

from stelle.api.models import RequestDef
from stelle.api.variables import TEMPLATE, WHOLE_SECRET, Resolved, SecretPart
from stelle.core.redact import REDACTED, is_secret_key

SENSITIVE_HEADERS = frozenset({"authorization", "cookie", "set-cookie", "proxy-authorization"})
"""Headers an MCP caller never sees the value of."""

SCHEME = re.compile(r"^\s*(?:bearer|basic|token|digest|apikey|key)\s+", re.IGNORECASE)
"""An auth scheme word at the start of a header value. It isn't part of the secret."""

AUTH_FIELDS: dict[str, tuple[str, ...]] = {
    "bearer": ("token",),
    "basic": ("password",),
    "digest": ("password",),
    "api_key": ("value",),
    "oauth2": ("client_secret",),
    "aws_sigv4": ("access_key", "secret_key", "session_token"),
}
"""Where each auth type keeps its secrets."""

_INDEXED = re.compile(r"^(headers|query|body\.fields|body\.parts)\[(\d+)\]\Z")


class LiteralSecret(BaseModel):
    """A value in a request file that looks like a secret written out in full."""

    field: str
    """Where it is: `auth.token`, `headers[0]`, `query[1]`, `body.fields[0]`,
    `body.parts[2]`, `variables.<name>` or `url.<parameter>`."""
    label: str
    """The same in words, for people."""


def is_secret_name(name: str) -> bool:
    """Whether a header, parameter, field or variable of this name carries a credential."""
    return name.strip().lower() in SENSITIVE_HEADERS or is_secret_key(name)


def _without_scheme(text: str) -> tuple[str, str]:
    match = SCHEME.match(text)
    if match is None:
        return "", text
    return text[: match.end()], text[match.end() :]


def holds_literal(text: str) -> bool:
    """Whether `text` is written out in full: no variables or references, and more than
    an auth scheme word. A value built from variables, such as `{{user}}:{{pass}}`,
    is judged where the variables are defined."""
    if WHOLE_SECRET.match(text.strip()) or TEMPLATE.search(text):
        return False
    return bool(_without_scheme(text)[1].strip())


# Sends: the masked twin hides what wasn't a secret reference


def resolved_literal(value: Resolved) -> bool:
    """Whether a filled-in value is a credential written out: it has text and no secret
    reference. Text around a reference, as in `pre-{{secret:key}}`, isn't the secret."""
    if value.secrets:
        return False
    text = "".join(p for p in value.parts if isinstance(p, str))
    return bool(_without_scheme(text)[1].strip())


def masked(value: Resolved, hide: bool) -> str:
    """The masked form of a value. With `hide`, literal text becomes `[redacted]`."""
    if not hide or not resolved_literal(value):
        return value.masked()
    first = value.parts[0] if value.parts else ""
    scheme = _without_scheme(first)[0] if isinstance(first, str) else ""
    return f"{scheme}{REDACTED}"


def literal_parts(value: Resolved) -> list[str]:
    """The literal text of a value, without a scheme word, for scrubbing."""
    if not resolved_literal(value):
        return []
    out: list[str] = []
    for index, part in enumerate(value.parts):
        if isinstance(part, SecretPart):
            continue
        text = _without_scheme(part)[1] if index == 0 else part
        if text.strip():
            out.append(text.strip())
    return out


# Request files


def _url_params(url: str) -> list[tuple[str, str]]:
    """The query parameters written into a URL, as name and value text."""
    query = url.split("#", 1)[0].partition("?")[2]
    out: list[tuple[str, str]] = []
    for item in query.split("&"):
        name, eq, value = item.partition("=")
        if eq:
            out.append((name, value))
    return out


def _rows(data: dict[str, Any]) -> Iterable[tuple[str, str, dict[str, Any]]]:
    """(field path, label, row) for every row that can hold a credential by its name."""
    for index, row in enumerate(data.get("headers", [])):
        yield f"headers[{index}]", f"the header {row['name']}", row
    for index, row in enumerate(data.get("query", [])):
        yield f"query[{index}]", f"the query parameter {row['name']}", row
    body = data.get("body", {})
    for index, row in enumerate(body.get("fields", []) or []):
        yield f"body.fields[{index}]", f"the form field {row['name']}", row
    for index, row in enumerate(body.get("parts", []) or []):
        if not row.get("file"):
            yield f"body.parts[{index}]", f"the multipart part {row['name']}", row


def find(request: RequestDef) -> list[LiteralSecret]:
    """Every place in `request` that holds a secret written out in full."""
    data = request.model_dump()
    found: list[LiteralSecret] = []
    auth = data["auth"]
    for key in AUTH_FIELDS.get(auth["type"], ()):
        if holds_literal(auth.get(key) or ""):
            found.append(LiteralSecret(field=f"auth.{key}", label=f"the auth's {key}"))
    for name, value in _url_params(data["url"]):
        if is_secret_name(name) and holds_literal(value):
            found.append(LiteralSecret(field=f"url.{name}", label=f"{name} in the URL"))
    for field, label, row in _rows(data):
        if is_secret_name(row["name"]) and holds_literal(row["value"]):
            found.append(LiteralSecret(field=field, label=label))
    for name, value in data["variables"].items():
        if is_secret_name(name) and holds_literal(value):
            found.append(LiteralSecret(field=f"variables.{name}", label=f"the variable {name}"))
    return found


def hidden(request: RequestDef) -> RequestDef:
    """`request` with each literal secret's value as `[redacted]`."""
    data = request.model_dump()
    for item in find(request):
        _set(data, item.field, REDACTED)
    return RequestDef.model_validate(data)


def literal_values(request: RequestDef) -> list[str]:
    """The literal secrets' values, to scrub from text that quotes the file."""
    return [read_field(request, item.field) for item in find(request)]


def read_field(request: RequestDef, field: str) -> str:
    """The secret written at `field`, without a scheme word such as `Bearer`."""
    return _without_scheme(_get(request.model_dump(), field))[1].strip()


def replace_field(request: RequestDef, field: str, replacement: str) -> RequestDef:
    """`request` with the secret at `field` replaced, keeping a scheme word before it."""
    data = request.model_dump()
    scheme = _without_scheme(_get(data, field))[0]
    _set(data, field, f"{scheme}{replacement}")
    return RequestDef.model_validate(data)


def _get(data: dict[str, Any], field: str) -> str:
    container, key = _locate(data, field)
    if field.startswith("url."):
        for name, value in _url_params(data["url"]):
            if name == key:
                return value
        raise KeyError(field)
    value = container.get(key)
    if not isinstance(value, str):
        raise KeyError(field)
    return value


def _set(data: dict[str, Any], field: str, value: str) -> None:
    container, key = _locate(data, field)
    if field.startswith("url."):
        data["url"] = _replace_param(data["url"], key, value)
        return
    container[key] = value


def _locate(data: dict[str, Any], field: str) -> tuple[dict[str, Any], str]:
    if field.startswith("auth."):
        return data["auth"], field.removeprefix("auth.")
    if field.startswith("variables."):
        return data["variables"], field.removeprefix("variables.")
    if field.startswith("url."):
        return data, field.removeprefix("url.")
    match = _INDEXED.match(field)
    if match is None:
        raise KeyError(field)
    where, index = match.group(1), int(match.group(2))
    rows = data["body"].get(where.split(".")[1], []) if "." in where else data.get(where, [])
    if index >= len(rows):
        raise KeyError(field)
    row: dict[str, Any] = rows[index]
    return row, "value"


def _replace_param(url: str, name: str, value: str) -> str:
    base, hash_, fragment = url.partition("#")
    path, question, query = base.partition("?")
    items = query.split("&")
    for index, item in enumerate(items):
        key, eq, _ = item.partition("=")
        if eq and key == name:
            items[index] = f"{key}={value}"
            break
    return f"{path}{question}{'&'.join(items)}{hash_}{fragment}"


def restore_url(new: str, old: str) -> str:
    """`new` with each `name=[redacted]` parameter given the value `old` has for it."""
    if REDACTED not in new:
        return new
    before = dict(_url_params(old))
    for name, value in _url_params(new):
        if value == REDACTED and name in before:
            new = _replace_param(new, name, before[name])
    return new


def scrub(text: str, values: Iterable[str]) -> str:
    """`text` with each of `values` replaced by `[redacted]`, longest first."""
    for value in sorted({v for v in values if len(v) >= 4}, key=len, reverse=True):
        text = text.replace(value, REDACTED)
    return text
