"""Exported code sends what Stelle sends.

Each request below is sent by Stelle, then exported and run: curl in bash, and the
httpx and requests code in a Python subprocess. Each must get the same response from
the test server. The fetch and Go exports are only parsed, by Node and gofmt.
"""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from textwrap import dedent
from typing import Any, cast

import pytest

from stelle.api.engine import ApiEngine
from stelle.core.dispatcher import Dispatcher
from stelle.core.workspace import Workspace
from tests.api.conftest import Write, allow
from tests.api.importing import output
from tests.api.server import TestServer
from tests.core.helpers import SECRET_NAME, SECRET_VALUE

REQUESTS: dict[str, str] = {
    "get-query": """
        url: /echo/items
        query:
          - name: q
            value: "{{who}} & co"
          - name: tag
            value: a+b/c
        headers:
          - name: X-Greeting
            value: "{{greeting}}"
          - name: X-Quote
            value: it's "quoted"
    """,
    "json-bearer": """
        method: POST
        url: /echo/json
        body:
          type: json
          content: |
            {"who": "{{who}}", "note": "line\\nbreak", "price": 4.5}
        auth:
          type: bearer
          token: "{{secret:db_pass}}"
    """,
    "form": """
        method: POST
        url: /echo/form
        body:
          type: form
          fields:
            - name: name
              value: Zoë & Ann
            - name: tags
              value: a=b
            - name: tags
              value: c d
            - name: password
              value: "{{secret:db_pass}}"
    """,
    "multipart": """
        method: POST
        url: /echo/upload
        body:
          type: multipart
          parts:
            - name: caption
              value: The "front" cover
            - name: image
              file: files/cover.png
              content_type: image/png
    """,
    "binary": """
        method: PUT
        url: /echo/raw
        body:
          type: binary
          file: files/data.bin
          content_type: application/octet-stream
    """,
    "graphql": """
        method: POST
        url: /echo/graphql
        body:
          type: graphql
          query: "query Find($q: String) { find(q: $q) { id } }"
          variables: '{"q": "{{who}}"}'
    """,
    "text": """
        method: PATCH
        url: /echo/text
        body:
          type: text
          content: "<note>it's 'quoted'</note>"
          content_type: application/xml
    """,
    "basic": """
        url: /auth/basic/ann/{{secret:db_pass}}
        auth:
          type: basic
          username: ann
          password: "{{secret:db_pass}}"
    """,
    "digest": """
        url: /auth/digest/ann/{{secret:db_pass}}
        auth:
          type: digest
          username: ann
          password: "{{secret:db_pass}}"
    """,
    "api-key-query": """
        url: /auth/api-key/query/key/{{secret:db_pass}}
        auth:
          type: api_key
          key: key
          value: "{{secret:db_pass}}"
          add_to: query
    """,
    "api-key-header": """
        url: /auth/api-key/header/X-Key/{{secret:db_pass}}
        auth:
          type: api_key
          key: X-Key
          value: "{{secret:db_pass}}"
    """,
    "redirects": """
        url: /redirect/2
    """,
    "no-redirect": """
        method: DELETE
        url: /redirect/1
        settings:
          follow_redirects: false
    """,
    "head": """
        method: HEAD
        url: /echo/head
    """,
}

DROPPED_HEADERS = {
    "accept",
    "accept-encoding",
    "connection",
    "content-length",
    "user-agent",
}
"""Each client sets these its own way, and the server's answer doesn't depend on them."""


@pytest.fixture
def exported(
    workspace: Workspace, write: Write, collection: str, engine: ApiEngine, target: TestServer
) -> str:
    """The `demo` collection with every request above, and their files."""
    for name, text in REQUESTS.items():
        write(f"{collection}/export/{name}.yaml", f"name: {name}\n{dedent(text).lstrip()}")
    files = workspace.root / "files"
    files.mkdir()
    (files / "cover.png").write_bytes(b"\x89PNG\r\n\x1a\n" + bytes(range(64)))
    (files / "data.bin").write_bytes(bytes(range(256)) * 3)
    allow(engine, SECRET_NAME, "127.0.0.1")
    return collection


def _send(dispatcher: Dispatcher, path: str) -> tuple[int, str]:
    done = dispatcher.call(
        "api_send_saved",
        {"request": path, "environment": "local", "uses": [f"secret:{SECRET_NAME}"]},
        "ui",
    )
    response = output(done)["response"]
    return response["status"], response.get("body_text") or ""


def _export(dispatcher: Dispatcher, path: str, format: str) -> str:
    done = dispatcher.call(
        "api_export_code", {"request": path, "environment": "local", "format": format}, "ui"
    )
    return str(output(done)["code"])


def normal(status: int, text: str) -> Any:
    """The parts of a response that say what the server got.

    Stelle's own history replaces a secret echoed back with its reference, so the
    responses to the exported code get the same treatment.
    """
    text = text.replace(SECRET_VALUE, f"secret:{SECRET_NAME}")
    try:
        data = json.loads(text)
    except ValueError:
        return status, text
    if not isinstance(data, dict) or "headers" not in data:
        return status, data
    echo = cast(dict[str, Any], data)
    headers = sorted(
        (name.lower(), value)
        for name, value in echo["headers"]
        if name.lower() not in DROPPED_HEADERS
    )
    out = {
        "method": echo["method"],
        "path": echo["path"],
        "query": echo["query"],
        "headers": headers,
        "json": echo.get("json"),
    }
    if "form" in echo:
        out["form"] = echo["form"]
        out["headers"] = [(n, v.split(";")[0] if n == "content-type" else v) for n, v in headers]
    else:
        out["body"] = echo["body_base64"]
    return status, out


def _clean_env() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if "proxy" not in k.lower()}
    env["NO_PROXY"] = "*"
    env[f"STELLE_SECRET_{SECRET_NAME.upper()}"] = SECRET_VALUE
    return env


def _run_curl(code: str, cwd: Path) -> tuple[int, str]:
    command = code.replace("{{secret:" + SECRET_NAME + "}}", SECRET_VALUE).rstrip()
    command += " --silent --show-error --write-out '\\n%{http_code}'"
    if "--head" in command:
        command += " --output /dev/null"  # --head writes the headers where the body goes
    done = subprocess.run(
        ["bash", "-c", command],
        cwd=cwd,
        capture_output=True,
        text=True,
        env=_clean_env(),
        timeout=60,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    body, _, status = done.stdout.rpartition("\n")
    return int(status), body


def _run_python(code: str, cwd: Path, tmp_path: Path) -> tuple[int, str]:
    script = tmp_path / "export.py"
    script.write_text(code, encoding="utf-8")
    done = subprocess.run(
        [sys.executable, str(script)],
        cwd=cwd,
        capture_output=True,
        text=True,
        env=_clean_env(),
        timeout=60,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    status, _, body = done.stdout.partition("\n")
    return int(status), body.removesuffix("\n")


@pytest.mark.skipif(
    shutil.which("curl") is None or shutil.which("bash") is None,
    reason="curl and bash are needed to run the exported commands",
)
@pytest.mark.parametrize("name", list(REQUESTS))
def test_curl_gets_the_same_response(
    name: str, exported: str, dispatcher: Dispatcher, workspace: Workspace
) -> None:
    path = f"{exported}/export/{name}"
    expected = normal(*_send(dispatcher, path))
    code = _export(dispatcher, path, "curl")
    assert SECRET_VALUE not in code
    assert normal(*_run_curl(code, workspace.root)) == expected


@pytest.mark.parametrize("library", ["httpx", "requests"])
@pytest.mark.parametrize("name", list(REQUESTS))
def test_python_gets_the_same_response(
    name: str,
    library: str,
    exported: str,
    dispatcher: Dispatcher,
    workspace: Workspace,
    tmp_path: Path,
) -> None:
    path = f"{exported}/export/{name}"
    expected = normal(*_send(dispatcher, path))
    code = _export(dispatcher, path, library)
    assert SECRET_VALUE not in code
    assert normal(*_run_python(code, workspace.root, tmp_path)) == expected


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is needed to parse the fetch code")
@pytest.mark.parametrize("name", list(REQUESTS))
def test_fetch_code_parses(
    name: str, exported: str, dispatcher: Dispatcher, tmp_path: Path
) -> None:
    script = tmp_path / "export.mjs"
    script.write_text(_export(dispatcher, f"{exported}/export/{name}", "fetch"), encoding="utf-8")
    done = subprocess.run(
        ["node", "--check", str(script)], capture_output=True, text=True, timeout=60, check=False
    )
    assert done.returncode == 0, done.stderr


@pytest.mark.skipif(shutil.which("gofmt") is None, reason="gofmt is needed to parse the Go code")
@pytest.mark.parametrize("name", list(REQUESTS))
def test_go_code_parses(name: str, exported: str, dispatcher: Dispatcher, tmp_path: Path) -> None:
    source = tmp_path / "main.go"
    source.write_text(_export(dispatcher, f"{exported}/export/{name}", "go"), encoding="utf-8")
    done = subprocess.run(
        ["gofmt", "-e", "-l", str(source)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert done.returncode == 0, done.stderr
