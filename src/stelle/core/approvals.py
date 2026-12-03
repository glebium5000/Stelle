"""The approval queue and session allowances.

A pending change is a JSON file in `.stelle/approvals/<id>.json`. Approving it
runs the action through the registry and stores the result or error in the
same file. A decided approval can't be decided again.
"""

import logging
import os
import re
import secrets as random
from collections.abc import Callable
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any

from filelock import FileLock
from pydantic import BaseModel, JsonValue, ValidationError

from stelle.core.actions import (
    ActionClass,
    ActionContext,
    ActionRegistry,
    ActionSpec,
    Actor,
    execute,
)
from stelle.core.audit import AuditLog
from stelle.core.errors import ErrorInfo, StelleError
from stelle.core.redact import REDACTED, Redactor
from stelle.core.workspace import Workspace

log = logging.getLogger(__name__)

_ID = re.compile(r"^ap_[0-9a-f]{12}\Z")


class ApprovalStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


class Approval(BaseModel):
    id: str
    action: str
    action_class: ActionClass
    args: dict[str, JsonValue]
    summary: str
    actor: str
    created_at: datetime
    status: ApprovalStatus = ApprovalStatus.PENDING
    decided_by: str | None = None
    decided_at: datetime | None = None
    result: dict[str, JsonValue] | None = None
    error: ErrorInfo | None = None
    args_held_in_memory: bool = False
    """Some arguments were redacted on disk and their real values exist only in
    the memory of the process that created the approval."""


ContextFactory = Callable[[Actor], ActionContext]


def error_info(exc: Exception, redactor: Redactor, args: JsonValue = None) -> ErrorInfo:
    """The error with secrets scrubbed, including any passed in `args`."""
    if isinstance(exc, StelleError):
        return ErrorInfo(code=exc.code, message=redactor.redact_text(exc.message, args))
    message = redactor.redact_text(f"{type(exc).__name__}: {exc}", args)[:500]
    return ErrorInfo(code="internal_error", message=message)


class ApprovalQueue:
    def __init__(
        self,
        workspace: Workspace,
        registry: ActionRegistry,
        audit: AuditLog,
        redactor: Redactor,
        context: ContextFactory,
    ) -> None:
        self._dir = workspace.approvals_dir
        self._registry = registry
        self._audit = audit
        self._redactor = redactor
        self._context = context
        self._lock = FileLock(str(self._dir / ".lock"))
        self._held: dict[str, dict[str, JsonValue]] = {}

    def create(self, spec: ActionSpec[Any, Any], args: BaseModel, actor: Actor) -> Approval:
        """Store a pending change. Arguments are redacted before they touch disk."""
        full: dict[str, JsonValue] = args.model_dump(mode="json")
        stored = self._redactor.redact(full)
        assert isinstance(stored, dict)
        held = _contains_redacted(stored)
        approval = Approval(
            id=self._new_id(),
            action=spec.name,
            action_class=spec.action_class,
            args=stored,
            summary=self._redactor.redact_text(spec.summary(args), full),
            actor=str(actor),
            created_at=datetime.now(UTC),
            args_held_in_memory=held,
        )
        if held:
            self._held[approval.id] = full
        with self._lock:
            self._write(approval)
        log.debug("approval %s created for %s", approval.id, spec.name)
        return approval

    def list(self, status: ApprovalStatus | None = None) -> list[Approval]:
        return list_approvals(self._dir, status)

    def get(self, approval_id: str) -> Approval:
        return read_approval(self._dir, approval_id)

    def approve(self, approval_id: str, decided_by: str | Actor) -> Approval:
        """Run the pending action once and store what came back."""
        by = _decider(decided_by)
        with self._lock:
            approval = self._pending(approval_id)
            spec = self._registry.get(approval.action)
            raw = self._held.pop(approval.id, None)
            if raw is None and approval.args_held_in_memory:
                raise StelleError(
                    "approval_expired",
                    "This change held a password or token that was kept only in memory, "
                    "and Stelle has restarted since. Reject it and ask for it again, "
                    "using a secret:<name> reference instead of the value.",
                )
            approval.status = ApprovalStatus.APPROVED
            approval.decided_by = str(by)
            approval.decided_at = datetime.now(UTC)
            # Saved before running, so a second approve can't run it again.
            self._write(approval)

        args = raw if raw is not None else approval.args
        summary: dict[str, JsonValue] = {"status": "ok"}
        hashes: dict[str, str] = {}
        try:
            parsed = spec.input_model.model_validate(args)
            output = execute(spec, self._context(Actor.parse(approval.actor)), parsed)
        except Exception as exc:
            approval.error = error_info(exc, self._redactor, args)
            summary = {"status": "error", "code": approval.error.code}
        else:
            dumped = self._redactor.redact(output.model_dump(mode="json"), args)
            assert isinstance(dumped, dict)
            approval.result = dumped
            audit_result = spec.audit_result(parsed, output)
            summary.update(audit_result.summary)
            hashes = audit_result.hashes
        with self._lock:
            self._write(approval)
        self._audit.append(
            actor=str(by),
            tool=approval.action,
            args=approval.args,
            action_class=approval.action_class.value,
            approval=self._audit_decision(approval),
            result=summary,
            hashes=hashes,
            context=args,
        )
        return approval

    def reject(self, approval_id: str, decided_by: str | Actor) -> Approval:
        by = _decider(decided_by)
        with self._lock:
            approval = self._pending(approval_id)
            approval.status = ApprovalStatus.REJECTED
            approval.decided_by = str(by)
            approval.decided_at = datetime.now(UTC)
            self._write(approval)
        self._held.pop(approval.id, None)
        self._audit.append(
            actor=str(by),
            tool=approval.action,
            args=approval.args,
            action_class=approval.action_class.value,
            approval=self._audit_decision(approval),
            result={"status": "rejected"},
        )
        return approval

    def _pending(self, approval_id: str) -> Approval:
        approval = self.get(approval_id)
        if approval.status != ApprovalStatus.PENDING:
            raise StelleError(
                "approval_already_decided",
                f"Approval {approval_id} was already {approval.status.value} "
                f"by {approval.decided_by}. Nothing was changed.",
            )
        return approval

    @staticmethod
    def _audit_decision(approval: Approval) -> dict[str, JsonValue]:
        return {
            "id": approval.id,
            "decision": approval.status.value,
            "decided_by": approval.decided_by,
            "decided_at": approval.decided_at.isoformat() if approval.decided_at else None,
            "requested_by": approval.actor,
        }

    def _new_id(self) -> str:
        while True:
            candidate = "ap_" + random.token_hex(6)
            if not self._path(candidate).exists():
                return candidate

    def _path(self, approval_id: str) -> Path:
        return _approval_path(self._dir, approval_id)

    def _write(self, approval: Approval) -> None:
        path = self._path(approval.id)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(approval.model_dump_json(indent=2), encoding="utf-8")
        os.replace(tmp, path)


def list_approvals(approvals_dir: Path, status: ApprovalStatus | None = None) -> list[Approval]:
    """Approvals from their files, oldest first. Reading them needs no secrets."""
    approvals: list[Approval] = []
    for path in approvals_dir.glob("ap_*.json"):
        try:
            approval = Approval.model_validate_json(path.read_text(encoding="utf-8"))
        except ValidationError:
            log.warning("skipping unreadable approval file %s", path.name)
            continue
        if status is None or approval.status == status:
            approvals.append(approval)
    return sorted(approvals, key=lambda a: a.created_at)


def read_approval(approvals_dir: Path, approval_id: str) -> Approval:
    """Read one approval from its file. Anything that isn't an approval id is not found."""
    path = _approval_path(approvals_dir, approval_id)
    if not path.exists():
        raise _not_found(approval_id)
    return Approval.model_validate_json(path.read_text(encoding="utf-8"))


def _approval_path(approvals_dir: Path, approval_id: str) -> Path:
    if not _ID.match(approval_id):
        raise _not_found(approval_id)
    return approvals_dir / f"{approval_id}.json"


def _not_found(approval_id: str) -> StelleError:
    # Echo the id only when it looks like one, so a caller can't send arbitrary text
    # through the redactor and read back what it changed.
    which = f"with id {approval_id!r}" if _ID.match(approval_id) else "with that id"
    return StelleError(
        "approval_not_found",
        f"There's no approval {which}. List pending ones with `stelle approvals list`.",
    )


def _decider(value: str | Actor) -> Actor:
    actor = Actor.parse(value)
    if not actor.is_user:
        raise StelleError(
            "approval_not_allowed",
            "MCP clients can't approve or reject changes, or allow actions. "
            "Do it in the Stelle UI or with `stelle approvals`.",
        )
    return actor


def _contains_redacted(value: JsonValue) -> bool:
    if isinstance(value, str):
        return REDACTED in value
    if isinstance(value, dict):
        return any(_contains_redacted(v) for v in value.values())
    if isinstance(value, list):
        return any(_contains_redacted(v) for v in value)
    return False


class SessionAllowances:
    """Action classes the user has let MCP clients run without asking, for this session.

    Kept in memory only, so they end when the process stops. `destructive` can
    never be allowed.
    """

    ALLOWABLE = frozenset({ActionClass.WRITE, ActionClass.NETWORK})

    def __init__(self, audit: AuditLog) -> None:
        self._audit = audit
        self._allowed: set[ActionClass] = set()

    def grant(self, action_class: ActionClass | str, by: str | Actor) -> None:
        self._change(action_class, by, grant=True)

    def revoke(self, action_class: ActionClass | str, by: str | Actor) -> None:
        self._change(action_class, by, grant=False)

    def allows(self, action_class: ActionClass) -> bool:
        return action_class in self._allowed

    @property
    def allowed(self) -> frozenset[ActionClass]:
        return frozenset(self._allowed)

    def _change(self, action_class: ActionClass | str, by: str | Actor, *, grant: bool) -> None:
        actor = _decider(by)
        klass = ActionClass(action_class)
        if klass not in self.ALLOWABLE:
            raise StelleError(
                "allowance_not_permitted",
                f"{klass.value} actions can't be allowed for a session. Only write and "
                "network can; destructive ones always need approval.",
            )
        if grant:
            self._allowed.add(klass)
        else:
            self._allowed.discard(klass)
        self._audit.append(
            actor=str(actor),
            tool="session_allow" if grant else "session_revoke",
            args={"action_class": klass.value},
            action_class=klass.value,
            approval={
                "decision": "granted" if grant else "revoked",
                "decided_by": str(actor),
                "decided_at": datetime.now(UTC).isoformat(),
            },
            result={"status": "ok"},
        )
