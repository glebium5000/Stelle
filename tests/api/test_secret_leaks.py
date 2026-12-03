"""A secret a request sends must reach the server and nothing else.

Each secret goes out in every place a request can hold one, to a server that echoes
all of it back. Then everything Stelle returned, wrote or logged is searched for the
value, plain and in the encodings it travels in.
"""

import base64
import json
import logging
import shutil
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote, quote_plus

import pytest
from pydantic import BaseModel

from stelle.api.engine import engine_for
from stelle.api.schema import HistoryOut
from stelle.core.actions import Actor
from stelle.core.actions import registry as default_registry
from stelle.core.dispatcher import Completed, Dispatcher, Pending
from stelle.core.errors import StelleError
from stelle.core.secrets import KeyringStore, Secrets
from stelle.core.workspace import Workspace
from tests.api.conftest import Write
from tests.api.server import TestServer
from tests.core.helpers import InMemoryKeyring

SECRETS = {
    "plain": "hunter2-Zq8vX1-correct-horse",
    "odd": "p@ss w/örd&=+1-Kq7",
    "quoted": 'say "hi"\\now-Wm3',
    "broken": "first-line-Jx4\r\nX-Injected: second-line-Jx4",
}
MCP = "mcp:test"


def forms(value: str) -> set[str]:
    """The value as it is and as it travels in URLs, forms, JSON and basic auth."""
    return {
        value,
        quote(value, safe=""),
        quote_plus(value),
        quote(value, safe="/"),
        quote(value, safe="!$&'()*+,;=:@/"),
        json.dumps(value)[1:-1],
        json.dumps(value, ensure_ascii=False)[1:-1],
        base64.b64encode(f"dana:{value}".encode()).decode(),
    }


NEEDLES = {form for name in ("plain", "odd", "quoted") for form in forms(SECRETS[name])} | {
    "first-line-Jx4",
    "second-line-Jx4",
}


def ref(name: str) -> str:
    return "{{secret:" + name + "}}"


def everywhere(name: str, base: str) -> dict[str, Any]:
    """A request with the secret in its path, query, a header, the body and its auth."""
    return {
        "method": "POST",
        "url": f"{base}/echo/{ref(name)}",
        "query": [{"name": "key", "value": ref(name)}],
        "headers": [{"name": "X-Key", "value": f"pre-{ref(name)}-post"}],
        "body": {"type": "json", "content": json.dumps({"password": ref(name)})},
        "auth": {"type": "basic", "username": "dana", "password": f"secret:{name}"},
    }


def test_a_secret_reaches_the_server_and_nothing_else(
    workspace: Workspace,
    target: TestServer,
    write: Write,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    store = KeyringStore(InMemoryKeyring())
    for name, value in SECRETS.items():
        store.set(name, value)
    settings = workspace.load_settings()
    settings.audit.log_ui_and_cli = True
    settings.api.max_body_mb = 1
    d = Dispatcher(workspace, settings=settings, secrets=Secrets(store), registry=default_registry)
    engine = engine_for(d._context(Actor.parse("ui")))  # pyright: ignore[reportPrivateUsage]
    for name in SECRETS:
        engine.hosts.set(name, ["127.0.0.1"], "ui")

    write(
        "leak/collection.yaml",
        f"""
        base_url: {target.url}
        auth:
          type: bearer
          token: secret:plain
        variables:
          from_collection: "{ref("odd")}"
        """,
    )
    write("leak/environments/env.yaml", f'variables:\n  from_env: "{ref("quoted")}"\n')
    write(
        "leak/inherits.yaml",
        """
        method: POST
        url: /echo?c={{from_collection}}
        body:
          type: form
          fields:
            - name: e
              value: "{{from_env}}"
        """,
    )
    write(
        "leak/digest.yaml",
        """
        url: /auth/digest/dana/nope
        auth:
          type: digest
          username: dana
          password: secret:plain
        """,
    )
    saved_uses = ["secret:odd", "secret:plain", "secret:quoted"]

    returned: list[str] = []

    def keep(value: BaseModel | StelleError) -> Any:
        if isinstance(value, StelleError):
            returned.extend([value.message, str(value)])
        else:
            returned.append(value.model_dump_json())
        return value

    def fails(name: str, args: dict[str, Any], actor: str, code: str) -> None:
        with pytest.raises(StelleError) as caught:
            d.call(name, args, actor)
        assert caught.value.code == code, caught.value.message
        keep(caught.value)

    def through_approval(name: str, args: dict[str, Any], *, error: str | None = None) -> None:
        pending = keep(d.call(name, args, MCP))
        assert isinstance(pending, Pending), pending
        keep(d.approval_status(pending.approval_id))
        approval = keep(d.approve(pending.approval_id, "ui"))
        assert (approval.error.code if approval.error else None) == error, approval.error

    # Sends that work, from each kind of caller.
    sends: list[tuple[str, dict[str, Any]]] = [
        ("api_send", {"request": everywhere(name, target.url)})
        for name in ("plain", "odd", "quoted")
    ]
    sends.append(
        ("api_send_saved", {"request": "leak/inherits", "environment": "env", "uses": saved_uses})
    )
    sends.append(("api_send_saved", {"request": "leak/digest", "uses": ["secret:plain"]}))
    multipart = {
        "method": "POST",
        "url": f"{target.url}/echo",
        "body": {"type": "multipart", "parts": [{"name": "p", "value": ref("odd")}]},
        "auth": {"type": "api_key", "key": "X-Api-Key", "value": ref("quoted"), "add_to": "query"},
    }
    sends.append(("api_send", {"request": multipart}))
    graphql = {
        "method": "POST",
        "url": f"{target.url}/echo",
        "body": {"type": "graphql", "query": "{ a }", "variables": json.dumps({"k": ref("plain")})},
        "auth": {"type": "none"},
    }
    sends.append(("api_send", {"request": graphql}))
    for name, args in sends:
        for actor in ("ui", "cli"):
            assert isinstance(keep(d.call(name, args, actor)), Completed)
        through_approval(name, args)
    assert len(target.hits) >= 3 * len(sends)

    # The server did get the real values, or this test proves nothing.
    received = json.dumps(target.hits, ensure_ascii=False)
    for name in ("plain", "odd", "quoted"):
        assert json.dumps(SECRETS[name], ensure_ascii=False)[1:-1] in received, name
    assert base64.b64encode(f"dana:{SECRETS['odd']}".encode()).decode() in received
    assert quote(SECRETS["odd"], safe="") in received

    # A body big enough to go to the cache folder, with the secret all through it.
    big = {
        "method": "POST",
        "url": f"{target.url}/echo",
        "body": {"type": "text", "content": (ref("plain") + " filler\n") * 40_000},
        "auth": {"type": "none"},
    }
    out = keep(d.call("api_send", {"request": big}, "ui"))
    assert isinstance(out, Completed)
    assert out.output["response"]["body_path"]  # type: ignore[index,call-overload]

    # Sends that fail after the secret is resolved.
    target.clear()
    refused = {**everywhere("plain", "http://127.0.0.1:9")}
    fails("api_send", {"request": refused}, "ui", "request_failed")
    through_approval("api_send", {"request": refused}, error="request_failed")
    slow = {**everywhere("odd", target.url), "settings": {"timeout_seconds": 0.2}}
    slow["url"] = f"{target.url}/slow?seconds=5&k={ref('odd')}"
    slow["method"] = "GET"
    slow["body"] = {"type": "none"}
    fails("api_send", {"request": slow}, "cli", "request_timed_out")
    loop = {"url": f"{target.url}/redirect-loop?k={ref('quoted')}", "auth": {"type": "none"}}
    fails("api_send", {"request": loop}, "ui", "too_many_redirects")
    crossing = {
        "method": "POST",
        "url": f"{target.url}/redirect-to?status=307&url={target.other_host()}/echo",
        "body": {"type": "json", "content": json.dumps({"k": ref("plain")})},
    }
    fails("api_send", {"request": crossing}, "ui", "secret_host_not_allowed")
    through_approval("api_send", {"request": crossing}, error="secret_host_not_allowed")

    # Sends that are refused before anything goes out.
    before = len(target.hits)
    elsewhere = everywhere("plain", target.other_host())
    for actor in ("ui", "cli"):
        fails("api_send", {"request": elsewhere}, actor, "secret_host_not_allowed")
    through_approval("api_send", {"request": elsewhere}, error="secret_host_not_allowed")
    header = {"url": f"{target.url}/echo", "headers": [{"name": "X-K", "value": ref("broken")}]}
    fails("api_send", {"request": header}, "ui", "invalid_header")
    through_approval("api_send", {"request": header}, error="invalid_header")
    bearer = {"url": f"{target.url}/echo", "auth": {"type": "bearer", "token": ref("broken")}}
    fails("api_send", {"request": bearer}, "ui", "invalid_header")
    bad_url = {"url": f"http://{ref('quoted')}:notaport/"}
    fails("api_send", {"request": bad_url}, "ui", "invalid_url")
    bad_graphql = {
        "method": "POST",
        "url": f"{target.url}/echo",
        "body": {"type": "graphql", "query": "{ a }", "variables": '{"k": ' + ref("quoted")},
    }
    fails("api_send", {"request": bad_graphql}, "ui", "invalid_body")
    missing = {**everywhere("plain", target.url), "headers": [{"name": "X", "value": "{{nope}}"}]}
    fails("api_send", {"request": missing}, "ui", "variable_not_found")
    assert len(target.hits) == before

    # An MCP client that leaves the secrets out, with network allowed for the session.
    d.allowances.grant("network", "ui")
    fails(
        "api_send_saved",
        {"request": "leak/inherits", "environment": "env"},
        MCP,
        "secret_not_declared",
    )
    assert isinstance(
        keep(d.call("api_send", {"request": everywhere("odd", target.url)}, MCP)), Pending
    )

    # A send cancelled part-way.
    slow["settings"] = {"timeout_seconds": 30}
    running = keep(d.call("api_send", {"request": slow, "wait_seconds": 0.2}, "ui"))
    assert isinstance(running, Completed) and running.output["status"] == "running"
    keep(d.call("api_cancel_send", {"send_id": running.output["send_id"]}, MCP))

    # Everything an MCP client can read afterwards.
    history = keep(d.call("api_history", {"limit": 200}, MCP))
    assert isinstance(history, Completed)
    ids = [item.id for item in HistoryOut.model_validate(history.output).sends]
    assert len(ids) > 25
    for send_id in ids:
        for actor in ("ui", MCP):
            keep(d.call("api_get_response", {"send_id": send_id, "raw": True}, actor))
            keep(d.call("api_send_status", {"send_id": send_id}, actor))
    for path in ("leak/inherits", "leak/digest"):
        keep(d.call("api_read_request", {"request": path, "environment": "env"}, MCP))
    keep(d.call("api_list_environments", {"collection": "leak"}, MCP))
    keep(d.call("api_list_collections", {}, MCP))
    returned.extend(a.model_dump_json() for a in d.approvals.list())
    returned.extend(e.model_dump_json() for e in d.audit.read())
    for send_id in ids:
        returned.append(engine.history.get(send_id).model_dump_json())
        returned.append(engine.history.read_body(send_id).decode("utf-8", errors="replace"))

    time.sleep(0.1)  # let the cancelled job finish writing
    assert len(returned) > 150
    for text in returned:
        for needle in NEEDLES:
            assert needle not in text, (needle, text[:300])

    assert d.audit.verify().ok
    written = [p for p in workspace.root.rglob("*") if p.is_file()]
    assert any(p.suffix == ".body" and "cache" in p.parts for p in written)
    assert any(p.name == "history.sqlite" for p in written)
    assert any(workspace.approvals_dir in p.parents for p in written)
    for path in written:
        data = path.read_bytes()
        for needle in NEEDLES:
            assert needle.encode() not in data, (needle, path)

    for record in caplog.records:
        message = record.getMessage()
        for needle in NEEDLES:
            assert needle not in message, (needle, record.name, message[:300])


def test_a_secret_echoed_across_two_chunks_is_still_replaced(
    workspace: Workspace, target: TestServer, tmp_path: Path
) -> None:
    from stelle.api.engine import Scrubber

    value = SECRETS["plain"]
    data = (b"x" * 1000 + value.encode() + b"y" * 1000) * 3
    for size in (1, 7, len(value) - 1, len(value), len(value) + 1, 1024):
        scrubber = Scrubber({value: "secret:plain"})
        out = b"".join(scrubber.feed(data[i : i + size]) for i in range(0, len(data), size))
        out += scrubber.flush()
        assert out == data.replace(value.encode(), b"secret:plain"), size


# OAuth 2.0 tokens, SigV4 keys and credentials written out in files (STL-12)

AWS_KEY = "AKIDLEAKTEST0042"
AWS_SECRET = "aws-leak-secret-Fh3Ns8Qp"
AWS_TOKEN = "aws-leak-session-Bv5Yt2"
WRITTEN = {
    "header": "written-header-Gt6Lm1",
    "api_key": "written-apikey-Wd2Xc9",
    "url": "written-url-Np4Rs7",
}


def test_tokens_keys_and_written_out_credentials_go_nowhere_else(
    workspace: Workspace,
    target: TestServer,
    write: Write,
    caplog: pytest.LogCaptureFixture,
) -> None:
    import httpx

    from stelle.server.api_routes import callback_url
    from stelle.server.app import create_app
    from stelle.server.auth import Credentials
    from tests.api import oauth_server, server

    caplog.set_level(logging.DEBUG)
    store = KeyringStore(InMemoryKeyring())
    store.set("client", oauth_server.CLIENT_SECRET)
    store.set("aws_key", AWS_KEY)
    store.set("aws_secret", AWS_SECRET)
    store.set("aws_token", AWS_TOKEN)
    settings = workspace.load_settings()
    settings.audit.log_ui_and_cli = True
    d = Dispatcher(workspace, settings=settings, secrets=Secrets(store), registry=default_registry)
    engine = engine_for(d._context(Actor.parse("ui")))  # pyright: ignore[reportPrivateUsage]
    for name in ("client", "aws_key", "aws_secret", "aws_token"):
        engine.hosts.set(name, ["127.0.0.1"], "ui")

    returned: list[str] = []

    def keep(value: Any) -> Any:
        if isinstance(value, StelleError):
            returned.extend([value.message, str(value)])
        elif isinstance(value, BaseModel):
            returned.append(value.model_dump_json())
        else:
            returned.append(json.dumps(value, default=str))
        return value

    with oauth_server.running() as provider:
        for grant, extra in (
            ("client_credentials", ""),
            ("authorization_code", f"  authorization_url: {provider.url}/authorize\n"),
        ):
            folder = "cc" if grant == "client_credentials" else "pkce"
            write(
                f"{folder}/collection.yaml",
                f"auth:\n  type: oauth2\n  grant: {grant}\n{extra}"
                f"  token_url: {provider.url}/token\n  client_id: {oauth_server.CLIENT_ID}\n"
                '  client_secret: "{{secret:client}}"\n',
            )
            # The API echoes the token back; the provider's own checks it.
            write(f"{folder}/echo.yaml", f"method: POST\nurl: {target.url}/echo\n")
            write(f"{folder}/me.yaml", f"url: {provider.url}/api/me\n")

        def make(port: int) -> Any:
            return create_app(workspace, settings, d, credentials=Credentials(), port=port)

        with server.running(make=make) as stelle:
            started = keep(
                engine.start_login("pkce/me", None, Actor.parse("cli"), callback_url(stelle.port))
            )
            with httpx.Client(follow_redirects=True, trust_env=False) as browser:
                keep(browser.get(started.authorization_url).text)
                keep(browser.get(f"{stelle.url}/oauth/callback?state=nope&code=x").text)
            keep(engine.logins.status(started.login_id))

        for folder in ("cc", "pkce"):
            for actor in ("ui", "cli"):
                for path in ("me", "echo"):
                    keep(d.call("api_send_saved", {"request": f"{folder}/{path}"}, actor))
            uses = keep(d.call("api_read_request", {"request": f"{folder}/echo"}, MCP))
            pending = keep(
                d.call(
                    "api_send_saved",
                    {"request": f"{folder}/echo", "uses": uses.output["uses"]},
                    MCP,
                )
            )
            keep(d.approve(pending.approval_id, "ui"))
            provider.expire_all()  # refreshed before the next send
            keep(d.call("api_send_saved", {"request": f"{folder}/me"}, "ui"))
            provider.forget_all()  # a 401, then a new token and one retry
            keep(d.call("api_send_saved", {"request": f"{folder}/me"}, "cli"))
            keep(engine.oauth.statuses())

        # SigV4, with a session token, to the echo server.
        write(
            "aws/collection.yaml",
            "auth:\n  type: aws_sigv4\n"
            '  access_key: "{{secret:aws_key}}"\n  secret_key: "{{secret:aws_secret}}"\n'
            '  session_token: "{{secret:aws_token}}"\n  region: eu-west-2\n  service: s3\n',
        )
        write(
            "aws/put.yaml",
            f"method: PUT\nurl: {target.url}/echo\nbody:\n  type: text\n  content: hi\n",
        )
        for actor in ("ui", "cli"):
            keep(d.call("api_send_saved", {"request": "aws/put"}, actor))
        uses = keep(d.call("api_read_request", {"request": "aws/put"}, MCP))
        pending = keep(
            d.call("api_send_saved", {"request": "aws/put", "uses": uses.output["uses"]}, MCP)
        )
        keep(d.approve(pending.approval_id, "ui"))

        # Credentials written out in a request file.
        write(
            "lit/collection.yaml",
            "name: Literal\n",
        )
        write(
            "lit/echo.yaml",
            f"method: POST\nurl: {target.url}/echo?token={WRITTEN['url']}\n"
            f"headers:\n  - name: Authorization\n    value: Bearer {WRITTEN['header']}\n"
            f"auth:\n  type: api_key\n  key: X-Key\n  value: {WRITTEN['api_key']}\n",
        )
        for actor in ("ui", "cli"):
            keep(d.call("api_send_saved", {"request": "lit/echo"}, actor))
        d.allowances.grant("network", "ui")
        keep(d.call("api_send_saved", {"request": "lit/echo"}, MCP))
        read = keep(d.call("api_read_request", {"request": "lit/echo"}, MCP))
        definition = read.output["request"]
        definition.pop("id", None)
        definition["name"] = "Renamed"
        keep(d.call("api_request_diff", {"request": "lit/echo", "definition": definition}, MCP))
        pending = keep(
            d.call("api_save_request", {"request": "lit/echo", "definition": definition}, MCP)
        )
        keep(d.approve(pending.approval_id, "ui"))

        history = keep(d.call("api_history", {"limit": 200}, MCP))
        for item in history.output["sends"]:
            keep(d.call("api_get_response", {"send_id": item["id"], "raw": True}, MCP))
            keep(engine.history.get(item["id"]))
        returned.extend(a.model_dump_json() for a in d.approvals.list())
        returned.extend(e.model_dump_json() for e in d.audit.read())

        needles = [
            *provider.issued(),
            oauth_server.CLIENT_SECRET,
            AWS_SECRET,
            AWS_TOKEN,
            *WRITTEN.values(),
        ]
        assert len(provider.issued()) >= 8
        assert provider.grants().count("refresh_token") >= 2
        assert "authorization_code" in provider.grants()

    # The values did go out, or this proves nothing.
    received = json.dumps(target.hits)
    for value in (AWS_TOKEN, *WRITTEN.values()):
        assert value in received, value

    for text in returned:
        for needle in needles:
            assert needle not in text, (needle, text[:300])
    signatures = [
        h[1].rsplit("Signature=", 1)[1]
        for hit in target.hits
        for h in hit["headers"]
        if h[0] == "authorization" and "Signature=" in h[1]
    ]
    assert signatures
    for text in returned:
        for signature in signatures:
            assert signature not in text
    for path in (p for p in workspace.root.rglob("*") if p.is_file()):
        if path.parts[-3:-1] == ("collections", "lit"):
            continue  # the file holds what the user wrote in it
        data = path.read_bytes()
        for needle in needles:
            assert needle.encode() not in data, (needle, path)
    for record in caplog.records:
        message = record.getMessage()
        for needle in needles:
            assert needle not in message, (needle, record.name, message[:300])


# Credentials in an import source (STL-11)


def test_credentials_in_an_import_source_go_nowhere(
    dispatcher: Dispatcher,
    workspace: Workspace,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Every fixture holds credentials. After importing each one, from the user and from
    an MCP client, none is in a file, a result, an approval, the audit log or a log."""
    from tests.api.importing import CREDENTIALS, FIXTURES

    caplog.set_level(logging.DEBUG)
    d = dispatcher
    d.settings.audit.log_ui_and_cli = True
    sources = workspace.root / "sources"
    shutil.copytree(FIXTURES, sources)
    every: list[tuple[str, list[str]]] = [
        ("postman.json", ["sources/postman.environment.json"]),
        ("bruno", []),
        ("insomnia-v4.json", []),
        ("insomnia-v5.yaml", []),
        ("openapi-3.0.yaml", []),
        ("openapi-3.1.json", []),
        ("curl-bash.sh", []),
        ("curl-cmd.txt", []),
        ("curl-urlencode.sh", []),
    ]
    returned: list[str] = []

    def keep(value: BaseModel | StelleError) -> Any:
        returned.append(value.model_dump_json() if isinstance(value, BaseModel) else str(value))
        return value

    for index, (name, env_files) in enumerate(every):
        args: dict[str, Any] = {"path": f"sources/{name}", "environment_files": env_files}
        preview = keep(d.call("api_import_preview", args, MCP))
        assert isinstance(preview, Completed)
        pending = keep(d.call("api_import", {**args, "creates": preview.output["requests"]}, MCP))
        assert isinstance(pending, Pending)
        keep(d.approvals.approve(pending.approval_id, "ui"))
        keep(d.call("api_import", {**args, "name": f"again {index}"}, "ui"))
    for name in ("curl-bash.sh", "curl-cmd.txt", "curl-urlencode.sh"):
        command = (FIXTURES / name).read_text()
        for actor in (MCP, "cli"):
            result = keep(d.call("api_import", {"curl": command, "name": f"{actor} {name}"}, actor))
            if isinstance(result, Pending):
                keep(d.approvals.approve(result.approval_id, "ui"))
        try:
            d.call("api_import", {"curl": command, "into": "missing"}, MCP)
        except StelleError as exc:
            keep(exc)
    listing = keep(d.call("api_list_collections", {}, MCP))
    assert isinstance(listing, Completed)
    collections: list[dict[str, Any]] = listing.output["collections"]  # type: ignore[assignment]
    paths = [r["path"] for c in collections for r in _requests(c)]
    assert len(paths) > 40
    for path in paths:
        for format in ("curl", "httpx", "go"):
            for actor in ("ui", MCP):
                try:
                    keep(d.call("api_export_code", {"request": path, "format": format}, actor))
                except StelleError as exc:  # a variable with no value, say
                    keep(exc)
    returned.extend(a.model_dump_json() for a in d.approvals.list())
    returned.extend(e.model_dump_json() for e in d.audit.read())

    for text in returned:
        for value in CREDENTIALS:
            assert value not in text, (value, text[:300])
    for path in workspace.root.rglob("*"):
        if path.is_file() and sources not in path.parents:
            data = path.read_bytes()
            for value in CREDENTIALS:
                assert value.encode() not in data, (value, path)
    for record in caplog.records:
        for value in CREDENTIALS:
            assert value not in record.getMessage(), (value, record.name)


def _requests(collection: dict[str, Any]) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = list(collection.get("requests", []))
    for folder in collection.get("folders", []):
        found.extend(_requests(folder))
    return found
