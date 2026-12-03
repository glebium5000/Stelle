"""A request as JavaScript using fetch, for Node 20 or later as an ES module.

Each secret is read from its `STELLE_SECRET_<NAME>` environment variable, with a
comment saying which. fetch can't answer a digest challenge or skip TLS checks, so
those are left as comments.
"""

from stelle.api.exporters.wire import Secret, Value, Wire, env_var, json_string


def _name(secret: str) -> str:
    return "SECRET_" + secret.upper().replace("-", "_")


def expr(item: Value) -> str:
    if not item:
        return '""'
    pieces: list[str] = []
    for part in item:
        if isinstance(part, Secret):
            ref = _name(part.name)
            if part.encoding in ("url", "form"):
                ref = f"encodeURIComponent({ref})"
            pieces.append(ref)
        else:
            pieces.append(json_string(part))
    return " + ".join(pieces)


def _plain(item: Value) -> Value:
    from urllib.parse import unquote_plus

    return tuple(Secret(p.name) if isinstance(p, Secret) else unquote_plus(p) for p in item)


def render(wire: Wire) -> str:
    lines: list[str] = []
    if wire.body == "file":
        lines.append('import { readFile } from "node:fs/promises";')
    if any(p.file for p in wire.parts):
        lines.append('import { openAsBlob } from "node:fs";')
    if lines:
        lines.append("")
    for secret in wire.secrets():
        lines.append(f"// secret:{secret} is read from the environment variable {env_var(secret)}.")
        lines.append(f"const {_name(secret)} = process.env.{env_var(secret)};")
    if wire.secrets():
        lines.append("")

    headers = [f"[{expr(n)}, {expr(v)}]" for n, v in wire.headers]
    if wire.basic is not None:
        user, password = wire.basic
        headers.append(
            f'["Authorization", "Basic " + Buffer.from({expr(user)} + ":" + {expr(password)})'
            '.toString("base64")]'
        )
    if wire.digest is not None:
        lines.append(
            "// The request uses digest auth, which fetch can't answer. Add it with a "
            "library that supports it."
        )
    if wire.body == "multipart":
        lines.append("const form = new FormData();")
        for part in wire.parts:
            if part.file is not None:
                options = f", {{ type: {expr(part.content_type)} }}" if part.content_type else ""
                filename = (
                    expr(part.filename)
                    if part.filename
                    else json_string(part.file.rsplit("/", 1)[-1])
                )
                lines.append(
                    f"form.append({expr(part.name)}, await openAsBlob({json_string(part.file)}"
                    f"{options}), {filename});"
                )
            elif part.content_type is not None:
                lines.append(
                    f"form.append({expr(part.name)}, new Blob([{expr(part.value)}], "
                    f"{{ type: {expr(part.content_type)} }}));"
                )
            else:
                lines.append(f"form.append({expr(part.name)}, {expr(part.value)});")
        lines.append("")
    settings = wire.settings
    if not settings.verify_tls:
        lines.append(
            "// The request skips TLS checks, which fetch can't do. Run Node with "
            "NODE_TLS_REJECT_UNAUTHORIZED=0 only if you trust the server."
        )
    if settings.follow_redirects and settings.max_redirects != 20:
        lines.append(
            f"// The request follows at most {settings.max_redirects} redirects; "
            "fetch follows up to 20."
        )
    options = [f"  method: {json_string(wire.method)},"]
    if headers:
        options.append("  headers: [")
        options += [f"    {h}," for h in headers]
        options.append("  ],")
    if wire.body == "text":
        options.append(f"  body: {expr(wire.text)},")
    elif wire.body == "form":
        pairs = ", ".join(f"[{expr(_plain(n))}, {expr(_plain(v))}]" for n, v in wire.form)
        options.append(f"  body: new URLSearchParams([{pairs}]),")
    elif wire.body == "file" and wire.file is not None:
        options.append(f"  body: await readFile({json_string(wire.file)}),")
    elif wire.body == "multipart":
        options.append("  body: form,")
    options.append(f'  redirect: "{"follow" if settings.follow_redirects else "manual"}",')
    timeout = settings.timeout_seconds
    options.append(f"  signal: AbortSignal.timeout({int(timeout * 1000)}),")
    lines.append(f"const response = await fetch({expr(wire.url)}, {{")
    lines += options
    lines.append("});")
    lines += ["", "console.log(response.status);", "console.log(await response.text());", ""]
    return "\n".join(lines)
