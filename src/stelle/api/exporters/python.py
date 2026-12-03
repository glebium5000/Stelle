"""A request as Python code, for httpx or requests.

Each secret is read from its `STELLE_SECRET_<NAME>` environment variable at the top,
with a comment saying which. File paths are relative to the workspace, so run the
script from there.
"""

from typing import Literal

from stelle.api.exporters.wire import Secret, Value, Wire, env_var, json_string, masked

Library = Literal["httpx", "requests"]


def _name(secret: str) -> str:
    return "SECRET_" + secret.upper().replace("-", "_")


def expr(item: Value) -> str:
    """The value as a Python expression."""
    if not item:
        return '""'
    pieces: list[str] = []
    for part in item:
        if isinstance(part, Secret):
            ref = _name(part.name)
            if part.encoding == "url":
                ref = f'quote({ref}, safe="")'
            elif part.encoding == "form":
                ref = f"quote_plus({ref})"
            pieces.append(ref)
        else:
            pieces.append(json_string(part))
    return " + ".join(pieces)


def render(wire: Wire, library: Library) -> str:
    imports = ["import os"] if wire.secrets() else []
    if wire.body == "file" or any(p.file for p in wire.parts):
        imports.append("from pathlib import Path")
    quote_names = sorted(
        {
            "quote" if p.encoding == "url" else "quote_plus"
            for p in wire.url
            if isinstance(p, Secret) and p.encoding != "none"
        }
    )
    if quote_names:
        imports.append(f"from urllib.parse import {', '.join(quote_names)}")
    lines = [*imports, ""] if imports else []
    lines.append(f"import {library}")
    if library == "requests" and wire.digest is not None:
        lines.append("from requests.auth import HTTPDigestAuth")
    lines.append("")
    for secret in wire.secrets():
        lines.append(f"# secret:{secret} is read from the environment variable {env_var(secret)}.")
        lines.append(f'{_name(secret)} = os.environ["{env_var(secret)}"]')
    if wire.secrets():
        lines.append("")

    args: list[str] = [json_string(wire.method), expr(wire.url)]
    if library == "httpx":
        if wire.headers:
            rows = "".join(f"\n        ({expr(n)}, {expr(v)})," for n, v in wire.headers)
            args.append(f"headers=[{rows}\n    ]")
    elif wire.headers:
        merged: dict[str, tuple[str, list[Value]]] = {}
        for name, item in wire.headers:
            key = masked(name).lower()
            merged.setdefault(key, (expr(name), []))[1].append(item)
        rows = ""
        for header_name, items in merged.values():
            joined = ' + ", " + '.join(expr(i) for i in items)
            rows += f"\n        {header_name}: {joined},"
        args.append(f"headers={{{rows}\n    }}")
    body = _body(wire, library)
    if body:
        args.append(body)
    if wire.basic is not None:
        args.append(f"auth=({expr(wire.basic[0])}, {expr(wire.basic[1])})")
    if wire.digest is not None:
        cls = "httpx.DigestAuth" if library == "httpx" else "HTTPDigestAuth"
        args.append(f"auth={cls}({expr(wire.digest[0])}, {expr(wire.digest[1])})")

    settings = wire.settings
    timeout = settings.timeout_seconds
    timeout_text = str(int(timeout)) if timeout.is_integer() else str(timeout)
    if library == "httpx":
        options = [
            f"follow_redirects={settings.follow_redirects}",
            f"max_redirects={settings.max_redirects}",
            f"timeout={timeout_text}",
        ]
        if not settings.verify_tls:
            options.append("verify=False")
        if settings.http2:
            options.append("http2=True  # needs the h2 package: pip install 'httpx[http2]'")
        lines.append(f"with httpx.Client({', '.join(options)}) as client:")
        lines.append("    response = client.request(")
        lines += [f"        {a.replace(chr(10), chr(10) + '    ')}," for a in args]
        lines.append("    )")
    else:
        lines.append("session = requests.Session()")
        lines.append(f"session.max_redirects = {settings.max_redirects}")
        args.append(f"allow_redirects={settings.follow_redirects}")
        args.append(f"timeout={timeout_text}")
        if not settings.verify_tls:
            args.append("verify=False")
        if settings.http2:
            lines.append("# requests speaks HTTP/1.1 only; the request asks for HTTP/2.")
        lines.append("response = session.request(")
        lines += [f"    {a}," for a in args]
        lines.append(")")
    lines += ["", "print(response.status_code)", "print(response.text)", ""]
    return "\n".join(lines)


def _body(wire: Wire, library: Library) -> str | None:
    if wire.body == "text":
        text = expr(wire.text)
        if library == "httpx":
            return f"content={text}"
        return f'data=({text}).encode("utf-8")'
    if wire.body == "form":
        if library == "httpx":
            grouped: dict[str, tuple[str, list[str]]] = {}
            for name, item in wire.form:
                grouped.setdefault(masked(name), (expr(_plain(name)), []))[1].append(
                    expr(_plain(item))
                )
            rows = "".join(
                f"\n        {n}: {vs[0] if len(vs) == 1 else '[' + ', '.join(vs) + ']'},"
                for n, vs in grouped.values()
            )
            return f"data={{{rows}\n    }}"
        rows = "".join(f"\n        ({expr(_plain(n))}, {expr(_plain(v))})," for n, v in wire.form)
        return f"data=[{rows}\n    ]"
    if wire.body == "file" and wire.file is not None:
        return (
            f"{'content' if library == 'httpx' else 'data'}=Path({json_string(wire.file)})"
            ".read_bytes()"
        )
    if wire.body == "multipart":
        rows = ""
        for part in wire.parts:
            if part.file is not None:
                filename = (
                    expr(part.filename)
                    if part.filename
                    else json_string(part.file.rsplit("/", 1)[-1])
                )
                content = f"Path({json_string(part.file)}).read_bytes()"
            else:
                filename = "None"
                content = expr(part.value)
            entry = f"{filename}, {content}"
            if part.content_type is not None:
                entry += f", {expr(part.content_type)}"
            rows += f"\n        ({expr(part.name)}, ({entry})),"
        return f"files=[{rows}\n    ]"
    return None


def _plain(item: Value) -> Value:
    """A form value before encoding: the libraries encode forms themselves."""
    from urllib.parse import unquote_plus

    return tuple(Secret(p.name) if isinstance(p, Secret) else unquote_plus(p) for p in item)
