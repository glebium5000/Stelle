from collections.abc import Iterator
from pathlib import Path

import pytest
from fixtures import game_events, messy, transactions

import stelle.data  # registers the data actions
from stelle.core.actions import Actor
from stelle.core.actions import registry as default_registry
from stelle.core.dispatcher import Dispatcher
from stelle.core.secrets import KeyringStore, Secrets
from stelle.core.workspace import Workspace
from stelle.data.engine import DataEngine, close_all
from tests.core.helpers import SECRET_NAME, SECRET_VALUE, InMemoryKeyring

assert stelle.data.actions

UI = Actor.parse("ui")
MCP = Actor.parse("mcp:test")


@pytest.fixture(autouse=True)
def _close_engines() -> Iterator[None]:
    yield
    close_all()


@pytest.fixture
def workspace(tmp_path: Path) -> Workspace:
    return Workspace.init(tmp_path / "ws")


@pytest.fixture
def secrets() -> Secrets:
    store = KeyringStore(InMemoryKeyring())
    store.set(SECRET_NAME, SECRET_VALUE)
    return Secrets(store)


@pytest.fixture
def dispatcher(workspace: Workspace, secrets: Secrets) -> Dispatcher:
    return Dispatcher(workspace, secrets=secrets, registry=default_registry)


@pytest.fixture
def engine(dispatcher: Dispatcher) -> DataEngine:
    """The engine the dispatcher's actions use, so tests can reach inside."""
    from stelle.data.engine import engine_for

    return engine_for(dispatcher._context(UI))  # pyright: ignore[reportPrivateUsage]


@pytest.fixture(scope="session")
def fixture_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    folder = tmp_path_factory.mktemp("fixtures")
    transactions.generate(folder / "transactions.parquet")
    game_events.generate(folder / "game_events.parquet")
    messy.generate(folder / "messy")
    return folder


@pytest.fixture
def data_dir(workspace: Workspace, fixture_dir: Path) -> Path:
    """The fixtures copied into the workspace's data/ folder."""
    import shutil

    target = workspace.root / "data"
    shutil.copytree(fixture_dir, target)
    return target
