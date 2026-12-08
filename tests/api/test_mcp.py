"""Every API action from each actor, and the host list of each kind of secret from
each actor: a plain secret, an OAuth 2.0 token and SigV4 keys, from the UI, the CLI
and an MCP client with and without the `network` allowance."""

from collections.abc import Iterator
from typing import Any

import pytest

from stelle.api.engine import ApiEngine
from stelle.api.schema import ReadRequestOut, SendOut
from stelle.core.actions import registry as default_registry
from stelle.core.dispatcher import Completed, Dispatcher, Pending
from stelle.core.errors import StelleError
from stelle.core.secrets import Secrets
from tests.api import oauth_server
from tests.api.conftest import Write, allow
from tests.api.oauth_server import CLIENT_ID, CLIENT_SECRET, Provider
from tests.api.server import TestServer
from tests.api.test_actions import ACTIONS

MCP = "mcp:test"
ACTORS = ["ui", "cli", MCP]


def _args(name: str, send_id: str) -> dict[str, Any]:
    request = {"method": "GET", "url": "/echo"}
    return {
        "api_list_collections": {},
        "api_read_request": {"request": "demo/echo"},
        "api_list_environments": {"collection": "demo"},
        "api_history": {},
        "api_get_response": {"send_id": send_id},
        "api_send_status": {"send_id": send_id},
        "api_cancel_send": {"send_id": send_id},
        "api_request_diff": {"request": "demo/echo", "definition": request},
        "api_send_saved": {"request": "demo/echo", "environment": "local"},
        "api_send": {"request": request, "collection": "demo"},
        "api_save_request": {"request": "demo/other", "definition": request},
        "api_import_preview": {"curl": "curl https://api.example.com/items", "into": "demo"},
        "api_import": {"curl": "curl https://api.example.com/items", "into": "demo"},
        "api_export_code": {"request": "demo/echo", "format": "curl", "environment": "local"},
        "api_create_collection": {"name": "fresh"},
        "api_create_folder": {"parent": "demo", "name": "extra"},
        "api_rename_item": {"kind": "request", "path": "demo/echo", "name": "Echo again"},
        "api_move_item": {"kind": "request", "path": "demo/echo", "to": "demo", "position": 0},
        "api_duplicate_request": {"path": "demo/echo"},
        "api_delete_item": {"kind": "request", "path": "demo/echo"},
        "api_save_environment": {"collection": "demo", "name": "extra", "variables": {"a": "1"}},
        "api_delete_environment": {"collection": "demo", "name": "local"},
        "api_list_cookies": {"collection": "demo", "environment": "local"},
        "api_clear_cookies": {"collection": "demo", "environment": "local"},
    }[name]


@pytest.fixture
def send_id(dispatcher: Dispatcher, collection: str) -> str:
    done = dispatcher.call("api_send_saved", {"request": "demo/echo", "environment": "local"}, "ui")
    assert isinstance(done, Completed)
    return SendOut.model_validate(done.output).send_id


def test_the_matrix_covers_every_action() -> None:
    registered = {n for n in default_registry.names() if n.startswith("api_")}
    assert registered == set(ACTIONS)


@pytest.mark.parametrize("actor", ACTORS)
@pytest.mark.parametrize("name", sorted(ACTIONS))
def test_every_action_from_each_actor(
    dispatcher: Dispatcher, send_id: str, name: str, actor: str
) -> None:
    result = dispatcher.call(name, _args(name, send_id), actor)
    asks = actor == MCP and ACTIONS[name] != "read"
    assert isinstance(result, Pending if asks else Completed), result
    if asks:
        assert isinstance(result, Pending)
        approval = dispatcher.approve(result.approval_id, "ui")
        assert approval.error is None, approval.error


@pytest.mark.parametrize("name", [n for n, k in ACTIONS.items() if k == "network"])
def test_mcp_network_without_secrets_runs_once_allowed(
    dispatcher: Dispatcher, send_id: str, name: str
) -> None:
    dispatcher.allowances.grant("network", "ui")
    assert isinstance(dispatcher.call(name, _args(name, send_id), MCP), Completed)


# Secret host lists, by kind of secret and by actor


@pytest.fixture(scope="module")
def running_provider() -> Iterator[Provider]:
    with oauth_server.running() as provider:
        yield provider


@pytest.fixture
def kinds(
    write: Write,
    engine: ApiEngine,
    secrets: Secrets,
    target: TestServer,
    running_provider: Provider,
    dispatcher: Dispatcher,
) -> dict[str, str]:
    """A request for each kind of secret, every secret allowed only to api.example.com."""
    running_provider.reset()
    write("kinds/collection.yaml", "name: Kinds\n")
    write(
        "kinds/plain.yaml",
        f'url: {target.url}/echo\nauth:\n  type: bearer\n  token: "{{{{secret:db_pass}}}}"\n',
    )
    write(
        "kinds/sigv4.yaml",
        f"""
        url: {target.url}/echo
        auth:
          type: aws_sigv4
          access_key: "{{{{secret:aws_key}}}}"
          secret_key: "{{{{secret:aws_secret}}}}"
          region: eu-west-2
          service: s3
        """,
    )
    write(
        "kinds/oauth.yaml",
        f"""
        url: {running_provider.url}/api/me
        auth:
          type: oauth2
          token_url: {running_provider.url}/token
          client_id: {CLIENT_ID}
          client_secret: "{{{{secret:client}}}}"
        """,
    )
    secrets.store.set("aws_key", "AKIDMATRIX")
    secrets.store.set("aws_secret", "aws-matrix-secret")
    secrets.store.set("client", CLIENT_SECRET)
    allow(engine, "client", "127.0.0.1")
    # The user gets the token once, then narrows where it may go.
    first = dispatcher.call("api_send_saved", {"request": "kinds/oauth", "wait_seconds": 20}, "ui")
    assert isinstance(first, Completed)
    [token] = engine.oauth.statuses()
    for name in ("db_pass", "aws_key", "aws_secret", token.name):
        allow(engine, name, "api.example.com")
    return {"plain": "kinds/plain", "sigv4": "kinds/sigv4", "oauth": "kinds/oauth"}


def _uses(dispatcher: Dispatcher, request: str) -> list[str]:
    read = dispatcher.call("api_read_request", {"request": request}, MCP)
    assert isinstance(read, Completed)
    return ReadRequestOut.model_validate(read.output).uses


@pytest.mark.parametrize("kind", ["plain", "sigv4", "oauth"])
@pytest.mark.parametrize("actor", ["ui", "cli"])
def test_the_user_is_refused_a_host_off_the_list(
    dispatcher: Dispatcher, kinds: dict[str, str], target: TestServer, kind: str, actor: str
) -> None:
    target.clear()
    with pytest.raises(StelleError) as caught:
        dispatcher.call("api_send_saved", {"request": kinds[kind], "wait_seconds": 20}, actor)
    assert caught.value.code == "secret_host_not_allowed"
    assert target.hits == []


@pytest.mark.parametrize("kind", ["plain", "sigv4", "oauth"])
@pytest.mark.parametrize("allowed", [False, True])
def test_mcp_always_asks_and_is_refused_a_host_off_the_list(
    dispatcher: Dispatcher,
    kinds: dict[str, str],
    target: TestServer,
    running_provider: Provider,
    kind: str,
    allowed: bool,
) -> None:
    if allowed:
        dispatcher.allowances.grant("network", "ui")
    target.clear()
    calls = len(running_provider.api_calls)
    uses = _uses(dispatcher, kinds[kind])
    assert uses, "every kind sends a secret"
    pending = dispatcher.call("api_send_saved", {"request": kinds[kind], "uses": uses}, MCP)
    assert isinstance(pending, Pending), "a send with a secret asks even when network is allowed"
    approval = dispatcher.approve(pending.approval_id, "ui")
    assert approval.error is not None and approval.error.code == "secret_host_not_allowed"
    assert target.hits == []
    assert len(running_provider.api_calls) == calls


def test_an_adhoc_mcp_send_naming_a_secret_always_asks(
    dispatcher: Dispatcher, kinds: dict[str, str], target: TestServer
) -> None:
    dispatcher.allowances.grant("network", "ui")
    request = {
        "url": f"{target.url}/echo",
        "auth": {
            "type": "aws_sigv4",
            "access_key": "{{secret:aws_key}}",
            "secret_key": "{{secret:aws_secret}}",
            "region": "eu-west-2",
            "service": "s3",
        },
    }
    pending = dispatcher.call("api_send", {"request": request}, MCP)
    assert isinstance(pending, Pending)
    assert "secret:aws_secret" in pending.summary
