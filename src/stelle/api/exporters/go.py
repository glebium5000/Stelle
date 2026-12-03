"""A request as a Go program using net/http.

Each secret is read with `os.Getenv` from its `STELLE_SECRET_<NAME>` variable, with a
comment saying which. net/http has no digest auth, so that's left as a comment.
"""

import re

from stelle.api.exporters.wire import Secret, Value, Wire, env_var, join, json_string, literal


def _name(secret: str) -> str:
    words = [w for w in re.split(r"[^A-Za-z0-9]+", secret) if w]
    return "secret" + "".join(w[:1].upper() + w[1:].lower() for w in words)


def expr(item: Value) -> str:
    if not item:
        return '""'
    pieces: list[str] = []
    for part in item:
        if isinstance(part, Secret):
            ref = _name(part.name)
            if part.encoding in ("url", "form"):
                ref = f"url.QueryEscape({ref})"
            pieces.append(ref)
        else:
            pieces.append(json_string(part))
    return " + ".join(pieces)


def render(wire: Wire) -> str:
    imports = {"fmt", "io", "net/http"}
    body_lines: list[str] = []
    settings = wire.settings
    for secret in wire.secrets():
        body_lines.append(
            f"\t// secret:{secret} is read from the environment variable {env_var(secret)}."
        )
        body_lines.append(f'\t{_name(secret)} := os.Getenv("{env_var(secret)}")')
        imports.add("os")
    if wire.secrets():
        body_lines.append("")
    body_lines += [
        "\tcheck := func(err error) {",
        "\t\tif err != nil {",
        "\t\t\tpanic(err)",
        "\t\t}",
        "\t}",
        "",
    ]
    reader = "nil"
    content_type: str | None = None
    if wire.body == "text":
        imports.add("strings")
        body_lines.append(f"\tbody := strings.NewReader({expr(wire.text)})")
        reader = "body"
    elif wire.body == "form":
        imports.add("strings")
        pieces: list[Value] = []
        for index, (name, item) in enumerate(wire.form):
            pieces += [literal("&" if index else ""), name, literal("="), item]
        body_lines.append(f"\tbody := strings.NewReader({expr(join(*pieces))})")
        reader = "body"
    elif wire.body == "file" and wire.file is not None:
        imports.add("os")
        body_lines.append(f"\tbody, err := os.Open({json_string(wire.file)})")
        body_lines.append("\tcheck(err)")
        body_lines.append("\tdefer body.Close()")
        reader = "body"
    elif wire.body == "multipart":
        imports |= {"bytes", "mime/multipart"}
        body_lines.append("\tvar body bytes.Buffer")
        body_lines.append("\tform := multipart.NewWriter(&body)")
        for part in wire.parts:
            if part.file is not None:
                imports.add("os")
                filename = (
                    expr(part.filename)
                    if part.filename
                    else json_string(part.file.rsplit("/", 1)[-1])
                )
                body_lines += [
                    "\t{",
                    f"\t\tfile, err := os.Open({json_string(part.file)})",
                    "\t\tcheck(err)",
                    f"\t\tpart, err := form.CreateFormFile({expr(part.name)}, {filename})",
                    "\t\tcheck(err)",
                    "\t\t_, err = io.Copy(part, file)",
                    "\t\tcheck(err)",
                    "\t\tfile.Close()",
                    "\t}",
                ]
            else:
                body_lines.append(
                    f"\tcheck(form.WriteField({expr(part.name)}, {expr(part.value)}))"
                )
        body_lines.append("\tcheck(form.Close())")
        reader = "&body"
        content_type = "form.FormDataContentType()"
    if any(p.encoding != "none" for p in wire.url if isinstance(p, Secret)) or any(
        p.encoding == "form" for n, v in wire.form for p in (*n, *v) if isinstance(p, Secret)
    ):
        imports.add("net/url")
    body_lines.append(
        f"\treq, err := http.NewRequest({json_string(wire.method)}, {expr(wire.url)}, {reader})"
    )
    body_lines.append("\tcheck(err)")
    for name, item in wire.headers:
        body_lines.append(f"\treq.Header.Add({expr(name)}, {expr(item)})")
    if content_type:
        body_lines.append(f'\treq.Header.Set("Content-Type", {content_type})')
    if wire.basic is not None:
        body_lines.append(f"\treq.SetBasicAuth({expr(wire.basic[0])}, {expr(wire.basic[1])})")
    if wire.digest is not None:
        body_lines.append(
            "\t// The request uses digest auth, which net/http doesn't do. Add it "
            "with a package that does."
        )
    imports.add("time")
    timeout = settings.timeout_seconds
    millis = int(timeout * 1000)
    body_lines.append("")
    body_lines.append(f"\tclient := &http.Client{{Timeout: {millis} * time.Millisecond}}")
    if not settings.follow_redirects:
        body_lines += [
            "\tclient.CheckRedirect = func(req *http.Request, via []*http.Request) error {",
            "\t\treturn http.ErrUseLastResponse",
            "\t}",
        ]
    elif settings.max_redirects != 10:
        imports.add("errors")
        body_lines += [
            "\tclient.CheckRedirect = func(req *http.Request, via []*http.Request) error {",
            f"\t\tif len(via) >= {settings.max_redirects} {{",
            f'\t\t\treturn errors.New("stopped after {settings.max_redirects} redirects")',
            "\t\t}",
            "\t\treturn nil",
            "\t}",
        ]
    if not settings.verify_tls:
        imports.add("crypto/tls")
        body_lines.append(
            "\tclient.Transport = &http.Transport{TLSClientConfig: &tls.Config{"
            "InsecureSkipVerify: true}}"
        )
    body_lines += [
        "\tresp, err := client.Do(req)",
        "\tcheck(err)",
        "\tdefer resp.Body.Close()",
        "\tdata, err := io.ReadAll(resp.Body)",
        "\tcheck(err)",
        "\tfmt.Println(resp.StatusCode)",
        "\tfmt.Println(string(data))",
    ]
    lines = ["package main", "", "import ("]
    lines += [f'\t"{name}"' for name in sorted(imports)]
    lines += [")", "", "func main() {", *body_lines, "}", ""]
    return "\n".join(lines)
