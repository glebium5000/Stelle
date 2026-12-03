"""A secret a request sends must reach the server and nothing else.

Each secret goes out in every place a request can hold one, to a server that echoes
all of it back. Then everything Stelle returned, wrote or logged is searched for the
value, plain and in the encodings it travels in.
"""

import base64
import json
import logging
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
