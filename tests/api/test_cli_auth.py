"""`stelle api auth login` and `stelle api auth status`."""

import json
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from typer.testing import CliRunner

from stelle.api.engine import ApiEngine
from stelle.cli import api as api_cli
from stelle.cli import app
from stelle.core.dispatcher import Dispatcher
from stelle.core.secrets import Secrets
from stelle.core.workspace import Workspace
from stelle.server.app import create_app
from stelle.server.auth import Credentials
from stelle.server.runtime import CliInfo
from tests.api import oauth_server, server
from tests.api.conftest import Write, allow
from tests.api.oauth_server import CLIENT_ID, CLIENT_SECRET, Provider


@pytest.fixture(scope="module")
def running_provider() -> Iterator[Provider]:
    with oauth_server.running() as provider:
        yield provider


@pytest.fixture
def provider(running_provider: Provider) -> Provider:
    running_provider.reset()
    return running_provider


@pytest.fixture
def login(write: Write, provider: Provider, engine: ApiEngine, secrets: Secrets) -> str:
    secrets.store.set("client", CLIENT_SECRET)
    allow(engine, "client", "127.0.0.1")
    write(
        "login/collection.yaml",
        f"""
        auth:
          type: oauth2
          grant: authorization_code
          authorization_url: {provider.url}/authorize
          token_url: {provider.url}/token
          client_id: {CLIENT_ID}
          client_secret: "{{{{secret:client}}}}"
        """,
    )
    write("login/me.yaml", f"url: {provider.url}/api/me\n")
    return "login/me"


def _run(workspace: Workspace, *args: str) -> Any:
    return CliRunner().invoke(app, [*args, "--workspace", str(workspace.root)])


@pytest.fixture
def stelle(
    dispatcher: Dispatcher, workspace: Workspace, monkeypatch: pytest.MonkeyPatch
) -> Iterator[server.TestServer]:
    """Stelle's server, running for real, as the CLI finds it."""
    credentials = Credentials()

    def make(port: int) -> Any:
        return create_app(
            workspace, dispatcher.settings, dispatcher, credentials=credentials, port=port
        )

    with server.running(make=make) as running:
        info = CliInfo(port=running.port, pid=1, cli_token=credentials.cli_token)

        def running_cli(ws: Workspace) -> CliInfo:
            return info

        monkeypatch.setattr(api_cli, "running_cli", running_cli)
        monkeypatch.setattr(api_cli, "LOGIN_POLL_SECONDS", 0.05)
        yield running


def test_login_opens_the_browser_and_waits_for_the_token(
    workspace: Workspace,
    login: str,
    provider: Provider,
    stelle: server.TestServer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    opened: list[str] = []

    def browser(url: str) -> bool:
        opened.append(url)
        with httpx.Client(follow_redirects=True, trust_env=False) as client:
            assert client.get(url).status_code == 200
        return True

    monkeypatch.setattr(api_cli, "open_browser", browser)
    result = _run(workspace, "api", "auth", "login", login)
    assert result.exit_code == 0, result.output
    assert len(opened) == 1 and "code_challenge=" in opened[0]
    assert "Signed in. token set, expires at " in result.output
    for token in provider.issued():
        assert token not in result.output

    status = _run(workspace, "api", "auth", "status", login)
    assert status.exit_code == 0, status.output
    assert ": token set, expires at " in status.output
    assert "It may be sent to 127.0.0.1." in status.output


def test_login_prints_the_address_without_a_browser(
    workspace: Workspace,
    login: str,
    provider: Provider,
    stelle: server.TestServer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider.deny = True
    printed: list[str] = []

    def no_browser(url: str) -> bool:
        printed.append(url)
        return False  # no browser here, so the CLI prints the address

    def person_opens_it(seconds: float) -> None:
        # The person opens the printed address while the CLI waits.
        while printed:
            with httpx.Client(follow_redirects=True, trust_env=False) as client:
                client.get(printed.pop())

    monkeypatch.setattr(api_cli, "open_browser", no_browser)
    monkeypatch.setattr("time.sleep", person_opens_it)
    result = _run(workspace, "api", "auth", "login", login)
    assert result.exit_code == 1
    assert "Open this address in your browser" in result.output
    assert "access_denied" in result.output


def test_login_needs_the_server(workspace: Workspace, login: str) -> None:
    result = _run(workspace, "api", "auth", "login", login)
    assert result.exit_code == 1
    assert "stelle serve" in result.output


def test_status_without_a_server(
    workspace: Workspace,
    dispatcher: Dispatcher,
    login: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def make(ws: Workspace, passphrase: str | None) -> Dispatcher:
        return dispatcher

    monkeypatch.setattr(api_cli, "make_dispatcher", make)
    one = _run(workspace, "api", "auth", "status", login)
    assert one.exit_code == 0, one.output
    assert one.output.strip().endswith(": no token yet")

    every = _run(workspace, "api", "auth", "status")
    assert "Stelle keeps no OAuth 2.0 tokens yet." in every.output
    as_json = json.loads(_run(workspace, "api", "auth", "status", login, "--json").output)
    assert as_json["tokens"][0]["summary"] == "no token yet"
    assert as_json["tokens"][0]["token_set"] is False
