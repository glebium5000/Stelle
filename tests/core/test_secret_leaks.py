"""A known secret must never reach the audit log, approval files or logs.

The actions here reference the secret as `secret:<name>`, pass it in plain text
under a `password` key, and some deliberately leak the resolved value into
their output, summaries and error messages.
"""

import logging
from pathlib import Path

import pytest
from pydantic import BaseModel

from stelle.core.actions import ActionContext, ActionRegistry, AuditResult
from stelle.core.dispatcher import Completed, Dispatcher, Pending
from stelle.core.errors import StelleError
from stelle.core.secrets import KeyringStore, Secrets
from stelle.core.workspace import Workspace
from tests.core.helpers import SECRET_NAME, SECRET_VALUE, InMemoryKeyring

REF = f"secret:{SECRET_NAME}"


class ConnectIn(BaseModel):
    host: str
    password: str


class ConnectOut(BaseModel):
    dsn: str


def _connect(ctx: ActionContext, args: ConnectIn) -> ConnectOut:
    # Careless on purpose: the resolved value goes into the output.
    return ConnectOut(dsn=f"postgres://app:{ctx.secrets.resolve(args.password)}@{args.host}")


def _fail(ctx: ActionContext, args: ConnectIn) -> ConnectOut:
    value = ctx.secrets.resolve(args.password)
    raise RuntimeError(f"login failed for password {value}")


def _fail_stelle(ctx: ActionContext, args: ConnectIn) -> ConnectOut:
    value = ctx.secrets.resolve(args.password)
    raise StelleError("internal_error", f"server said no to {value}")


def _audit(args: ConnectIn, out: ConnectOut) -> AuditResult:
    return AuditResult(summary={"dsn": out.dsn})


@pytest.fixture
def leaky_registry(registry: ActionRegistry) -> ActionRegistry:
    for name, klass, func in [
        ("db_read", "read", _connect),
        ("db_connect", "network", _connect),
        ("db_write", "write", _connect),
        ("db_drop", "destructive", _connect),
        ("db_fail", "network", _fail),
        ("db_fail_stelle", "read", _fail_stelle),
    ]:
        registry.action(
            name,
            action_class=klass,
            input=ConnectIn,
            output=ConnectOut,
            # Careless on purpose: the summary quotes the password.
            summary=lambda a: f"Connect to {a.host} with {a.password}",
            audit=_audit,
        )(func)
    return registry


def _files(folder: Path) -> list[Path]:
    return [p for p in folder.rglob("*") if p.is_file()]


def test_secret_never_written(
    workspace: Workspace,
    leaky_registry: ActionRegistry,
    secrets: Secrets,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    settings = workspace.load_settings()
    settings.audit.log_ui_and_cli = True
    d = Dispatcher(workspace, settings=settings, secrets=secrets, registry=leaky_registry)
    mcp = "mcp:claude"
    by_ref = {"host": "db.local", "password": REF}
    by_value = {"host": "db.local", "password": SECRET_VALUE}

    # Direct calls, by reference and by value.
    for args in (by_ref, by_value):
        assert isinstance(d.call("db_read", args, mcp), Completed)
        assert isinstance(d.call("db_write", args, "ui"), Completed)
        assert isinstance(d.call("db_write", args, "cli"), Completed)

    # Pending approvals: approve some, reject others.
    pending = [d.call(name, args, mcp) for name in ("db_write", "db_connect", "db_drop", "db_fail")
               for args in (by_ref, by_value)]  # fmt: skip
    ids = [p.approval_id for p in pending if isinstance(p, Pending)]
    assert len(ids) == 8
    for approval_id in ids[::2]:
        d.approve(approval_id, "ui")
    for approval_id in ids[1::2]:
        d.reject(approval_id, "cli")

    # A session allowance, then allowed calls.
    d.allowances.grant("network", "ui")
    for args in (by_ref, by_value):
        assert isinstance(d.call("db_connect", args, mcp), Completed)
        with pytest.raises(RuntimeError):
            d.call("db_fail", args, mcp)
        with pytest.raises(StelleError):
            d.call("db_fail_stelle", args, mcp)

    # Bad arguments carrying the value.
    with pytest.raises(StelleError) as err:
        d.call("db_read", {"password": SECRET_VALUE, "host": [SECRET_VALUE]}, mcp)
    assert SECRET_VALUE not in err.value.message
    with pytest.raises(StelleError):
        d.call("no_such_tool", {"token": SECRET_VALUE}, mcp)

    # Approve one in another process, from the file alone.
    later = d.call("db_drop", by_ref, mcp)
    assert isinstance(later, Pending)
    other = Dispatcher(workspace, settings=settings, secrets=secrets, registry=leaky_registry)
    approved = other.approve(later.approval_id, "cli")
    assert approved.result == {"dsn": f"postgres://app:{REF}@db.local"}

    assert d.audit.verify().ok
    assert len(d.audit.read()) > 20
    written = _files(workspace.audit_dir) + _files(workspace.approvals_dir)
    assert written
    for path in written:
        assert SECRET_VALUE.encode() not in path.read_bytes(), path
    assert SECRET_VALUE not in caplog.text
    for record in caplog.records:
        assert SECRET_VALUE not in record.getMessage()


def test_results_returned_to_caller_are_not_redacted(
    workspace: Workspace, leaky_registry: ActionRegistry, secrets: Secrets
) -> None:
    """Redaction is for what's written to disk. Returning values is the layers' job (STL-03)."""
    d = Dispatcher(workspace, secrets=secrets, registry=leaky_registry)
    result = d.call("db_read", {"host": "h", "password": REF}, "ui")
    assert isinstance(result, Completed)
    assert isinstance(result.output, ConnectOut)
    assert SECRET_VALUE in result.output.dsn


def test_plain_value_never_written_without_any_reference(
    workspace: Workspace, leaky_registry: ActionRegistry, keyring_backend: InMemoryKeyring
) -> None:
    """No `secret:` reference is ever resolved here, so only key-based redaction can help."""
    secrets = Secrets(KeyringStore(keyring_backend))
    d = Dispatcher(workspace, secrets=secrets, registry=leaky_registry)
    by_value = {"host": "db.local", "password": SECRET_VALUE}

    d.call("db_read", by_value, "mcp:claude")
    with pytest.raises(StelleError):
        d.call("db_fail_stelle", by_value, "mcp:claude")
    ids: list[str] = []
    for name in ("db_write", "db_fail", "db_drop"):
        result = d.call(name, by_value, "mcp:claude")
        assert isinstance(result, Pending)
        assert SECRET_VALUE not in result.summary
        ids.append(result.approval_id)
    assert d.approve(ids[0], "ui").result == {"dsn": "postgres://app:[redacted]@db.local"}
    error = d.approve(ids[1], "ui").error
    assert error is not None
    assert error.message == "RuntimeError: login failed for password [redacted]"
    d.reject(ids[2], "ui")

    assert secrets.resolved() == {}
    for path in _files(workspace.audit_dir) + _files(workspace.approvals_dir):
        assert SECRET_VALUE.encode() not in path.read_bytes(), path
