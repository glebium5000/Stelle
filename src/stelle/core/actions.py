"""The registry of core actions.

Every core function that HTTP routes, CLI commands or MCP tools can call is
registered here with a name, an action class, input and output models and a
one-line summary for the approvals screen.
"""

import inspect
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel

from stelle.core.errors import StelleError
from stelle.core.secrets import Secrets
from stelle.core.settings import Settings
from stelle.core.workspace import Workspace


class ActionClass(StrEnum):
    READ = "read"
    WRITE = "write"
    NETWORK = "network"
    DESTRUCTIVE = "destructive"


_ACTOR = re.compile(r"^(ui|cli|mcp:[A-Za-z0-9._-]{1,64})\Z")


@dataclass(frozen=True)
class Actor:
    """Who made a call: `ui`, `cli` or `mcp:<client name>`."""

    kind: Literal["ui", "cli", "mcp"]
    client: str | None = None

    @classmethod
    def parse(cls, value: "str | Actor") -> "Actor":
        if isinstance(value, Actor):
            return value
        if not _ACTOR.match(value):
            raise StelleError(
                "invalid_actor",
                f"{value!r} isn't a known caller. Use `ui`, `cli` or `mcp:<client name>`.",
            )
        if value.startswith("mcp:"):
            return cls("mcp", value[4:])
        return cls("ui" if value == "ui" else "cli")

    @property
    def is_user(self) -> bool:
        """Calls from the UI and the CLI are the user's own."""
        return self.kind != "mcp"

    def __str__(self) -> str:
        return f"mcp:{self.client}" if self.kind == "mcp" else self.kind


AuditValue = str | int | float | bool | None


class AuditResult(BaseModel):
    """What the audit log keeps about a result: counts, status codes, file names, hashes.

    Never row data or response bodies.
    """

    summary: dict[str, AuditValue] = {}
    hashes: dict[str, str] = {}


@dataclass(frozen=True)
class ActionContext:
    """What an action gets besides its arguments."""

    workspace: Workspace
    settings: Settings
    secrets: Secrets
    actor: Actor
    started_at: datetime
    """When this process's dispatcher started: the start of the server session."""


type ActionFunc[I: BaseModel, O: BaseModel] = Callable[[ActionContext, I], O]


@dataclass(frozen=True)
class ActionSpec[I: BaseModel, O: BaseModel]:
    name: str
    action_class: ActionClass
    input_model: type[I]
    output_model: type[O]
    func: ActionFunc[I, O]
    summarize: Callable[[I], str]
    audit: Callable[[I, O], AuditResult] | None = field(default=None)
    description: str = ""
    """What the action does and what it returns. MCP tools show it to the model."""

    def summary(self, args: I) -> str:
        return self.summarize(args)

    def audit_result(self, args: I, output: O) -> AuditResult:
        if self.audit is None:
            return AuditResult()
        return self.audit(args, output)


NeedsApproval = Literal["never", "unless_allowed", "always"]


class ActionInfo(BaseModel):
    """An action as HTTP clients and MCP tools see it."""

    name: str
    action_class: ActionClass
    description: str
    needs_approval: NeedsApproval
    """Whether a call from an MCP client waits for the user."""
    input_schema: dict[str, Any]


_APPROVAL_NOTE: dict[NeedsApproval, str] = {
    "never": "Read-only: runs straight away.",
    "unless_allowed": (
        "Needs the user's approval unless they've allowed {cls} actions for this session. "
        'When it does, the result is {{"status": "pending", "approval_id", "summary"}} and '
        "nothing has run yet. Tell the user what you asked for, then check later with "
        "approval_status."
    ),
    "always": (
        "Destructive: always needs the user's approval. The result is "
        '{{"status": "pending", "approval_id", "summary"}} and nothing has run yet. '
        "Tell the user what you asked for, then check later with approval_status."
    ),
}


def needs_approval(action_class: ActionClass) -> NeedsApproval:
    match action_class:
        case ActionClass.READ:
            return "never"
        case ActionClass.WRITE | ActionClass.NETWORK:
            return "unless_allowed"
        case ActionClass.DESTRUCTIVE:
            return "always"


def describe(spec: "ActionSpec[Any, Any]") -> ActionInfo:
    """The action's description with a note on approval, and its input schema."""
    need = needs_approval(spec.action_class)
    note = _APPROVAL_NOTE[need].format(cls=spec.action_class.value)
    text = f"{spec.description}\n\n{note}" if spec.description else note
    return ActionInfo(
        name=spec.name,
        action_class=spec.action_class,
        description=text,
        needs_approval=need,
        input_schema=spec.input_model.model_json_schema(),
    )


_ACTION_NAME = re.compile(r"^[a-z][a-z0-9_]{0,63}\Z")


class ActionRegistry:
    def __init__(self) -> None:
        self._actions: dict[str, ActionSpec[Any, Any]] = {}

    def action[I: BaseModel, O: BaseModel](
        self,
        name: str,
        *,
        action_class: ActionClass | str,
        input: type[I],
        output: type[O],
        summary: Callable[[I], str],
        audit: Callable[[I, O], AuditResult] | None = None,
        description: str | None = None,
    ) -> Callable[[ActionFunc[I, O]], ActionFunc[I, O]]:
        """Register a core function. Use it as a decorator.

        `summary` turns the arguments into one line for the approvals screen.
        `audit` turns the arguments and result into the summary the audit log keeps;
        without it the log records only that the call succeeded.
        `description` says what the action does and returns; without it the
        function's docstring is used.
        """
        if not _ACTION_NAME.match(name):
            raise ValueError(f"action name {name!r} must be lower_snake_case, like data_query")
        klass = ActionClass(action_class)

        def register(func: ActionFunc[I, O]) -> ActionFunc[I, O]:
            if name in self._actions:
                raise StelleError(
                    "action_already_registered",
                    f"An action called {name!r} is already registered. Pick another name.",
                )
            self._actions[name] = ActionSpec(
                name=name,
                action_class=klass,
                input_model=input,
                output_model=output,
                func=func,
                summarize=summary,
                audit=audit,
                description=description or _unwrap(inspect.getdoc(func) or ""),
            )
            return func

        return register

    def get(self, name: str) -> ActionSpec[Any, Any]:
        try:
            return self._actions[name]
        except KeyError:
            raise StelleError(
                "action_not_found",
                f"There's no action called {name!r}. Check the name against the tool list.",
            ) from None

    def __contains__(self, name: object) -> bool:
        return name in self._actions

    def __iter__(self) -> Iterator[ActionSpec[Any, Any]]:
        return iter(self._actions.values())

    def names(self) -> list[str]:
        return sorted(self._actions)

    def describe(self) -> list[ActionInfo]:
        return [describe(self._actions[name]) for name in self.names()]


def _unwrap(doc: str) -> str:
    """Join a docstring's wrapped lines, keeping blank lines between paragraphs."""
    return "\n\n".join(" ".join(p.split()) for p in doc.split("\n\n") if p.strip())


def execute[I: BaseModel, O: BaseModel](spec: ActionSpec[I, O], ctx: ActionContext, args: I) -> O:
    """Run an action with validated arguments and check what it returns."""
    output = spec.func(ctx, args)
    if not isinstance(output, spec.output_model):  # pyright: ignore[reportUnnecessaryIsInstance]
        raise TypeError(
            f"action {spec.name} returned {type(output).__name__}, not {spec.output_model.__name__}"
        )
    return output


registry = ActionRegistry()
"""The registry core modules add their actions to."""

action = registry.action
