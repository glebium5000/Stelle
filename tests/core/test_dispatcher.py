import json

import pytest

from stelle.core.actions import ActionRegistry
from stelle.core.audit import AuditFilter
from stelle.core.dispatcher import Completed, Dispatcher, Pending
from stelle.core.errors import StelleError
from stelle.core.secrets import Secrets
from stelle.core.workspace import Workspace
from tests.core.helpers import ACTIONS, Calls, NoteOut

ACTORS = ["ui", "cli", "mcp:test"]


def _expect_runs(actor: str, action_class: str, allowed: bool) -> bool:
    if actor in ("ui", "cli") or action_class == "read":
        return True
    if action_class == "destructive":
        return False
    return allowed


@pytest.mark.parametrize("allowed", [False, True], ids=["no-allowance", "allowance"])
@pytest.mark.parametrize("actor", ACTORS)
@pytest.mark.parametrize("name", list(ACTIONS))
def test_routing(
    dispatcher: Dispatcher, calls: Calls, name: str, actor: str, allowed: bool
) -> None:
    if allowed:
        dispatcher.allowances.grant("write", "ui")
        dispatcher.allowances.grant("network", "ui")

    result = dispatcher.call(name, {"text": "hi"}, actor)

    if _expect_runs(actor, ACTIONS[name], allowed):
        assert isinstance(result, Completed)
        assert isinstance(result.output, NoteOut)
        assert result.output.text == "hi"
        assert calls.count(name) == 1
        assert dispatcher.approvals.list() == []
    else:
        assert isinstance(result, Pending)
        assert result.summary == "Note 'hi'"
        assert calls.count(name) == 0
        [approval] = dispatcher.approvals.list()
        assert approval.id == result.approval_id
        assert approval.action == name
        assert approval.actor == actor
        assert approval.args == {"text": "hi", "password": None}


def test_pending_result_shape(dispatcher: Dispatcher) -> None:
    result = dispatcher.call("delete_note", {"text": "x"}, "mcp:test")
    assert isinstance(result, Pending)
    assert result.model_dump() == {
        "status": "pending",
        "approval_id": result.approval_id,
        "summary": "Note 'x'",
    }


def test_invalid_arguments(dispatcher: Dispatcher, calls: Calls) -> None:
    with pytest.raises(StelleError) as err:
        dispatcher.call("save_note", {"text": 5, "extra": "secret-ish"}, "ui")
    assert err.value.code == "invalid_arguments"
    assert "text" in err.value.message
    assert calls.names == []


def test_unknown_action(dispatcher: Dispatcher) -> None:
    with pytest.raises(StelleError) as err:
        dispatcher.call("nope", {}, "mcp:test")
    assert err.value.code == "action_not_found"
    [entry] = dispatcher.audit.read()
    assert entry.tool == "nope"
    assert entry.result["code"] == "action_not_found"


def test_invalid_actor(dispatcher: Dispatcher) -> None:
    with pytest.raises(StelleError) as err:
        dispatcher.call("read_note", {}, "browser")
    assert err.value.code == "invalid_actor"


def test_every_mcp_call_is_audited(dispatcher: Dispatcher) -> None:
    dispatcher.call("read_note", {"text": "a"}, "mcp:test")
    dispatcher.call("save_note", {"text": "b"}, "mcp:test")
    with pytest.raises(StelleError):
        dispatcher.call("read_note", {"text": []}, "mcp:test")

    entries = dispatcher.audit.read()
    assert [(e.tool, e.result["status"]) for e in entries] == [
        ("read_note", "ok"),
        ("save_note", "pending"),
        ("read_note", "error"),
    ]
    read = entries[0]
    assert read.actor == "mcp:test"
    assert read.action_class == "read"
    assert read.approval == "not_required"
    assert read.result == {"status": "ok", "chars": 1}
    assert entries[1].approval == {"id": dispatcher.approvals.list()[0].id, "decision": "pending"}


def test_ui_and_cli_not_audited_by_default(dispatcher: Dispatcher) -> None:
    dispatcher.call("save_note", {"text": "a"}, "ui")
    dispatcher.call("delete_note", {"text": "a"}, "cli")
    assert dispatcher.audit.read() == []


def test_ui_and_cli_audited_when_setting_on(
    workspace: Workspace, registry: ActionRegistry, secrets: Secrets
) -> None:
    settings = workspace.load_settings()
    settings.audit.log_ui_and_cli = True
    dispatcher = Dispatcher(workspace, settings=settings, secrets=secrets, registry=registry)

    dispatcher.call("save_note", {"text": "a"}, "ui")
    dispatcher.call("delete_note", {"text": "a"}, "cli")
    assert [(e.actor, e.tool) for e in dispatcher.audit.read()] == [
        ("ui", "save_note"),
        ("cli", "delete_note"),
    ]


def test_session_allowance_is_audited(dispatcher: Dispatcher, calls: Calls) -> None:
    dispatcher.allowances.grant("write", "ui")
    result = dispatcher.call("save_note", {"text": "a"}, "mcp:test")

    assert isinstance(result, Completed)
    grant, call = dispatcher.audit.read()
    assert grant.tool == "session_allow"
    assert grant.actor == "ui"
    assert grant.args == {"action_class": "write"}
    assert isinstance(grant.approval, dict)
    assert grant.approval["decision"] == "granted"
    assert call.approval == {"decision": "allowed_for_session"}


def test_allowance_for_write_does_not_cover_network(dispatcher: Dispatcher) -> None:
    dispatcher.allowances.grant("write", "ui")
    assert isinstance(dispatcher.call("send_note", {}, "mcp:test"), Pending)


def test_revoked_allowance(dispatcher: Dispatcher) -> None:
    dispatcher.allowances.grant("write", "ui")
    dispatcher.allowances.revoke("write", "cli")
    assert isinstance(dispatcher.call("save_note", {}, "mcp:test"), Pending)
    assert [e.tool for e in dispatcher.audit.read(AuditFilter(tool="session_revoke"))] == [
        "session_revoke"
    ]


@pytest.mark.parametrize("klass", ["destructive", "read"])
def test_allowance_never_covers_destructive_or_read(dispatcher: Dispatcher, klass: str) -> None:
    with pytest.raises(StelleError) as err:
        dispatcher.allowances.grant(klass, "ui")
    assert err.value.code == "allowance_not_permitted"
    assert dispatcher.allowances.allowed == frozenset()


def test_destructive_always_pending_with_every_allowance(dispatcher: Dispatcher) -> None:
    for klass in ("write", "network"):
        dispatcher.allowances.grant(klass, "ui")
    for _ in range(3):
        assert isinstance(dispatcher.call("delete_note", {}, "mcp:test"), Pending)


def test_mcp_cannot_grant_allowance(dispatcher: Dispatcher) -> None:
    with pytest.raises(StelleError) as err:
        dispatcher.allowances.grant("write", "mcp:test")
    assert err.value.code == "approval_not_allowed"


def test_allowances_are_per_dispatcher(
    workspace: Workspace, registry: ActionRegistry, secrets: Secrets
) -> None:
    first = Dispatcher(workspace, secrets=secrets, registry=registry)
    first.allowances.grant("write", "ui")
    second = Dispatcher(workspace, secrets=secrets, registry=registry)
    assert isinstance(second.call("save_note", {}, "mcp:test"), Pending)


def test_action_errors_are_audited_and_raised(
    workspace: Workspace, registry: ActionRegistry, secrets: Secrets
) -> None:
    dispatcher = Dispatcher(workspace, secrets=secrets, registry=registry)
    with pytest.raises(StelleError) as err:
        dispatcher.call("read_note", {"password": "secret:missing"}, "mcp:test")
    assert err.value.code == "secret_not_found"
    [entry] = dispatcher.audit.read()
    assert entry.result["code"] == "secret_not_found"


def test_audit_lines_are_canonical_json(dispatcher: Dispatcher) -> None:
    dispatcher.call("read_note", {"text": "é"}, "mcp:test")
    line = dispatcher.workspace.audit_file.read_text(encoding="utf-8").strip()
    data = json.loads(line)
    assert line == json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
