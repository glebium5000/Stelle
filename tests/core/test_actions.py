import pytest

from stelle.core.actions import ActionClass, ActionContext, ActionRegistry, Actor
from stelle.core.errors import StelleError
from tests.core.helpers import NoteIn, NoteOut


def _noop(ctx: ActionContext, args: NoteIn) -> NoteOut:
    return NoteOut(text=args.text)


def test_register_and_get() -> None:
    reg = ActionRegistry()
    reg.action(
        "data_query", action_class="read", input=NoteIn, output=NoteOut, summary=lambda a: a.text
    )(_noop)

    spec = reg.get("data_query")
    assert spec.action_class is ActionClass.READ
    assert spec.input_model is NoteIn
    assert spec.output_model is NoteOut
    assert spec.summary(NoteIn(text="hello")) == "hello"
    assert "data_query" in reg
    assert reg.names() == ["data_query"]


def test_register_twice_fails() -> None:
    reg = ActionRegistry()
    register = reg.action(
        "save", action_class="write", input=NoteIn, output=NoteOut, summary=lambda a: ""
    )
    register(_noop)
    with pytest.raises(StelleError) as err:
        register(_noop)
    assert err.value.code == "action_already_registered"


def test_unknown_action() -> None:
    with pytest.raises(StelleError) as err:
        ActionRegistry().get("nope")
    assert err.value.code == "action_not_found"


def test_unknown_action_class() -> None:
    with pytest.raises(ValueError):
        ActionRegistry().action(
            "x", action_class="dangerous", input=NoteIn, output=NoteOut, summary=lambda a: ""
        )


def test_bad_action_name() -> None:
    with pytest.raises(ValueError):
        ActionRegistry().action(
            "Data Query", action_class="read", input=NoteIn, output=NoteOut, summary=lambda a: ""
        )


@pytest.mark.parametrize(
    ("value", "kind", "client"),
    [("ui", "ui", None), ("cli", "cli", None), ("mcp:claude-code", "mcp", "claude-code")],
)
def test_actor_parse(value: str, kind: str, client: str | None) -> None:
    actor = Actor.parse(value)
    assert actor.kind == kind
    assert actor.client == client
    assert str(actor) == value


@pytest.mark.parametrize("value", ["", "mcp", "mcp:", "web", "mcp:has space", "UI"])
def test_actor_parse_rejects(value: str) -> None:
    with pytest.raises(StelleError) as err:
        Actor.parse(value)
    assert err.value.code == "invalid_actor"
