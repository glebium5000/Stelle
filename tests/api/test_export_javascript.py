"""Exporting a request as JavaScript fetch code for Node.

The code is checked by parsing it with Node in test_export_against_server; these
tests check what it says.
"""

from stelle.api.exporters.javascript import render
from stelle.api.exporters.wire import Secret, Wire, WirePart, literal
from stelle.api.models import EffectiveSettings


def wire(**changes: object) -> Wire:
    base = Wire(method="GET", url=literal("https://x.test/a"), settings=EffectiveSettings())
    for name, value in changes.items():
        setattr(base, name, value)
    return base


def test_secrets_come_from_process_env() -> None:
    code = render(wire(headers=[(literal("X-Key"), (Secret("api_key"),))]))
    assert "// secret:api_key is read from the environment variable STELLE_SECRET_API_KEY." in code
    assert "const SECRET_API_KEY = process.env.STELLE_SECRET_API_KEY;" in code
    assert '["X-Key", SECRET_API_KEY],' in code


def test_basic_auth_is_a_header() -> None:
    code = render(wire(basic=(literal("ann"), (Secret("pw"),))))
    assert '["Authorization", "Basic " + Buffer.from("ann" + ":" + SECRET_PW)' in code


def test_what_fetch_cant_do_is_a_comment() -> None:
    settings = EffectiveSettings(verify_tls=False, follow_redirects=False)
    code = render(wire(settings=settings, digest=(literal("a"), literal("b"))))
    assert "// The request uses digest auth" in code
    assert "// The request skips TLS checks" in code
    assert 'redirect: "manual",' in code


def test_form_and_multipart_bodies() -> None:
    form = render(wire(method="POST", body="form", form=[(literal("a"), literal("1+2"))]))
    assert 'body: new URLSearchParams([["a", "1 2"]]),' in form
    parts = [WirePart(name=literal("doc"), value=(), file="files/a.pdf")]
    multipart = render(wire(method="POST", body="multipart", parts=parts))
    assert 'import { openAsBlob } from "node:fs";' in multipart
    assert 'form.append("doc", await openAsBlob("files/a.pdf"), "a.pdf");' in multipart


def test_timeout_is_a_signal() -> None:
    code = render(wire(settings=EffectiveSettings(timeout_seconds=2.5)))
    assert "signal: AbortSignal.timeout(2500)," in code
