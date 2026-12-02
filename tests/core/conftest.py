from pathlib import Path

import pytest

from stelle.core.actions import ActionRegistry
from stelle.core.dispatcher import Dispatcher
from stelle.core.secrets import KeyringStore, Secrets
from stelle.core.workspace import Workspace
from tests.core.helpers import (
    ACTIONS,
    SECRET_NAME,
    SECRET_VALUE,
    Calls,
    InMemoryKeyring,
    NoteIn,
    NoteOut,
    audit_summary,
    make_action,
    summarize,
)


@pytest.fixture
def calls() -> Calls:
    return Calls()


@pytest.fixture
def registry(calls: Calls) -> ActionRegistry:
    """Four dummy actions, one per action class."""
    reg = ActionRegistry()
    for name, klass in ACTIONS.items():
        reg.action(
            name,
            action_class=klass,
            input=NoteIn,
            output=NoteOut,
            summary=summarize,
            audit=audit_summary,
        )(make_action(calls, name))
    return reg


@pytest.fixture
def workspace(tmp_path: Path) -> Workspace:
    return Workspace.init(tmp_path / "ws")


@pytest.fixture
def keyring_backend() -> InMemoryKeyring:
    return InMemoryKeyring()


@pytest.fixture
def secrets(keyring_backend: InMemoryKeyring) -> Secrets:
    store = KeyringStore(keyring_backend)
    store.set(SECRET_NAME, SECRET_VALUE)
    return Secrets(store)


@pytest.fixture
def dispatcher(workspace: Workspace, registry: ActionRegistry, secrets: Secrets) -> Dispatcher:
    return Dispatcher(workspace, secrets=secrets, registry=registry)
