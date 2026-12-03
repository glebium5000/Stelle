"""Exporting a request as a Go program using net/http.

The program is checked by parsing it with gofmt in test_export_against_server; these
tests check what it says.
"""

from stelle.api.exporters.go import render
from stelle.api.exporters.wire import Secret, Wire, WirePart, literal
from stelle.api.models import EffectiveSettings


def wire(**changes: object) -> Wire:
    base = Wire(method="GET", url=literal("https://x.test/a"), settings=EffectiveSettings())
    for name, value in changes.items():
        setattr(base, name, value)
    return base


def imports(code: str) -> list[str]:
    block = code.split("import (\n", 1)[1].split(")", 1)[0]
    return [line.strip().strip('"') for line in block.splitlines()]


def test_secrets_come_from_getenv() -> None:
    code = render(wire(headers=[(literal("X-Key"), (Secret("api-key"),))]))
    assert "// secret:api-key is read from the environment variable STELLE_SECRET_API_KEY." in code
    assert 'secretApiKey := os.Getenv("STELLE_SECRET_API_KEY")' in code
    assert 'req.Header.Add("X-Key", secretApiKey)' in code
    assert "os" in imports(code)


def test_imports_are_only_what_is_used() -> None:
    assert imports(render(wire())) == ["fmt", "io", "net/http", "time"]
    form = render(wire(method="POST", body="form", form=[(literal("k"), (Secret("s", "form"),))]))
    assert {"net/url", "strings"} <= set(imports(form))
    assert 'strings.NewReader("k=" + url.QueryEscape(secretS))' in form


def test_redirects_and_tls() -> None:
    no_follow = render(wire(settings=EffectiveSettings(follow_redirects=False)))
    assert "return http.ErrUseLastResponse" in no_follow
    capped = render(wire(settings=EffectiveSettings(max_redirects=2, verify_tls=False)))
    assert "if len(via) >= 2 {" in capped
    assert "InsecureSkipVerify: true" in capped
    assert {"errors", "crypto/tls"} <= set(imports(capped))


def test_multipart_files() -> None:
    parts = [
        WirePart(name=literal("note"), value=literal("hi")),
        WirePart(name=literal("doc"), value=(), file="files/a.pdf"),
    ]
    code = render(wire(method="POST", body="multipart", parts=parts))
    assert 'check(form.WriteField("note", "hi"))' in code
    assert 'part, err := form.CreateFormFile("doc", "a.pdf")' in code
    assert 'req.Header.Set("Content-Type", form.FormDataContentType())' in code
