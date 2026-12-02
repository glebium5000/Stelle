import re
from pathlib import Path

import pytest
from typer.testing import CliRunner

from stelle.cli import approvals as approvals_cli
from stelle.cli import common
from stelle.core import builtin
from stelle.core.actions import ActionRegistry
from stelle.core.dispatcher import Dispatcher
from stelle.core.secrets import KeyringStore, Secrets
from stelle.core.workspace import Workspace
from tests.core.helpers import SECRET_NAME, SECRET_VALUE, InMemoryKeyring, register_leaky

ANSI = re.compile(r"\x1b\[[0-9;]*m")


def plain(text: str) -> str:
    """Strip colour codes. Rich adds them when CI forces colour output."""
    return ANSI.sub("", text)


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


@pytest.fixture
def workspace(tmp_path: Path) -> Workspace:
    return Workspace.init(tmp_path / "ws")


@pytest.fixture
def dispatcher(workspace: Workspace, monkeypatch: pytest.MonkeyPatch) -> Dispatcher:
    """The dispatcher the CLI uses when no server runs, with the leaky test actions."""
    registry = ActionRegistry()
    builtin.register(registry)
    register_leaky(registry)
    store = KeyringStore(InMemoryKeyring())
    store.set(SECRET_NAME, SECRET_VALUE)
    d = Dispatcher(workspace, secrets=Secrets(store), registry=registry)

    def make(ws: Workspace, passphrase: str | None) -> Dispatcher:
        return d

    monkeypatch.setattr(approvals_cli, "make_dispatcher", make)
    return d


@pytest.fixture
def at_terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pretend stdin is a terminal, as when a person runs the command."""
    monkeypatch.setattr(common, "stdin_is_tty", lambda: True)
    monkeypatch.setattr(approvals_cli, "stdin_is_tty", lambda: True)
