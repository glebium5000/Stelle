"""The API actions through the dispatcher, as HTTP, CLI and MCP will call them."""

import hashlib
import json
import time
from typing import Any

import pytest

from stelle.api.engine import ApiEngine
from stelle.api.schema import (
    MCP_MAX_CHARS,
    MCP_MAX_ITEMS,
    HistoryOut,
    ListCollectionsOut,
    ListEnvironmentsOut,
    ReadRequestOut,
    SaveRequestOut,
    SendOut,
)
from stelle.core.actions import ActionClass
from stelle.core.actions import registry as default_registry
from stelle.core.approvals import ApprovalStatus
from stelle.core.audit import AuditFilter
from stelle.core.dispatcher import Completed, Dispatcher, Pending
from stelle.core.errors import StelleError
from stelle.core.workspace import Workspace
from tests.api.conftest import Write, allow
from tests.api.server import TestServer
from tests.core.helpers import SECRET_NAME, SECRET_VALUE

ACTIONS = {
    "api_list_collections": "read",
    "api_read_request": "read",
    "api_list_environments": "read",
    "api_history": "read",
    "api_get_response": "read",
    "api_send_status": "read",
    "api_cancel_send": "read",
    "api_request_diff": "read",
    "api_send_saved": "network",
    "api_send": "network",
    "api_save_request": "write",
    # STL-11
    "api_import_preview": "read",
    "api_import": "write",
    "api_export_code": "read",
    # STL-13
    "api_create_collection": "write",
    "api_create_folder": "write",
    "api_rename_item": "write",
    "api_move_item": "write",
    "api_duplicate_request": "write",
    "api_delete_item": "destructive",
    "api_save_environment": "write",
    "api_delete_environment": "destructive",
    "api_list_cookies": "read",
    "api_clear_cookies": "write",
}
ACTORS = ["ui", "cli", "mcp:test"]
REF = f"secret:{SECRET_NAME}"
MCP = "mcp:test"


def _ok(result: Completed | Pending) -> Any:
    """The output as the action's output model. The dispatcher returns redacted JSON."""
    assert isinstance(result, Completed), result
    return default_registry.get(result.action).output_model.model_validate(result.output)


def _approved(dispatcher: Dispatcher, result: Completed | Pending) -> Any:
    """Approve a pending call and return the approval."""
    assert isinstance(result, Pending), result
    approval = dispatcher.approve(result.approval_id, "ui")
    assert approval.status == ApprovalStatus.APPROVED
    return approval


def test_registered_with_classes_and_descriptions() -> None:
    registered = {name for name in default_registry.names() if name.startswith("api_")}
    assert registered == set(ACTIONS)
    for name, klass in ACTIONS.items():
        spec = default_registry.get(name)
        assert spec.action_class == ActionClass(klass)
        doc = spec.func.__doc__ or ""
        assert len(doc.strip()) > 80, f"{name} needs a description for MCP clients"


def test_there_is_no_action_for_secret_hosts() -> None:
    for name in default_registry.names():
        assert "host" not in name


# Reading


@pytest.mark.parametrize("actor", ACTORS)
def test_reads_run_without_asking(
    dispatcher: Dispatcher, collection: str, target: TestServer, actor: str
) -> None:
    sent: SendOut = _ok(
        dispatcher.call("api_send_saved", {"request": "demo/echo", "environment": "local"}, "ui")
    )
    calls: list[tuple[str, dict[str, Any]]] = [
        ("api_list_collections", {}),
        ("api_read_request", {"request": "demo/echo"}),
        ("api_list_environments", {"collection": "demo"}),
        ("api_history", {}),
        ("api_get_response", {"send_id": sent.send_id}),
        ("api_send_status", {"send_id": sent.send_id}),
        ("api_cancel_send", {"send_id": sent.send_id}),
        ("api_request_diff", {"request": "demo/new", "definition": {"url": "/new"}}),
    ]
    for name, args in calls:
        assert isinstance(dispatcher.call(name, args, actor), Completed), name


def test_list_collections(dispatcher: Dispatcher, collection: str, target: TestServer) -> None:
    out: ListCollectionsOut = _ok(dispatcher.call("api_list_collections", {}, MCP))
    (demo,) = out.collections
    assert demo.name == "demo"
    assert demo.title == "Demo"
    assert demo.base_url == target.url
    assert demo.environments == ["local"]
    assert [(r.path, r.id, r.method, r.url) for r in demo.requests] == [
        ("demo/echo", "req_0123456789ab", "POST", "/echo")
    ]
    assert [(f.name, f.path) for f in demo.folders] == [("Secure", "demo/secure")]
    assert demo.folders[0].requests[0].path == "demo/secure/whoami"


def test_read_request_gives_the_file_and_the_secrets_a_send_would_use(
    dispatcher: Dispatcher, collection: str
) -> None:
    out: ReadRequestOut = _ok(
        dispatcher.call("api_read_request", {"request": "demo/secure/whoami"}, MCP)
    )
    assert out.path == "demo/secure/whoami"
    assert out.request.id == "req_aaaaaaaaaaaa"
    assert out.request.url == "/echo"
    assert out.uses == [REF]  # from the folder's auth
    assert out.problem is None

    by_id: ReadRequestOut = _ok(
        dispatcher.call("api_read_request", {"request": "req_0123456789ab"}, MCP)
    )
    assert by_id.path == "demo/echo"
    assert by_id.request.headers[0].value == "{{greeting}}"
    assert by_id.uses == []
    assert by_id.problem is not None and "{{who}}" in by_id.problem

    with_env: ReadRequestOut = _ok(
        dispatcher.call("api_read_request", {"request": "demo/echo", "environment": "local"}, MCP)
    )
    assert with_env.problem is None


def test_read_request_shows_references_and_hides_written_out_passwords(
    dispatcher: Dispatcher, collection: str, write: Write
) -> None:
    write("demo/ref.yaml", 'url: /echo\nauth:\n  type: bearer\n  token: "{{secret:db_pass}}"\n')
    write("demo/lit.yaml", "url: /echo\nauth:\n  type: bearer\n  token: written-out-token\n")
    ref: ReadRequestOut = _ok(dispatcher.call("api_read_request", {"request": "demo/ref"}, "ui"))
    assert ref.request.auth.model_dump() == {"type": "bearer", "token": "{{secret:db_pass}}"}
    assert ref.written_out == []
    for actor in ACTORS:
        result = dispatcher.call("api_read_request", {"request": "demo/lit"}, actor)
        assert isinstance(result, Completed)
        assert result.output["request"]["auth"]["token"] == "[redacted]"  # type: ignore[index,call-overload]
        assert "written-out-token" not in json.dumps(result.output)
        assert result.output["written_out"] == [  # type: ignore[index,call-overload]
            {"field": "auth.token", "label": "the auth's token"}
        ]


def test_list_environments(dispatcher: Dispatcher, collection: str, write: Write) -> None:
    write(
        "demo/environments/prod.yaml",
        """
        name: Production
        variables:
          key: "{{secret:api_key}}"
          other: secret:db_pass
          api_token: written-out
        """,
    )
    write("demo/environments/broken.yaml", "variables: [\n")
    result = dispatcher.call("api_list_environments", {"collection": "demo"}, MCP)
    out: ListEnvironmentsOut = _ok(result)
    by_name = {e.name: e for e in out.environments}
    assert sorted(by_name) == ["broken", "local", "prod"]
    assert by_name["local"].title == "Local"
    assert by_name["local"].variables == {"greeting": "hi", "who": "world"}
    assert by_name["prod"].title == "Production"
    assert by_name["prod"].variables == {
        "key": "{{secret:api_key}}",
        "other": "secret:db_pass",
        "api_token": "[redacted]",
    }
    assert by_name["broken"].error is not None

    with pytest.raises(StelleError) as caught:
        dispatcher.call("api_list_environments", {"collection": "nope"}, MCP)
    assert caught.value.code == "collection_not_found"


# Sending as the user


@pytest.mark.parametrize("actor", ["ui", "cli"])
def test_the_user_sends_without_being_asked(
    dispatcher: Dispatcher, collection: str, target: TestServer, engine: ApiEngine, actor: str
) -> None:
    allow(engine, SECRET_NAME, "127.0.0.1")
    saved: SendOut = _ok(
        dispatcher.call("api_send_saved", {"request": "demo/echo", "environment": "local"}, actor)
    )
    assert saved.status == "done"
    assert saved.response is not None and saved.response.status == 200
    assert saved.response.body_text is not None
    assert json.loads(saved.response.body_text)["json"] == {"hello": "world"}
    assert saved.request is not None and saved.request.method == "POST"
    assert saved.timing is not None and saved.timing.total_ms > 0

    with_secret: SendOut = _ok(
        dispatcher.call("api_send_saved", {"request": "demo/secure/whoami"}, actor)
    )
    assert with_secret.uses == [REF]
    assert dict(target.hits[-1]["headers"])["authorization"] == f"Bearer {SECRET_VALUE}"

    adhoc: SendOut = _ok(
        dispatcher.call(
            "api_send",
            {"request": {"method": "PUT", "url": "/echo?x={{greeting}}"}, "collection": "demo"},
            actor,
        )
    )
    assert adhoc.response is not None and adhoc.response.status == 200
    assert adhoc.request is not None and adhoc.request.url == f"{target.url}/echo?x=hello"
    history: HistoryOut = _ok(dispatcher.call("api_history", {}, actor))
    assert [item.actor for item in history.sends] == [actor] * 3


def test_a_failed_send_is_an_error_with_its_code(dispatcher: Dispatcher, collection: str) -> None:
    with pytest.raises(StelleError) as caught:
        dispatcher.call("api_send", {"request": {"url": "http://127.0.0.1:9/x"}}, "ui")
    assert caught.value.code == "request_failed"
    history: HistoryOut = _ok(dispatcher.call("api_history", {}, "ui"))
    assert history.sends[0].outcome == "failed"
    stored: SendOut = _ok(
        dispatcher.call("api_get_response", {"send_id": history.sends[0].id}, "ui")
    )
    assert stored.status == "failed"
    assert stored.error is not None and stored.error.code == "request_failed"


def test_arguments_are_checked(dispatcher: Dispatcher, collection: str) -> None:
    for name, args in [
        ("api_send", {"request": {"url": "http://x", "method": "NOT A METHOD"}}),
        ("api_send", {"request": {"url": "http://x"}, "uses": ["db_pass"]}),
        ("api_send_saved", {"request": "demo/echo", "wait_seconds": 9999}),
        ("api_history", {"limit": 0}),
        ("api_save_request", {"request": "demo/x", "definition": {"url": "/", "bogus": 1}}),
    ]:
        with pytest.raises(StelleError) as caught:
            dispatcher.call(name, args, "ui")
        assert caught.value.code == "invalid_arguments", name


# Sending as an MCP client


def test_an_mcp_send_without_a_secret_asks_unless_network_is_allowed(
    dispatcher: Dispatcher, collection: str, target: TestServer
) -> None:
    args = {"request": "demo/echo", "environment": "local"}
    pending = dispatcher.call("api_send_saved", args, MCP)
    assert isinstance(pending, Pending)
    assert pending.summary == "Send demo/echo in local"
    assert target.hits == []

    approval = _approved(dispatcher, pending)
    assert approval.error is None
    assert approval.result is not None and approval.result["status"] == "done"
    assert len(target.hits) == 1

    adhoc = dispatcher.call("api_send", {"request": {"url": f"{target.url}/echo"}}, MCP)
    assert isinstance(adhoc, Pending)
    assert adhoc.summary == f"Send GET {target.url}/echo"
    dispatcher.reject(adhoc.approval_id, "ui")
    assert len(target.hits) == 1

    dispatcher.allowances.grant("network", "ui")
    for name, call_args in [
        ("api_send_saved", args),
        ("api_send", {"request": {"url": f"{target.url}/echo"}}),
    ]:
        out: SendOut = _ok(dispatcher.call(name, call_args, MCP))
        assert out.status == "done"
    assert len(target.hits) == 3
    entry = dispatcher.audit.read(AuditFilter(tool="api_send"))[-1]
    assert entry.approval == {"decision": "allowed_for_session"}


@pytest.mark.parametrize("network_allowed", [False, True])
def test_an_mcp_send_with_a_secret_always_asks(
    dispatcher: Dispatcher,
    collection: str,
    target: TestServer,
    engine: ApiEngine,
    network_allowed: bool,
) -> None:
    allow(engine, SECRET_NAME, "127.0.0.1")
    if network_allowed:
        dispatcher.allowances.grant("network", "ui")

    # A secret named in the request itself.
    inline = dispatcher.call(
        "api_send",
        {
            "request": {
                "url": f"{target.url}/echo",
                "headers": [{"name": "X-Key", "value": "{{secret:" + SECRET_NAME + "}}"}],
            }
        },
        MCP,
    )
    assert isinstance(inline, Pending)
    assert inline.summary == f"Send GET {target.url}/echo with {REF}"
    assert dispatcher.approval_status(inline.approval_id).args["uses"] == [REF]

    # A secret the saved request inherits, named in `uses`.
    saved = dispatcher.call("api_send_saved", {"request": "demo/secure/whoami", "uses": [REF]}, MCP)
    assert isinstance(saved, Pending)
    assert saved.summary == f"Send demo/secure/whoami with {REF}"
    assert target.hits == []

    for pending, name in ((inline, "x-key"), (saved, "authorization")):
        approval = _approved(dispatcher, pending)
        assert approval.error is None, approval.error
        assert approval.result is not None and approval.result["status"] == "done"
        assert SECRET_VALUE in target.sent(-1)[name]
        assert SECRET_VALUE not in approval.model_dump_json()
    assert len(target.hits) == 2


@pytest.mark.parametrize("network_allowed", [False, True])
def test_an_mcp_send_that_leaves_a_secret_out_of_uses_is_refused(
    dispatcher: Dispatcher,
    collection: str,
    target: TestServer,
    engine: ApiEngine,
    write: Write,
    network_allowed: bool,
) -> None:
    allow(engine, SECRET_NAME, "127.0.0.1")
    write("demo/environments/keyed.yaml", f"variables:\n  greeting: {REF}\n  who: x\n")
    calls: list[tuple[str, dict[str, Any]]] = [
        ("api_send_saved", {"request": "demo/secure/whoami"}),
        ("api_send_saved", {"request": "demo/secure/whoami", "uses": ["secret:api_key"]}),
        ("api_send_saved", {"request": "demo/echo", "environment": "keyed"}),
        ("api_send", {"request": {"url": "/echo"}, "collection": "demo", "environment": "keyed"}),
        (
            "api_send",
            {
                "request": {"url": "/echo", "headers": [{"name": "X", "value": "{{greeting}}"}]},
                "collection": "demo",
                "environment": "keyed",
            },
        ),
    ]
    if network_allowed:
        dispatcher.allowances.grant("network", "ui")
    for name, args in calls[:3] + calls[4:]:
        if network_allowed and "uses" not in args:
            with pytest.raises(StelleError) as caught:
                dispatcher.call(name, args, MCP)
            error_code, message = caught.value.code, caught.value.message
        else:
            approval = _approved(dispatcher, dispatcher.call(name, args, MCP))
            assert approval.error is not None
            error_code, message = approval.error.code, approval.error.message
        assert error_code == "secret_not_declared", (name, args)
        assert f'"{REF}"' in message
        assert "Nothing was sent" in message
    assert target.hits == []
    assert engine.history.search()[0] == 0

    # An environment that sets a secret the request doesn't use changes nothing.
    dispatcher.allowances.grant("network", "ui")
    unused: SendOut = _ok(dispatcher.call(*calls[3], MCP))
    assert unused.status == "done" and unused.uses == []


@pytest.mark.parametrize("actor", ACTORS)
@pytest.mark.parametrize("network_allowed", [False, True])
def test_a_secret_is_never_sent_to_a_host_off_its_list(
    dispatcher: Dispatcher,
    collection: str,
    target: TestServer,
    engine: ApiEngine,
    actor: str,
    network_allowed: bool,
) -> None:
    if network_allowed:
        dispatcher.allowances.grant("network", "ui")
    calls: list[tuple[str, dict[str, Any]]] = [
        ("api_send_saved", {"request": "demo/secure/whoami", "uses": [REF]}),
        (
            "api_send",
            {
                "request": {
                    "url": f"{target.url}/echo",
                    "auth": {"type": "bearer", "token": REF},
                }
            },
        ),
    ]
    for hosts in ([], ["localhost", "*.example.com", "127.0.0.2"]):
        allow(engine, SECRET_NAME, *hosts)
        for name, args in calls:
            if actor == MCP:
                approval = _approved(dispatcher, dispatcher.call(name, args, actor))
                assert approval.error is not None
                code, message = approval.error.code, approval.error.message
            else:
                with pytest.raises(StelleError) as caught:
                    dispatcher.call(name, args, actor)
                code, message = caught.value.code, caught.value.message
            assert code == "secret_host_not_allowed"
            assert REF in message and "127.0.0.1" in message
            assert SECRET_VALUE not in message
    assert target.hits == []
    assert engine.history.search()[0] == 0


def test_an_mcp_client_cannot_widen_a_secrets_hosts(
    dispatcher: Dispatcher, collection: str, write: Write, engine: ApiEngine
) -> None:
    # Nothing a collection file says changes the lists.
    write(
        "demo/collection.yaml",
        "name: Demo\nbase_url: http://127.0.0.1:1\nvariables:\n  hosts: 127.0.0.1\n",
    )
    with pytest.raises(StelleError) as caught:
        engine.hosts.set(SECRET_NAME, ["127.0.0.1"], MCP)
    assert caught.value.code == "approval_not_allowed"
    assert engine.hosts.all() == {}


# What MCP clients get back


def test_mcp_results_hide_sensitive_headers(
    dispatcher: Dispatcher, collection: str, target: TestServer
) -> None:
    dispatcher.allowances.grant("network", "ui")
    args = {
        "request": {
            "url": "/cookies/set?session=abc123",
            "headers": [
                {"name": "Authorization", "value": "Bearer literal-token"},
                {"name": "Cookie", "value": "old=1"},
                {"name": "Proxy-Authorization", "value": "Basic cHJveHk="},
                {"name": "X-Plain", "value": "shown"},
            ],
        },
        "collection": "demo",
    }
    mcp: SendOut = _ok(dispatcher.call("api_send", args, MCP))
    assert mcp.request is not None and mcp.response is not None
    sent = {h.name.lower(): h.value for h in mcp.request.headers}
    assert sent["authorization"] == "[redacted]"
    assert sent["cookie"] == "[redacted]"
    assert sent["proxy-authorization"] == "[redacted]"
    assert sent["x-plain"] == "shown"
    received = {h.name.lower(): h.value for h in mcp.response.headers}
    assert received["set-cookie"] == "[redacted]"
    assert received["content-type"] == "application/json"

    again: SendOut = _ok(dispatcher.call("api_get_response", {"send_id": mcp.send_id}, MCP))
    assert again.request is not None and again.response is not None
    assert {h.value for h in again.request.headers if h.name.lower() == "cookie"} == {"[redacted]"}
    assert {h.value for h in again.response.headers if h.name.lower() == "set-cookie"} == {
        "[redacted]"
    }

    ui: SendOut = _ok(dispatcher.call("api_get_response", {"send_id": mcp.send_id}, "ui"))
    assert ui.request is not None and ui.response is not None
    shown = {h.name.lower(): h.value for h in ui.request.headers}
    # A credential written out in full isn't kept in the history for anyone.
    assert shown["authorization"] == "Bearer [redacted]"
    assert shown["x-plain"] == "shown"
    assert "abc123" in {h.name.lower(): h.value for h in ui.response.headers}["set-cookie"]


def test_mcp_results_cut_long_arrays_and_say_so(
    dispatcher: Dispatcher, collection: str, target: TestServer
) -> None:
    dispatcher.allowances.grant("network", "ui")
    args = {"request": {"url": f"{target.url}/json-array?n=500"}}
    mcp: SendOut = _ok(dispatcher.call("api_send", args, MCP))
    assert mcp.response is not None and mcp.response.body_text is not None
    rows = json.loads(mcp.response.body_text)
    assert len(rows) == MCP_MAX_ITEMS
    assert rows[-1] == {"n": MCP_MAX_ITEMS - 1}
    note = mcp.response.body_note or ""
    assert "1 array was cut to the first 200 items" in note
    assert mcp.send_id in note and "raw" in note
    assert len(mcp.response.body_text) <= MCP_MAX_CHARS

    ui: SendOut = _ok(dispatcher.call("api_send", args, "ui"))
    assert ui.response is not None and ui.response.body_text is not None
    assert len(json.loads(ui.response.body_text)) == 500
    assert ui.response.body_note is None


def test_mcp_results_cap_the_body_and_api_get_response_reads_on(
    dispatcher: Dispatcher, collection: str, target: TestServer
) -> None:
    dispatcher.allowances.grant("network", "ui")
    args = {"request": {"url": f"{target.url}/json-array?n=5000"}}
    mcp: SendOut = _ok(dispatcher.call("api_send", args, MCP))
    whole = json.dumps([{"n": index} for index in range(5000)], separators=(",", ":"))

    pieces: list[str] = []
    offset = 0
    while True:
        page: SendOut = _ok(
            dispatcher.call(
                "api_get_response", {"send_id": mcp.send_id, "raw": True, "offset": offset}, MCP
            )
        )
        assert page.response is not None and page.response.body_text is not None
        assert len(page.response.body_text) <= MCP_MAX_CHARS
        pieces.append(page.response.body_text)
        offset += len(page.response.body_text)
        if offset >= len(whole):
            assert page.response.body_note is None
            break
        assert f"offset {offset}" in (page.response.body_note or "")
    assert "".join(pieces) == whole
    assert len(pieces) == -(-len(whole) // MCP_MAX_CHARS)


def test_mcp_results_cap_plain_text(
    dispatcher: Dispatcher, collection: str, target: TestServer
) -> None:
    dispatcher.allowances.grant("network", "ui")
    args = {"request": {"url": f"{target.url}/large-text"}}
    mcp: SendOut = _ok(dispatcher.call("api_send", args, MCP))
    assert mcp.response is not None and mcp.response.body_text is not None
    assert len(mcp.response.body_text) == MCP_MAX_CHARS
    assert "characters 0 to 20,000 of" in (mcp.response.body_note or "")
    assert mcp.response.size_bytes > MCP_MAX_CHARS


def test_binary_bodies_go_to_the_user_but_not_to_mcp_clients(
    dispatcher: Dispatcher, collection: str, target: TestServer
) -> None:
    dispatcher.allowances.grant("network", "ui")
    args = {"request": {"url": f"{target.url}/image.png"}}
    mcp: SendOut = _ok(dispatcher.call("api_send", args, MCP))
    assert mcp.response is not None
    assert mcp.response.body_text is None and mcp.response.body_base64 is None
    assert "image/png" in (mcp.response.body_note or "")
    ui: SendOut = _ok(dispatcher.call("api_send", args, "ui"))
    assert ui.response is not None and ui.response.body_base64 is not None
    assert ui.response.body_base64.startswith("iVBORw0KGgo")


def test_history_from_mcp(dispatcher: Dispatcher, collection: str, target: TestServer) -> None:
    for path in ("/echo", "/status/404"):
        dispatcher.call("api_send", {"request": {"url": f"{target.url}{path}"}}, "ui")
    out: HistoryOut = _ok(dispatcher.call("api_history", {"status": 404}, MCP))
    assert out.total == 1
    assert out.sends[0].url == f"{target.url}/status/404"
    assert out.sends[0].method == "GET"
    with pytest.raises(StelleError) as caught:
        dispatcher.call("api_get_response", {"send_id": "send_000000000000"}, MCP)
    assert caught.value.code == "send_not_found"


def test_a_slow_send_returns_running_and_can_be_checked_and_cancelled(
    dispatcher: Dispatcher, collection: str, target: TestServer
) -> None:
    dispatcher.allowances.grant("network", "ui")
    args = {"request": {"url": f"{target.url}/slow?seconds=30"}, "wait_seconds": 0.2}
    started: SendOut = _ok(dispatcher.call("api_send", args, MCP))
    assert started.status == "running"
    assert started.response is None
    assert "api_send_status" in (started.note or "")

    status: SendOut = _ok(dispatcher.call("api_send_status", {"send_id": started.send_id}, MCP))
    assert status.status == "running"

    began = time.monotonic()
    cancelled: SendOut = _ok(dispatcher.call("api_cancel_send", {"send_id": started.send_id}, MCP))
    assert time.monotonic() - began < 1.0
    assert cancelled.status == "cancelled"
    after: SendOut = _ok(dispatcher.call("api_get_response", {"send_id": started.send_id}, MCP))
    assert after.status == "cancelled"
    history: HistoryOut = _ok(dispatcher.call("api_history", {}, MCP))
    assert history.sends[0].outcome == "cancelled"


# Saving


def test_the_user_saves_a_request(
    dispatcher: Dispatcher, collection: str, workspace: Workspace
) -> None:
    args = {
        "request": "demo/orders/create",
        "definition": {
            "name": "Create order",
            "method": "POST",
            "url": "/orders",
            "auth": {"type": "bearer", "token": "{{secret:" + SECRET_NAME + "}}"},
        },
    }
    out: SaveRequestOut = _ok(dispatcher.call("api_save_request", args, "ui"))
    file = workspace.collections / "demo/orders/create.yaml"
    assert out.created and out.changed
    assert out.path == "demo/orders/create"
    assert out.sha256 == hashlib.sha256(file.read_bytes()).hexdigest()
    assert file.read_text() == (
        f"id: {out.id}\nname: Create order\nmethod: POST\nurl: /orders\n"
        f"auth:\n  type: bearer\n  token: '{{{{secret:{SECRET_NAME}}}}}'\n"
    )
    assert "+url: /orders" in out.diff

    same: SaveRequestOut = _ok(dispatcher.call("api_save_request", args, "cli"))
    assert not same.changed and same.diff == "" and same.id == out.id


def test_an_mcp_save_asks_and_the_approval_shows_a_diff(
    dispatcher: Dispatcher, collection: str, workspace: Workspace
) -> None:
    file = workspace.collections / "demo/echo.yaml"
    before = file.read_bytes()
    read: ReadRequestOut = _ok(dispatcher.call("api_read_request", {"request": "demo/echo"}, MCP))
    definition = read.request.definition().model_dump(mode="json")
    definition["headers"][0]["value"] = "changed"
    args = {"request": "demo/echo", "definition": definition}

    pending = dispatcher.call("api_save_request", args, MCP)
    assert isinstance(pending, Pending)
    assert pending.summary == "Save request demo/echo: POST /echo"
    assert file.read_bytes() == before

    # The approvals screen gets the diff for a waiting save from its arguments.
    waiting = dispatcher.approval_status(pending.approval_id)
    preview: SaveRequestOut = _ok(dispatcher.call("api_request_diff", waiting.args, "ui"))
    changed = [
        line
        for line in preview.diff.splitlines()
        if line[:1] in "+-" and not line.startswith(("+++", "---"))
    ]
    # The new value keeps the quotes the old one had.
    assert changed == ['-    value: "{{greeting}}"', '+    value: "changed"']
    assert preview.sha256 is None
    assert file.read_bytes() == before

    approval = _approved(dispatcher, pending)
    assert approval.result is not None
    assert approval.result["diff"] == preview.diff
    assert approval.result["id"] == "req_0123456789ab"
    assert file.read_bytes() == before.replace(b"{{greeting}}", b"changed")
    entry = dispatcher.audit.read(AuditFilter(tool="api_save_request"))[-1]
    assert entry.hashes == {"demo/echo": hashlib.sha256(file.read_bytes()).hexdigest()}


def test_a_rejected_save_writes_nothing(
    dispatcher: Dispatcher, collection: str, workspace: Workspace
) -> None:
    pending = dispatcher.call(
        "api_save_request", {"request": "demo/new", "definition": {"url": "/new"}}, MCP
    )
    assert isinstance(pending, Pending)
    dispatcher.reject(pending.approval_id, "ui")
    assert not (workspace.collections / "demo/new.yaml").exists()


def test_an_mcp_save_runs_when_writes_are_allowed_and_stays_in_the_collection(
    dispatcher: Dispatcher, collection: str, workspace: Workspace
) -> None:
    dispatcher.allowances.grant("write", "ui")
    out: SaveRequestOut = _ok(
        dispatcher.call(
            "api_save_request", {"request": "demo/new", "definition": {"url": "/new"}}, MCP
        )
    )
    assert out.created
    for reference in ("demo/../../outside", "demo/collection", "demo/.stelle/x", "../x/y"):
        with pytest.raises(StelleError) as caught:
            dispatcher.call(
                "api_save_request", {"request": reference, "definition": {"url": "/"}}, MCP
            )
        assert caught.value.code in ("invalid_request_path", "collection_not_found")
    assert sorted(p.name for p in workspace.root.parent.iterdir()) == ["ws"]


def test_reading_then_saving_keeps_a_password_the_read_hid(
    dispatcher: Dispatcher, collection: str, write: Write, workspace: Workspace
) -> None:
    file = write("demo/lit.yaml", "url: /echo\nauth:\n  type: bearer\n  token: written-out-token\n")
    dispatcher.allowances.grant("write", "ui")
    result = dispatcher.call("api_read_request", {"request": "demo/lit"}, MCP)
    assert isinstance(result, Completed)
    request: dict[str, Any] = result.output["request"]  # type: ignore[assignment]
    definition = {k: v for k, v in request.items() if k != "id"}
    definition["url"] = "/changed"
    out: SaveRequestOut = _ok(
        dispatcher.call("api_save_request", {"request": "demo/lit", "definition": definition}, MCP)
    )
    assert "written-out-token" not in out.diff
    text = file.read_text()
    assert "token: written-out-token\n" in text and "url: /changed\n" in text


# The audit log


def test_sends_are_audited_without_bodies(
    workspace: Workspace, dispatcher: Dispatcher, collection: str, target: TestServer
) -> None:
    dispatcher.allowances.grant("network", "ui")
    args = {"request": "demo/echo", "environment": "local"}
    out: SendOut = _ok(dispatcher.call("api_send_saved", args, MCP))
    entry = dispatcher.audit.read(AuditFilter(tool="api_send_saved"))[-1]
    assert entry.actor == MCP
    assert entry.action_class == "network"
    assert entry.args["request"] == "demo/echo"
    assert entry.result["status"] == "done"
    assert entry.result["send_id"] == out.send_id
    assert entry.result["method"] == "POST"
    assert entry.result["url"] == f"{target.url}/echo"
    assert entry.result["http_status"] == 200
    assert "total_ms" in entry.result
    assert "hello" not in json.dumps(entry.result)
    assert dispatcher.audit.verify().ok
