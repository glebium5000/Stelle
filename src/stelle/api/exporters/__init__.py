"""Exporting a request as curl or as code.

Every format is written here, without a code-generation library: the obvious one has
a licence conflict between its repository and its package.

Secrets are never resolved. curl keeps them as `{{secret:name}}`; code reads each one
from its `STELLE_SECRET_<NAME>` environment variable, the variable the `env` secret
store reads, with a comment saying which.

For an MCP client, a credential written out in the request file itself, rather than
kept in the secret store, is shown as `[redacted]`, the way `api_read_request` shows it.
"""

import re
from dataclasses import replace
from typing import Literal

from pydantic import BaseModel

from stelle.api.exporters import curl, go, javascript, python
from stelle.api.exporters.wire import Secret, Value, Wire, env_var
from stelle.api.importers.credentials import Credentials, secret_header, secret_name_like
from stelle.core.redact import REDACTED

Format = Literal["curl", "curl-ps", "httpx", "requests", "fetch", "go"]
FORMATS: tuple[Format, ...] = ("curl", "curl-ps", "httpx", "requests", "fetch", "go")


class ExportedSecret(BaseModel):
    reference: str
    """How the curl export writes it: `{{secret:name}}`."""
    env_var: str
    """The environment variable the code exports read it from."""


def render(wire: Wire, format: Format) -> str:
    match format:
        case "curl":
            return curl.render(wire, "bash")
        case "curl-ps":
            return curl.render(wire, "powershell")
        case "httpx" | "requests":
            return python.render(wire, format)
        case "fetch":
            return javascript.render(wire)
        case "go":
            return go.render(wire)


def secrets(wire: Wire) -> list[ExportedSecret]:
    return [
        ExportedSecret(reference="{{secret:" + name + "}}", env_var=env_var(name))
        for name in wire.secrets()
    ]


def notes(wire: Wire, format: Format) -> list[str]:
    out: list[str] = []
    if wire.secrets() and format in ("curl", "curl-ps"):
        out.append("Put each secret's value in place of its {{secret:name}} before running it.")
    if wire.secrets() and format not in ("curl", "curl-ps"):
        out.append("Set each secret's STELLE_SECRET_ variable before running it.")
    if wire.body == "file" or any(p.file for p in wire.parts):
        out.append("File paths are relative to the workspace, so run it from there.")
    if wire.digest is not None and format in ("fetch", "go"):
        out.append("It uses digest auth, which this library doesn't do; the code says where.")
    if not wire.settings.verify_tls:
        out.append("It skips TLS certificate checks.")
    if format == "curl-ps":
        out.append("Use PowerShell 7.3 or later, which passes quotes inside arguments to curl.")
    return out


# Hiding credentials written in the file, for MCP clients


class _Hide(Credentials):
    def secret(self, value: str, kind: str) -> str:
        del value, kind
        return REDACTED


_SCHEME = re.compile(r"^([A-Za-z][A-Za-z0-9_-]*\s+)")


def _hidden(item: Value, *, scheme: bool = False) -> Value:
    """`[redacted]` when the value holds any text besides secret references."""
    prefix = ""
    parts = list(item)
    if scheme and parts and isinstance(parts[0], str):
        match = _SCHEME.match(parts[0])
        if match and match.group(1).strip().lower() in ("bearer", "basic", "token", "digest"):
            prefix = match.group(1)
            parts[0] = parts[0][len(prefix) :]
    literal_text = "".join(p for p in parts if isinstance(p, str))
    if not literal_text.strip():
        return item
    return (prefix + REDACTED,)


def hide_credentials(wire: Wire) -> Wire:
    hide = _Hide("x")
    headers: list[tuple[Value, Value]] = []
    for name, item in wire.headers:
        header_name = "".join(p for p in name if isinstance(p, str))
        if secret_header(header_name):
            item = _hidden(item, scheme=True)
        headers.append((name, item))
    url = tuple(_hide_query(p) if isinstance(p, str) else p for p in wire.url)
    form = [
        (n, _hidden(v) if secret_name_like("".join(p for p in n if isinstance(p, str))) else v)
        for n, v in wire.form
    ]
    parts = [
        replace(p, value=_hidden(p.value))
        if p.file is None and secret_name_like("".join(x for x in p.name if isinstance(x, str)))
        else p
        for p in wire.parts
    ]
    text = tuple(hide.json_text(p) if isinstance(p, str) else p for p in wire.text)
    basic = (wire.basic[0], _hidden(wire.basic[1])) if wire.basic else None
    digest = (wire.digest[0], _hidden(wire.digest[1])) if wire.digest else None
    return replace(
        wire,
        headers=headers,
        url=url,
        form=form,
        parts=parts,
        text=text,
        basic=basic,
        digest=digest,
    )


_QUERY_PAIR = re.compile(r"([?&])([^=&#]+)=([^&#]*)")


def _hide_query(text: str) -> str:
    from urllib.parse import unquote

    def replace_pair(match: re.Match[str]) -> str:
        if secret_name_like(unquote(match.group(2))) and match.group(3):
            return f"{match.group(1)}{match.group(2)}={REDACTED}"
        return match.group(0)

    return _QUERY_PAIR.sub(replace_pair, text)


__all__ = [
    "FORMATS",
    "ExportedSecret",
    "Format",
    "Secret",
    "hide_credentials",
    "notes",
    "render",
    "secrets",
]
