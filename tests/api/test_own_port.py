"""MCP clients can't reach Stelle's own server through the API client, whichever way
the address is written: directly, through a redirect, by a name that resolves to this
machine, as IPv6 loopback, or as a number. The OAuth token URL is checked the same way."""

import socket
from typing import Any

import pytest

from stelle.api.engine import ApiEngine
from stelle.api.schema import SendOut
from stelle.core.dispatcher import Completed, Dispatcher
from stelle.core.errors import StelleError
from tests.api.conftest import Write
from tests.api.server import TestServer

MCP = "mcp:test"
SNEAKY = "stelle-tests.example"
"""A name the tests make resolve to 127.0.0.1."""


@pytest.fixture
def own(engine: ApiEngine, target: TestServer, dispatcher: Dispatcher) -> TestServer:
    """The test server stands in for Stelle's own; MCP may make network calls."""
    engine.own_ports = lambda: {target.port}
    dispatcher.allowances.grant("network", "ui")
    return target


@pytest.fixture
def sneaky_name(monkeypatch: pytest.MonkeyPatch) -> None:
    real = socket.getaddrinfo

    def lookup(host: Any, *args: Any, **kwargs: Any) -> Any:
        if host == SNEAKY:
            return real("127.0.0.1", *args, **kwargs)
        return real(host, *args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", lookup)


def _send(dispatcher: Dispatcher, url: str) -> SendOut | StelleError:
    args = {"request": {"url": url}, "wait_seconds": 20}
    try:
        result = dispatcher.call("api_send", args, MCP)
    except StelleError as exc:
        return exc
    assert isinstance(result, Completed), result
    return SendOut.model_validate(result.output)


def _code(outcome: SendOut | StelleError) -> str | None:
    if isinstance(outcome, StelleError):
        return outcome.code
    return outcome.error.code if outcome.error else None


@pytest.mark.parametrize(
    "host",
    [
        "127.0.0.1",
        "localhost",
        "[::1]",
        "[0:0:0:0:0:0:0:1]",
        "[::ffff:127.0.0.1]",
        "2130706433",  # 127.0.0.1 as one decimal number
        "0x7f000001",  # and in hex
        "127.1",
        SNEAKY,
    ],
)
def test_mcp_cant_reach_stelles_port(
    dispatcher: Dispatcher, own: TestServer, sneaky_name: None, host: str
) -> None:
    outcome = _send(dispatcher, f"http://{host}:{own.port}/echo")
    assert _code(outcome) == "own_server_refused", outcome
    assert own.hits == []


def test_mcp_cant_reach_it_through_a_redirect(
    dispatcher: Dispatcher,
    engine: ApiEngine,
    target: TestServer,
    https: TestServer,
    sneaky_name: None,
) -> None:
    https.clear()
    engine.own_ports = lambda: {https.port}
    dispatcher.allowances.grant("network", "ui")
    for host in ("localhost", "[::1]", "2130706433", SNEAKY):
        args = {
            "request": {
                "url": f"{target.url}/redirect-to?url=https://{host}:{https.port}/echo",
                "settings": {"verify_tls": False},
            },
            "wait_seconds": 20,
        }
        with pytest.raises(StelleError) as caught:
            dispatcher.call("api_send", args, MCP)
        assert caught.value.code == "own_server_refused"
        assert "in the history as" in caught.value.message
    assert https.hits == []
    assert len(target.hits) == 4


def test_an_oauth_token_url_on_stelles_port_is_refused(
    dispatcher: Dispatcher, own: TestServer, write: Write, sneaky_name: None
) -> None:
    for host in ("localhost", "2130706433", SNEAKY):
        write(
            "own/collection.yaml",
            f"""
            auth:
              type: oauth2
              token_url: http://{host}:{own.port}/token
              client_id: someone
            """,
        )
        write("own/me.yaml", "url: https://api.example.com/me\n")
        with pytest.raises(StelleError) as caught:
            dispatcher.call("api_send_saved", {"request": "own/me", "wait_seconds": 20}, "ui")
        assert caught.value.code == "own_server_refused"
    assert own.hits == []


def test_another_port_on_this_machine_is_fine(
    dispatcher: Dispatcher, engine: ApiEngine, target: TestServer
) -> None:
    engine.own_ports = lambda: {target.port + 1}
    dispatcher.allowances.grant("network", "ui")
    outcome = _send(dispatcher, f"{target.url}/echo")
    assert isinstance(outcome, SendOut) and outcome.response is not None
    assert outcome.response.status == 200
