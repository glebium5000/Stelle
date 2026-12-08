"""OAuth 2.0: client credentials and sign-in with PKCE against a fake provider, token
storage and refresh, the callback route, and what MCP clients may do with tokens."""

import json
import logging
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from stelle.api.engine import ApiEngine
from stelle.api.oauth import REFRESH_SUFFIX, TokenStatus
from stelle.api.schema import ReadRequestOut, SendOut
from stelle.core.actions import registry as default_registry
from stelle.core.approvals import ApprovalStatus
from stelle.core.dispatcher import Completed, Dispatcher, Pending
from stelle.core.errors import StelleError
from stelle.core.secrets import EnvStore, Secrets
from stelle.core.workspace import Workspace
from stelle.server.api_routes import callback_url
from stelle.server.app import create_app
from stelle.server.auth import CLIENT_HEADER, Credentials
from tests.api import oauth_server, server
from tests.api.conftest import CLI, MCP, UI, Write, allow
from tests.api.oauth_server import CLIENT_ID, CLIENT_SECRET, Provider

CLIENT_SECRET_NAME = "oauth_client"
MCP_ACTOR = "mcp:test"


@pytest.fixture(scope="module")
def running_provider() -> Iterator[Provider]:
    with oauth_server.running() as provider:
        yield provider


@pytest.fixture
def provider(running_provider: Provider) -> Provider:
    running_provider.reset()
    return running_provider


@pytest.fixture
def oauth(write: Write, provider: Provider, engine: ApiEngine, secrets: Secrets) -> str:
    """A collection whose auth is OAuth 2.0 client credentials. Returns the request."""
    secrets.store.set(CLIENT_SECRET_NAME, CLIENT_SECRET)
    allow(engine, CLIENT_SECRET_NAME, "127.0.0.1")
    write(
        "auth/collection.yaml",
        f"""
        name: Auth
        auth:
          type: oauth2
          grant: client_credentials
          token_url: {provider.url}/token
          client_id: {CLIENT_ID}
          client_secret: "{{{{secret:{CLIENT_SECRET_NAME}}}}}"
          scopes: [read]
        """,
    )
    write("auth/me.yaml", f"name: Me\nurl: {provider.url}/api/me\n")
    return "auth/me"


@pytest.fixture
def pkce(write: Write, provider: Provider, engine: ApiEngine, secrets: Secrets) -> str:
    """A collection that signs in with the authorisation code grant and PKCE."""
    secrets.store.set(CLIENT_SECRET_NAME, CLIENT_SECRET)
    allow(engine, CLIENT_SECRET_NAME, "127.0.0.1")
    write(
        "login/collection.yaml",
        f"""
        name: Login
        auth:
          type: oauth2
          grant: authorization_code
          authorization_url: {provider.url}/authorize
          token_url: {provider.url}/token
          client_id: {CLIENT_ID}
          client_secret: "{{{{secret:{CLIENT_SECRET_NAME}}}}}"
          scopes: [read, write]
        """,
    )
    write("login/me.yaml", f"name: Me\nurl: {provider.url}/api/me\n")
    return "login/me"


def _send(dispatcher: Dispatcher, request: str, actor: str = "ui", **more: Any) -> SendOut:
    result = dispatcher.call(
        "api_send_saved", {"request": request, "wait_seconds": 20, **more}, actor
    )
    assert isinstance(result, Completed), result
    return SendOut.model_validate(result.output)


def _refused(dispatcher: Dispatcher, request: str, actor: str = "ui") -> StelleError:
    """The error a send is refused with, before anything goes to the API."""
    with pytest.raises(StelleError) as caught:
        dispatcher.call("api_send_saved", {"request": request, "wait_seconds": 20}, actor)
    return caught.value


def _token(engine: ApiEngine) -> TokenStatus:
    statuses = engine.oauth.statuses()
    assert len(statuses) == 1, statuses
    return statuses[0]


def _files_hold(workspace: Workspace, values: list[str]) -> list[str]:
    """Files under the workspace that hold any of `values`."""
    found: list[str] = []
    for path in Path(workspace.root).rglob("*"):
        if path.is_file():
            data = path.read_bytes()
            found += [f"{path}: {v[:6]}..." for v in values if v.encode() in data]
    return found


# Client credentials


def test_client_credentials_gets_stores_and_sends_a_token(
    dispatcher: Dispatcher,
    engine: ApiEngine,
    oauth: str,
    provider: Provider,
    workspace: Workspace,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    out = _send(dispatcher, oauth)
    assert out.response is not None and out.response.status == 200, out
    assert provider.grants() == ["client_credentials"]
    assert provider.requests[0]["auth"] == "basic"
    assert provider.requests[0]["scope"] == "read"

    status = _token(engine)
    assert status.name.startswith("oauth-auth-")
    assert status.token_set and not status.expired and status.has_refresh
    assert status.describe().startswith("token set, expires at ")
    assert sorted(status.hosts) == ["127.0.0.1"]
    stored = engine.secrets.store.get(status.name)
    assert stored in provider.tokens
    assert engine.secrets.store.get(status.name + REFRESH_SUFFIX) in provider.refresh_tokens

    # A second send uses the stored token without asking for another.
    again = _send(dispatcher, oauth)
    assert again.response is not None and again.response.status == 200
    assert provider.grants() == ["client_credentials"]
    assert provider.api_calls == [stored, stored]

    # Nothing token-shaped anywhere: files, history, audit, results, logs.
    secret_values = [*provider.issued(), CLIENT_SECRET]
    assert _files_hold(workspace, secret_values) == []
    for value in secret_values:
        assert value not in json.dumps(out.model_dump(mode="json"))
        assert value not in caplog.text
    assert out.request is not None
    sent = {h.name.lower(): h.value for h in out.request.headers}
    assert sent["authorization"] == f"Bearer secret:{status.name}"


def test_a_token_near_expiry_is_refreshed_before_the_send(
    dispatcher: Dispatcher, engine: ApiEngine, oauth: str, provider: Provider
) -> None:
    provider.expires_in = 30  # inside the leeway, so the next send refreshes first
    _send(dispatcher, oauth)
    first = engine.secrets.store.get(_token(engine).name)
    provider.expires_in = 3600
    out = _send(dispatcher, oauth)
    assert out.response is not None and out.response.status == 200
    assert provider.grants() == ["client_credentials", "refresh_token"]
    assert engine.secrets.store.get(_token(engine).name) != first
    assert provider.api_calls[-1] == engine.secrets.store.get(_token(engine).name)


def test_an_expired_token_without_a_refresh_token_is_fetched_again(
    dispatcher: Dispatcher, engine: ApiEngine, oauth: str, provider: Provider
) -> None:
    provider.issue_refresh = False
    provider.expires_in = 1
    _send(dispatcher, oauth)
    assert not _token(engine).has_refresh
    out = _send(dispatcher, oauth)
    assert out.response is not None and out.response.status == 200
    assert provider.grants() == ["client_credentials", "client_credentials"]


def test_a_401_with_a_stored_token_gets_one_new_token_and_one_retry(
    dispatcher: Dispatcher, engine: ApiEngine, oauth: str, provider: Provider
) -> None:
    _send(dispatcher, oauth)
    provider.forget_all()  # revoked at the provider; Stelle still thinks it's good
    out = _send(dispatcher, oauth)
    assert out.response is not None and out.response.status == 200
    assert provider.grants() == ["client_credentials", "refresh_token"]
    assert len(provider.api_calls) == 3
    assert any("refused the stored OAuth token" in w for w in out.warnings), out.warnings

    provider.refuse_all = True
    refused = _send(dispatcher, oauth)
    assert refused.response is not None and refused.response.status == 401
    # One new token and one retry, then it stops.
    assert len(provider.api_calls) == 5
    assert provider.grants() == ["client_credentials", "refresh_token", "refresh_token"]


def test_a_401_with_a_fresh_token_is_not_retried(
    dispatcher: Dispatcher, oauth: str, provider: Provider
) -> None:
    provider.refuse_all = True
    out = _send(dispatcher, oauth)
    assert out.response is not None and out.response.status == 401
    assert len(provider.api_calls) == 1
    assert provider.grants() == ["client_credentials"]


def test_a_wrong_client_secret_says_what_the_provider_said(
    dispatcher: Dispatcher, engine: ApiEngine, oauth: str, provider: Provider
) -> None:
    engine.secrets.store.set(CLIENT_SECRET_NAME, "wrong-secret-value")
    error = _refused(dispatcher, oauth)
    assert error.code == "oauth_token_failed"
    assert "invalid_client" in error.message
    assert "wrong-secret-value" not in error.message
    assert engine.oauth.statuses() == []
    assert provider.api_calls == []


def test_the_client_secret_must_be_allowed_to_the_token_host(
    dispatcher: Dispatcher, engine: ApiEngine, oauth: str, provider: Provider
) -> None:
    allow(engine, CLIENT_SECRET_NAME, "auth.example.com")
    assert _refused(dispatcher, oauth).code == "secret_host_not_allowed"
    assert provider.requests == []


def test_a_read_only_secret_store_refuses_to_keep_a_token(
    workspace: Workspace, oauth: str, provider: Provider
) -> None:
    store = EnvStore({"STELLE_SECRET_OAUTH_CLIENT": CLIENT_SECRET})
    env_dispatcher = Dispatcher(workspace, secrets=Secrets(store), registry=default_registry)
    from stelle.api.engine import close_engine, engine_for

    close_engine(workspace)  # the one the fixtures made reads the keyring
    engine = engine_for(env_dispatcher._context(UI))  # pyright: ignore[reportPrivateUsage]
    allow(engine, CLIENT_SECRET_NAME, "127.0.0.1")
    assert _refused(env_dispatcher, oauth).code == "secret_store_read_only"


# MCP clients and tokens


def test_mcp_sees_the_token_in_uses_and_a_send_always_asks(
    dispatcher: Dispatcher, engine: ApiEngine, oauth: str, provider: Provider
) -> None:
    _send(dispatcher, oauth)
    name = _token(engine).name
    read = dispatcher.call("api_read_request", {"request": oauth}, MCP_ACTOR)
    assert isinstance(read, Completed)
    uses = ReadRequestOut.model_validate(read.output).uses
    assert f"secret:{name}" in uses
    assert f"secret:{CLIENT_SECRET_NAME}" in uses

    dispatcher.allowances.grant("network", "ui")
    pending = dispatcher.call("api_send_saved", {"request": oauth, "uses": uses}, MCP_ACTOR)
    assert isinstance(pending, Pending)
    approval = dispatcher.approve(pending.approval_id, "ui")
    assert approval.status == ApprovalStatus.APPROVED
    assert approval.result is not None
    sent = SendOut.model_validate(approval.result)
    assert sent.response is not None and sent.response.status == 200
    assert engine.secrets.store.get(name) not in json.dumps(approval.model_dump(mode="json"))


def test_mcp_must_declare_the_token(
    dispatcher: Dispatcher, engine: ApiEngine, oauth: str, provider: Provider
) -> None:
    dispatcher.allowances.grant("network", "ui")
    result = dispatcher.call(
        "api_send_saved",
        {"request": oauth, "uses": [f"secret:{CLIENT_SECRET_NAME}"]},
        MCP_ACTOR,
    )
    assert isinstance(result, Pending)
    approval = dispatcher.approve(result.approval_id, "ui")
    assert approval.error is not None and approval.error.code == "secret_not_declared"
    assert provider.requests == []


def test_a_token_mcp_fetches_goes_only_to_the_token_host(
    dispatcher: Dispatcher, engine: ApiEngine, write: Write, oauth: str, provider: Provider
) -> None:
    # The API is on localhost, the provider on 127.0.0.1: the same server, two hosts.
    other = provider.url.replace("127.0.0.1", "localhost")
    write("auth/elsewhere.yaml", f"name: Elsewhere\nurl: {other}/api/me\n")
    read = dispatcher.call("api_read_request", {"request": "auth/elsewhere"}, MCP_ACTOR)
    assert isinstance(read, Completed)
    uses = ReadRequestOut.model_validate(read.output).uses
    pending = dispatcher.call(
        "api_send_saved", {"request": "auth/elsewhere", "uses": uses}, MCP_ACTOR
    )
    assert isinstance(pending, Pending)
    approval = dispatcher.approve(pending.approval_id, "ui")
    assert approval.error is not None and approval.error.code == "secret_host_not_allowed"
    assert "OAuth 2.0 token" in approval.error.message
    assert _token(engine).hosts == ["127.0.0.1"]
    assert provider.api_calls == []

    # The user's own send doesn't widen the list either. Only the user saying so does.
    assert _refused(dispatcher, "auth/elsewhere", "cli").code == "secret_host_not_allowed"
    engine.hosts.set(_token(engine).name, ["127.0.0.1", "localhost"], "cli")
    sent = _send(dispatcher, "auth/elsewhere", "cli")
    assert sent.response is not None and sent.response.status == 200


def test_mcp_cant_start_a_sign_in(engine: ApiEngine, pkce: str) -> None:
    with pytest.raises(StelleError) as caught:
        engine.start_login(pkce, None, MCP, "http://127.0.0.1:1/oauth/callback")
    assert caught.value.code == "approval_not_allowed"
    assert "stelle api auth login" in caught.value.message


# Sign-in with PKCE, through Stelle's own server


@pytest.fixture
def stelle(
    dispatcher: Dispatcher, workspace: Workspace
) -> Iterator[tuple[server.TestServer, Credentials]]:
    credentials = Credentials()

    def make(port: int) -> Any:
        return create_app(
            workspace, dispatcher.settings, dispatcher, credentials=credentials, port=port
        )

    with server.running(make=make) as running:
        yield running, credentials


def _browser() -> httpx.Client:
    return httpx.Client(follow_redirects=True, trust_env=False, timeout=10)


def test_pkce_signs_in_stores_the_token_and_sends(
    dispatcher: Dispatcher,
    engine: ApiEngine,
    pkce: str,
    provider: Provider,
    stelle: tuple[server.TestServer, Credentials],
    workspace: Workspace,
) -> None:
    app, credentials = stelle
    cli = httpx.Client(
        base_url=app.url,
        headers={"Authorization": f"Bearer {credentials.cli_token}"},
        trust_env=False,
    )
    started = cli.post("/api/oauth/logins", json={"request": pkce}).json()
    url = started["authorization_url"]
    assert "code_challenge_method=S256" in url and "state=" in url
    assert CLIENT_SECRET not in url

    with _browser() as browser:
        page = browser.get(url)
    assert page.status_code == 200, page.text
    assert "Signed in" in page.text
    assert str(page.url).startswith(callback_url(app.port))

    status = cli.get(f"/api/oauth/logins/{started['login_id']}").json()
    assert status["status"] == "done"
    assert status["token"]["token_set"] is True
    assert provider.grants() == ["authorization_code"]
    assert provider.requests[0]["code_verifier"]

    out = _send(dispatcher, pkce)
    assert out.response is not None and out.response.status == 200
    assert _token(engine).hosts == ["127.0.0.1"]

    # The same redirect again is refused: each state works once.
    with _browser() as browser:
        replay = browser.get(str(page.url))
    assert replay.status_code == 400
    assert "already been used" in replay.text
    assert _files_hold(workspace, provider.issued()) == []

    summary = cli.get("/api/oauth/token-status", params={"request": pkce}).json()
    assert summary["summary"].startswith("token set, expires at ")
    assert "at-" not in json.dumps(summary)


def test_a_forged_state_is_refused(
    engine: ApiEngine, pkce: str, provider: Provider, stelle: tuple[server.TestServer, Credentials]
) -> None:
    app, _ = stelle
    started = engine.start_login(pkce, None, UI, callback_url(app.port))
    with _browser() as browser:
        forged = browser.get(f"{app.url}/oauth/callback", params={"state": "x" * 43, "code": "c"})
        assert forged.status_code == 400
        assert "one Stelle started" in forged.text
        provider.wrong_state = True
        wrong = browser.get(started.authorization_url)
    assert wrong.status_code == 400
    assert engine.logins.status(started.login_id).status == "waiting"
    assert provider.requests == []


def test_a_refusal_at_the_provider_fails_the_sign_in(
    engine: ApiEngine, pkce: str, provider: Provider, stelle: tuple[server.TestServer, Credentials]
) -> None:
    app, _ = stelle
    provider.deny = True
    started = engine.start_login(pkce, None, CLI, callback_url(app.port))
    with _browser() as browser:
        page = browser.get(started.authorization_url)
    assert page.status_code == 400
    status = engine.logins.status(started.login_id)
    assert status.status == "failed"
    assert status.error is not None and "access_denied" in status.error


def test_the_callback_needs_no_token_but_the_login_routes_do(
    pkce: str, stelle: tuple[server.TestServer, Credentials]
) -> None:
    app, credentials = stelle
    plain = httpx.Client(base_url=app.url, trust_env=False)
    assert plain.get("/oauth/callback").status_code == 400
    assert plain.post("/oauth/callback").status_code == 405
    assert plain.post("/api/oauth/logins", json={"request": pkce}).status_code == 401
    mcp = httpx.Client(
        base_url=app.url,
        headers={"Authorization": f"Bearer {credentials.mcp_token}", CLIENT_HEADER: "test"},
        trust_env=False,
    )
    refused = mcp.post("/api/oauth/logins", json={"request": pkce})
    assert refused.status_code == 403
    assert mcp.get("/api/oauth/token-status", params={"request": pkce}).status_code == 403


def test_sign_in_needs_the_authorisation_code_grant(engine: ApiEngine, oauth: str) -> None:
    with pytest.raises(StelleError) as caught:
        engine.start_login(oauth, None, UI, "http://127.0.0.1:1/oauth/callback")
    assert caught.value.code == "invalid_auth"


def test_a_send_before_sign_in_says_to_sign_in(dispatcher: Dispatcher, pkce: str) -> None:
    error = _refused(dispatcher, pkce)
    assert error.code == "oauth_login_required"
    assert "stelle api auth login" in error.message


def test_routes_through_a_test_client(
    dispatcher: Dispatcher, workspace: Workspace, oauth: str, provider: Provider
) -> None:
    credentials = Credentials()
    app = create_app(workspace, dispatcher.settings, dispatcher, credentials=credentials, port=7241)
    client = TestClient(
        app,
        base_url="http://127.0.0.1:7241",
        headers={"Authorization": f"Bearer {credentials.ui_token}"},
    )
    empty = client.get("/api/oauth/token-status", params={"request": oauth}).json()
    assert empty["token_set"] is False and empty["summary"] == "no token yet"
    missing = client.get("/api/oauth/logins/nope")
    assert missing.status_code == 404
    assert missing.json()["code"] == "login_not_found"


def test_get_a_client_credentials_token_from_the_ui(
    dispatcher: Dispatcher, workspace: Workspace, oauth: str, pkce: str, provider: Provider
) -> None:
    credentials = Credentials()
    app = create_app(workspace, dispatcher.settings, dispatcher, credentials=credentials, port=7241)
    user = TestClient(
        app,
        base_url="http://127.0.0.1:7241",
        headers={"Authorization": f"Bearer {credentials.ui_token}"},
    )
    before = len([t for t in provider.every_token if t.startswith("at-")])
    got = user.post("/api/oauth/tokens", json={"request": oauth})
    assert got.status_code == 200, got.text
    assert got.json()["token_set"] is True
    assert not any(token in got.text for token in provider.every_token)
    again = user.post("/api/oauth/tokens", json={"request": oauth}).json()
    assert again["token_set"] is True
    access = [t for t in provider.every_token if t.startswith("at-")]
    assert len(access) == before + 2  # a new token each time, not the stored one

    sign_in = user.post("/api/oauth/tokens", json={"request": pkce})
    assert sign_in.status_code == 400 and sign_in.json()["code"] == "invalid_auth"
    mcp = TestClient(
        app,
        base_url="http://127.0.0.1:7241",
        headers={"Authorization": f"Bearer {credentials.mcp_token}", "X-Stelle-Client": "t"},
    )
    assert mcp.post("/api/oauth/tokens", json={"request": oauth}).status_code == 403


def test_a_fixed_redirect_port_must_match_the_server(
    dispatcher: Dispatcher, workspace: Workspace, oauth: str
) -> None:
    dispatcher.settings.api.oauth_redirect_port = 7300
    credentials = Credentials()
    app = create_app(workspace, dispatcher.settings, dispatcher, credentials=credentials, port=7241)
    client = TestClient(
        app,
        base_url="http://127.0.0.1:7241",
        headers={"Authorization": f"Bearer {credentials.ui_token}"},
    )
    response = client.post("/api/oauth/logins", json={"request": oauth})
    assert response.status_code == 400
    body = response.json()
    assert body["code"] == "oauth_redirect_port_mismatch"
    assert "7300" in body["message"] and "7241" in body["message"]


def test_a_fixed_port_is_bound_exactly() -> None:
    from stelle.server.runtime import bind

    taken = bind(None)
    port = taken.getsockname()[1]
    try:
        with pytest.raises(StelleError) as info:
            bind(port, exact=True)
        assert info.value.code == "no_free_port"
        assert "api.oauth_redirect_port" in info.value.message
        other = bind(port)  # without exact it takes the next free one
        assert other.getsockname()[1] != port
        other.close()
    finally:
        taken.close()
