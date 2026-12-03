"""The dispatcher: the one way HTTP routes, CLI commands and MCP tools call the core.

`Dispatcher.call(name, args, actor)` validates the arguments, decides whether
the action runs now or waits for approval, runs it, and writes the audit entry.

What it returns has been through the redactor, for every actor, and so have the
errors it raises: an action's `StelleError` keeps its code with the message
scrubbed, and any other exception becomes `internal_error` with a scrubbed
message. No secret value leaves the core.
"""

import contextlib
import logging
from collections.abc import Generator, Mapping
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, JsonValue, ValidationError
from pydantic_core import to_jsonable_python

from stelle.core.actions import (
    ActionClass,
    ActionContext,
    ActionRegistry,
    ActionSpec,
    Actor,
    execute,
)
from stelle.core.actions import (
    registry as default_registry,
)
from stelle.core.approvals import Approval, ApprovalQueue, SessionAllowances, error_info
from stelle.core.audit import AuditApproval, AuditLog, ChangeRecord, user_change
from stelle.core.errors import ErrorInfo, StelleError
from stelle.core.redact import SECRET_REF_PREFIX, Redactor
from stelle.core.secrets import Secrets, open_store
from stelle.core.settings import Settings
from stelle.core.workspace import Workspace

log = logging.getLogger(__name__)


class Completed(BaseModel):
    status: Literal["ok"] = "ok"
    action: str
    output: dict[str, JsonValue]
    """The action's output model as JSON, with secrets redacted."""


class Pending(BaseModel):
    status: Literal["pending"] = "pending"
    approval_id: str
    summary: str


CallResult = Completed | Pending


class Dispatcher:
    """One per running process. Session allowances live on it and end with it."""

    def __init__(
        self,
        workspace: Workspace,
        *,
        settings: Settings | None = None,
        secrets: Secrets | None = None,
        registry: ActionRegistry | None = None,
    ) -> None:
        self.workspace = workspace
        self.settings = settings or workspace.load_settings()
        self.secrets = secrets or Secrets(open_store(workspace, self.settings))
        self.registry = registry or default_registry
        self.redactor = Redactor(self.secrets.resolved)
        self.audit = AuditLog(workspace, self.redactor)
        self.approvals = ApprovalQueue(
            workspace, self.registry, self.audit, self.redactor, self._context
        )
        self.allowances = SessionAllowances(self.audit)
        self.started_at = datetime.now(UTC)

    def call(self, name: str, args: Mapping[str, Any], actor: str | Actor) -> CallResult:
        who = Actor.parse(actor)
        audited = not who.is_user or self.settings.audit.log_ui_and_cli
        raw_args = _jsonable(args)

        try:
            spec = self.registry.get(name)
        except StelleError as exc:
            if audited:
                self._audit_error(who, name, raw_args, None, exc)
            raise

        try:
            parsed = spec.input_model.model_validate(dict(args))
        except ValidationError as exc:
            error = _invalid_arguments(name, exc)
            if audited:
                self._audit_error(who, name, raw_args, spec.action_class, error)
            raise error from None

        approval: AuditApproval = "not_required"
        if who.kind == "mcp" and spec.action_class != ActionClass.READ:
            if self._needs_approval(spec.action_class, parsed.model_dump(mode="json")):
                pending = self.approvals.create(spec, parsed, who)
                self.audit.append(
                    actor=str(who),
                    tool=name,
                    args=pending.args,
                    action_class=spec.action_class.value,
                    approval={"id": pending.id, "decision": "pending"},
                    result={"status": "pending"},
                )
                log.debug("%s from %s is waiting for approval %s", name, who, pending.id)
                return Pending(approval_id=pending.id, summary=pending.summary)
            approval = {"decision": "allowed_for_session"}

        args_json: dict[str, JsonValue] = parsed.model_dump(mode="json")
        try:
            output = execute(spec, self._context(who), parsed)
        except Exception as exc:
            if audited:
                self._audit_error(who, name, args_json, spec.action_class, exc, approval)
            raise self._scrubbed(exc, args_json) from exc

        if audited:
            self._audit_ok(who, spec, parsed, output, args_json, approval)
        redacted = self.redactor.redact(output.model_dump(mode="json"), args_json)
        assert isinstance(redacted, dict)
        return Completed(action=name, output=redacted)

    @contextlib.contextmanager
    def user_change(
        self,
        actor: str | Actor,
        tool: str,
        args: Mapping[str, JsonValue],
        action_class: ActionClass,
    ) -> Generator[ChangeRecord]:
        """Audit a UI or CLI change that isn't an action, when `log_ui_and_cli` is on."""
        who = Actor.parse(actor)
        with user_change(
            self.audit,
            enabled=who.is_user and self.settings.audit.log_ui_and_cli,
            actor=str(who),
            tool=tool,
            args=args,
            action_class=action_class.value,
        ) as record:
            yield record

    def approval_status(self, approval_id: str) -> Approval:
        return self.approvals.get(approval_id)

    def approve(self, approval_id: str, decided_by: str | Actor) -> Approval:
        return self.approvals.approve(approval_id, decided_by)

    def reject(self, approval_id: str, decided_by: str | Actor) -> Approval:
        return self.approvals.reject(approval_id, decided_by)

    def error_info(self, exc: Exception) -> ErrorInfo:
        """An error with known secrets scrubbed from its message, for logs."""
        return error_info(exc, self.redactor)

    def _scrubbed(self, exc: Exception, args: JsonValue) -> StelleError:
        """The error to raise to the caller, with secrets in `args` scrubbed from it.

        The original stays attached as `__cause__` for debugging. Don't print it
        anywhere a secret mustn't go.
        """
        info = error_info(exc, self.redactor, args)
        if isinstance(exc, StelleError):
            return StelleError(exc.code, info.message)
        return StelleError("internal_error", info.message)

    def _needs_approval(self, action_class: ActionClass, args: JsonValue) -> bool:
        if action_class == ActionClass.DESTRUCTIVE:
            return True
        if action_class == ActionClass.NETWORK and _refers_to_secret(args):
            # The client picks the host, so a secret could go anywhere. Always ask.
            return True
        return not self.allowances.allows(action_class)

    def _context(self, actor: Actor) -> ActionContext:
        return ActionContext(
            workspace=self.workspace,
            settings=self.settings,
            secrets=self.secrets,
            actor=actor,
            started_at=self.started_at,
        )

    def _audit_ok(
        self,
        who: Actor,
        spec: ActionSpec[Any, Any],
        parsed: BaseModel,
        output: BaseModel,
        args_json: dict[str, JsonValue],
        approval: AuditApproval,
    ) -> None:
        audit_result = spec.audit_result(parsed, output)
        result: dict[str, JsonValue] = {"status": "ok", **audit_result.summary}
        self.audit.append(
            actor=str(who),
            tool=spec.name,
            args=args_json,
            action_class=spec.action_class.value,
            approval=approval,
            result=result,
            hashes=audit_result.hashes,
        )

    def _audit_error(
        self,
        who: Actor,
        name: str,
        args: dict[str, JsonValue],
        action_class: ActionClass | None,
        exc: Exception,
        approval: AuditApproval = "not_required",
    ) -> None:
        info = error_info(exc, self.redactor, args)
        self.audit.append(
            actor=str(who),
            tool=name,
            args=args,
            action_class=action_class.value if action_class else None,
            approval=approval,
            result={"status": "error", "code": info.code, "message": info.message},
        )


def _jsonable(args: Mapping[str, Any]) -> dict[str, JsonValue]:
    converted = to_jsonable_python(dict(args), fallback=repr)
    if not isinstance(converted, dict):
        return {}
    return converted  # pyright: ignore[reportUnknownVariableType]


def _invalid_arguments(name: str, exc: ValidationError) -> StelleError:
    # Only locations and messages: the rejected values may be secrets.
    problems = "; ".join(
        f"{'.'.join(str(p) for p in err['loc']) or 'arguments'}: {err['msg']}"
        for err in exc.errors(include_url=False, include_input=False)
    )
    return StelleError(
        "invalid_arguments",
        f"The arguments for {name} aren't valid: {problems}. Fix them and call it again.",
    )


def _refers_to_secret(value: JsonValue) -> bool:
    """Whether any string in `value` is a `secret:<name>` reference."""
    if isinstance(value, str):
        return value.startswith(SECRET_REF_PREFIX)
    if isinstance(value, dict):
        return any(_refers_to_secret(v) for v in value.values())
    if isinstance(value, list):
        return any(_refers_to_secret(v) for v in value)
    return False
