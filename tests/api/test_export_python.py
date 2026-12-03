"""Exporting a request as Python code for httpx or requests.

Running the code against the test server is in test_export_against_server.
"""

import ast

import pytest

from stelle.api.exporters.python import render
from stelle.api.exporters.wire import Secret, Wire, WirePart, literal
from stelle.api.models import EffectiveSettings


def wire(**changes: object) -> Wire:
    base = Wire(method="GET", url=literal("https://x.test/a"), settings=EffectiveSettings())
    for name, value in changes.items():
        setattr(base, name, value)
    return base


@pytest.mark.parametrize("library", ["httpx", "requests"])
def test_secrets_come_from_environment_variables(library: str) -> None:
    code = render(
        wire(headers=[(literal("Authorization"), (*literal("Bearer "), Secret("api_key")))]),
        library,  # type: ignore[arg-type]
    )
    ast.parse(code)
    assert "# secret:api_key is read from the environment variable STELLE_SECRET_API_KEY." in code
    assert 'SECRET_API_KEY = os.environ["STELLE_SECRET_API_KEY"]' in code
    assert '"Bearer " + SECRET_API_KEY' in code


def test_a_secret_in_the_url_is_encoded() -> None:
    code = render(wire(url=(*literal("https://x.test/a?key="), Secret("k", "url"))), "httpx")
    ast.parse(code)
    assert "from urllib.parse import quote" in code
    assert 'quote(SECRET_K, safe="")' in code


def test_settings_are_carried_over() -> None:
    settings = EffectiveSettings(
        timeout_seconds=7.5, follow_redirects=False, max_redirects=3, verify_tls=False
    )
    httpx_code = render(wire(settings=settings), "httpx")
    assert "httpx.Client(follow_redirects=False, max_redirects=3, timeout=7.5, verify=False)" in (
        httpx_code
    )
    requests_code = render(wire(settings=settings), "requests")
    assert "session.max_redirects = 3" in requests_code
    assert "allow_redirects=False," in requests_code
    assert "verify=False," in requests_code


def test_multipart_and_digest() -> None:
    parts = [
        WirePart(name=literal("note"), value=literal("hi")),
        WirePart(
            name=literal("doc"),
            value=(),
            file="files/a.pdf",
            content_type=literal("application/pdf"),
        ),
    ]
    code = render(
        wire(
            method="POST", body="multipart", parts=parts, digest=(literal("ann"), (Secret("pw"),))
        ),
        "requests",
    )
    ast.parse(code)
    assert '("doc", ("a.pdf", Path("files/a.pdf").read_bytes(), "application/pdf"))' in code
    assert "from requests.auth import HTTPDigestAuth" in code
    assert 'auth=HTTPDigestAuth("ann", SECRET_PW)' in code


def test_strings_are_escaped_for_python() -> None:
    code = render(wire(method="POST", body="text", text=literal('a "b"\n\u2028c')), "httpx")
    tree = ast.parse(code)
    texts = [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant)]
    assert 'a "b"\n\u2028c' in texts
