import pytest

from stelle.core.actions import ActionRegistry
from stelle.core.approvals import ApprovalStatus
from stelle.core.dispatcher import Dispatcher, Pending
from stelle.core.errors import StelleError
from stelle.core.secrets import Secrets
from stelle.core.workspace import Workspace
from tests.core.helpers import SECRET_NAME, Calls


def _pending(dispatcher: Dispatcher, name: str = "save_note", **args: object) -> str:
    result = dispatcher.call(name, {"text": "draft", **args}, "mcp:claude")
    assert isinstance(result, Pending)
    return result.approval_id


def test_approval_file(dispatcher: Dispatcher) -> None:
    approval_id = _pending(dispatcher)
    path = dispatcher.workspace.approvals_dir / f"{approval_id}.json"
    assert path.is_file()

    approval = dispatcher.approval_status(approval_id)
    assert approval.status is ApprovalStatus.PENDING
    assert approval.action == "save_note"
    assert approval.action_class == "write"
    assert approval.actor == "mcp:claude"
    assert approval.summary == "Note 'draft'"
    assert approval.created_at.tzinfo is not None


def test_approve_runs_once_and_stores_result(dispatcher: Dispatcher, calls: Calls) -> None:
    approval_id = _pending(dispatcher)

    approved = dispatcher.approve(approval_id, "ui")
    assert calls.count("save_note") == 1
    assert approved.status is ApprovalStatus.APPROVED
    assert approved.decided_by == "ui"
    assert approved.decided_at is not None
    assert approved.result == {"text": "draft", "used_secret": False}
    assert approved.error is None
    assert dispatcher.approval_status(approval_id) == approved

    with pytest.raises(StelleError) as err:
        dispatcher.approve(approval_id, "cli")
    assert err.value.code == "approval_already_decided"
    with pytest.raises(StelleError) as err:
        dispatcher.reject(approval_id, "cli")
    assert err.value.code == "approval_already_decided"
    assert calls.count("save_note") == 1


def test_reject_stores_decision_and_does_not_run(dispatcher: Dispatcher, calls: Calls) -> None:
    approval_id = _pending(dispatcher, "delete_note")

    rejected = dispatcher.reject(approval_id, "cli")
    assert rejected.status is ApprovalStatus.REJECTED
    assert rejected.decided_by == "cli"
    assert rejected.result is None
    assert dispatcher.approval_status(approval_id).status is ApprovalStatus.REJECTED

    with pytest.raises(StelleError) as err:
        dispatcher.approve(approval_id, "ui")
    assert err.value.code == "approval_already_decided"
    assert calls.names == []


def test_decisions_are_audited(dispatcher: Dispatcher) -> None:
    first = _pending(dispatcher)
    second = _pending(dispatcher)
    dispatcher.approve(first, "ui")
    dispatcher.reject(second, "cli")

    entries = dispatcher.audit.read()
    decisions = [e for e in entries if isinstance(e.approval, dict) and "decided_by" in e.approval]
    assert [(e.actor, e.approval["decision"], e.result["status"]) for e in decisions] == [  # pyright: ignore[reportIndexIssue, reportArgumentType, reportCallIssue]
        ("ui", "approved", "ok"),
        ("cli", "rejected", "rejected"),
    ]
    assert decisions[0].approval["requested_by"] == "mcp:claude"  # pyright: ignore[reportIndexIssue, reportArgumentType, reportCallIssue]
    assert decisions[0].result["chars"] == 5


def test_failed_action_stores_error(dispatcher: Dispatcher) -> None:
    approval_id = _pending(dispatcher, password="secret:not_there")
    approved = dispatcher.approve(approval_id, "ui")
    assert approved.status is ApprovalStatus.APPROVED
    assert approved.result is None
    assert approved.error is not None
    assert approved.error.code == "secret_not_found"


def test_mcp_cannot_decide(dispatcher: Dispatcher) -> None:
    approval_id = _pending(dispatcher)
    for decide in (dispatcher.approve, dispatcher.reject):
        with pytest.raises(StelleError) as err:
            decide(approval_id, "mcp:claude")
        assert err.value.code == "approval_not_allowed"
    assert dispatcher.approval_status(approval_id).status is ApprovalStatus.PENDING


@pytest.mark.parametrize("approval_id", ["ap_000000000000", "../../stelle", "ap_zz"])
def test_unknown_approval(dispatcher: Dispatcher, approval_id: str) -> None:
    with pytest.raises(StelleError) as err:
        dispatcher.approval_status(approval_id)
    assert err.value.code == "approval_not_found"


def test_list_filters_by_status(dispatcher: Dispatcher) -> None:
    ids = [_pending(dispatcher) for _ in range(3)]
    dispatcher.approve(ids[0], "ui")
    dispatcher.reject(ids[1], "ui")

    assert [a.id for a in dispatcher.approvals.list()] == ids
    assert [a.id for a in dispatcher.approvals.list(ApprovalStatus.PENDING)] == [ids[2]]


def test_another_process_can_approve_secret_references(
    workspace: Workspace, registry: ActionRegistry, secrets: Secrets, calls: Calls
) -> None:
    server = Dispatcher(workspace, secrets=secrets, registry=registry)
    approval_id = _pending(server, password=f"secret:{SECRET_NAME}")

    cli = Dispatcher(workspace, secrets=secrets, registry=registry)
    approved = cli.approve(approval_id, "cli")
    assert approved.result == {"text": "draft", "used_secret": True}
    assert calls.count("save_note") == 1


def test_plain_password_only_approvable_in_same_process(
    workspace: Workspace, registry: ActionRegistry, secrets: Secrets, calls: Calls
) -> None:
    server = Dispatcher(workspace, secrets=secrets, registry=registry)
    first = _pending(server, password="plain-text-pass")
    second = _pending(server, password="plain-text-pass")

    assert server.approval_status(first).args["password"] == "[redacted]"
    server.approve(first, "ui")

    restarted = Dispatcher(workspace, secrets=secrets, registry=registry)
    with pytest.raises(StelleError) as err:
        restarted.approve(second, "ui")
    assert err.value.code == "approval_expired"
    assert restarted.approval_status(second).status is ApprovalStatus.PENDING
    restarted.reject(second, "ui")
    assert calls.count("save_note") == 1
