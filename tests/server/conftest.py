from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from stelle.core import builtin
from stelle.core.actions import ActionRegistry
from stelle.core.dispatcher import Dispatcher
from stelle.core.secrets import KeyringStore, Secrets
from stelle.core.workspace import Workspace
from stelle.server.app import create_app
from stelle.server.auth import Credentials, cookie_name
from tests.core.helpers import SECRET_NAME, SECRET_VALUE, InMemoryKeyring, register_leaky

PORT = 7240
BASE = f"http://127.0.0.1:{PORT}"


@pytest.fixture
def workspace(tmp_path: Path) -> Workspace:
    return Workspace.init(tmp_path / "ws")


@pytest.fixture
def registry() -> ActionRegistry:
    reg = ActionRegistry()
    builtin.register(reg)
    register_leaky(reg)
    return reg


@pytest.fixture
def dispatcher(workspace: Workspace, registry: ActionRegistry) -> Dispatcher:
    store = KeyringStore(InMemoryKeyring())
    store.set(SECRET_NAME, SECRET_VALUE)
    return Dispatcher(workspace, secrets=Secrets(store), registry=registry)


@pytest.fixture
def credentials() -> Credentials:
    return Credentials()


@pytest.fixture
def static_dir(tmp_path: Path) -> Path:
    """Empty by default, so the placeholder page is served."""
    folder = tmp_path / "static"
    folder.mkdir()
    return folder


class Clients:
    def __init__(self, app_client: TestClient, credentials: Credentials) -> None:
        self.anon = app_client
        app = app_client.app
        self.ui = TestClient(app, base_url=BASE, follow_redirects=False)
        self.ui.cookies.set(cookie_name(PORT), credentials.ui_token)
        self.cli = TestClient(
            app, base_url=BASE, headers={"Authorization": f"Bearer {credentials.cli_token}"}
        )
        self.mcp = TestClient(
            app,
            base_url=BASE,
            headers={
                "Authorization": f"Bearer {credentials.mcp_token}",
                "X-Stelle-Client": "claude-code",
            },
        )

    def by_name(self, name: str) -> TestClient:
        client: TestClient = getattr(self, name)
        return client


@pytest.fixture
def clients(
    workspace: Workspace, dispatcher: Dispatcher, credentials: Credentials, static_dir: Path
) -> Iterator[Clients]:
    app = create_app(
        workspace,
        dispatcher.settings,
        dispatcher,
        credentials=credentials,
        port=PORT,
        static_dir=static_dir,
    )
    with TestClient(app, base_url=BASE, follow_redirects=False) as anon:
        yield Clients(anon, credentials)
