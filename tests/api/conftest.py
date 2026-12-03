import json
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from textwrap import dedent
from typing import Any

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

import stelle.api  # registers the API actions
from stelle.api import engine as engine_module
from stelle.api.engine import ApiEngine, close_all, engine_for
from stelle.api.models import RequestDef
from stelle.api.results import HistoryEntry
from stelle.core.actions import Actor
from stelle.core.actions import registry as default_registry
from stelle.core.dispatcher import Dispatcher
from stelle.core.secrets import KeyringStore, Secrets
from stelle.core.workspace import Workspace
from tests.api import server
from tests.core.helpers import SECRET_NAME, SECRET_VALUE, InMemoryKeyring

assert stelle.api.actions

UI = Actor.parse("ui")
CLI = Actor.parse("cli")
MCP = Actor.parse("mcp:test")

API_KEY_NAME = "api_key"
API_KEY_VALUE = "sk-live-7Hq2mVx9Lp4Kd8Rt"


@pytest.fixture(autouse=True)
def _engines(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    # The machine's proxy settings mustn't decide where test requests go.
    monkeypatch.setattr(engine_module, "TRUST_ENV", False)
    yield
    close_all()


@pytest.fixture(scope="session")
def http() -> Iterator[server.TestServer]:
    """The test server, started once for the whole run."""
    with server.running() as running:
        yield running


@pytest.fixture
def target(http: server.TestServer) -> server.TestServer:
    """The test server with nothing recorded yet."""
    http.clear()
    return http


@pytest.fixture(scope="session")
def https(tmp_path_factory: pytest.TempPathFactory) -> Iterator[server.TestServer]:
    """The test server over TLS, with a certificate nothing trusts."""
    folder = tmp_path_factory.mktemp("tls")
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    now = datetime.now(UTC)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost")]), critical=False)
        .sign(key, hashes.SHA256())
    )
    certfile = folder / "cert.pem"
    keyfile = folder / "key.pem"
    certfile.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    keyfile.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    with server.running(certfile, keyfile) as running:
        yield running


@pytest.fixture
def workspace(tmp_path: Path) -> Workspace:
    return Workspace.init(tmp_path / "ws")


@pytest.fixture
def secrets() -> Secrets:
    store = KeyringStore(InMemoryKeyring())
    store.set(SECRET_NAME, SECRET_VALUE)
    store.set(API_KEY_NAME, API_KEY_VALUE)
    return Secrets(store)


@pytest.fixture
def dispatcher(workspace: Workspace, secrets: Secrets) -> Dispatcher:
    return Dispatcher(workspace, secrets=secrets, registry=default_registry)


@pytest.fixture
def engine(dispatcher: Dispatcher) -> ApiEngine:
    """The engine the dispatcher's actions use, so tests can reach inside."""
    return engine_for(dispatcher._context(UI))  # pyright: ignore[reportPrivateUsage]


Write = Callable[[str, str], Path]


@pytest.fixture
def write(workspace: Workspace) -> Write:
    """Write a file under collections/, dedented."""

    def _write(path: str, text: str) -> Path:
        file = workspace.collections / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(dedent(text).lstrip("\n").encode("utf-8"))
        return file

    return _write


@pytest.fixture
def collection(write: Write, target: server.TestServer) -> str:
    """A small collection that points at the test server. Returns its name."""
    write(
        "demo/collection.yaml",
        f"""
        name: Demo
        base_url: {target.url}
        variables:
          greeting: hello
        """,
    )
    write(
        "demo/environments/local.yaml",
        """
        name: Local
        variables:
          greeting: hi
          who: world
        """,
    )
    write(
        "demo/echo.yaml",
        """
        id: req_0123456789ab
        name: Echo
        method: POST
        url: /echo
        headers:
          - name: X-Greeting
            value: "{{greeting}}"
        body:
          type: json
          content: |
            {"hello": "{{who}}"}
        """,
    )
    write(
        "demo/secure/folder.yaml",
        """
        name: Secure
        auth:
          type: bearer
          token: "{{secret:db_pass}}"
        """,
    )
    write(
        "demo/secure/whoami.yaml",
        """
        id: req_aaaaaaaaaaaa
        name: Who am I
        url: /echo
        """,
    )
    return "demo"


def run(
    engine: ApiEngine,
    request: RequestDef,
    *,
    collection: str | None = None,
    environment: str | None = None,
    actor: Actor = UI,
    timeout: float = 20.0,
) -> HistoryEntry:
    """Send a request that isn't saved and wait for it. Failed sends come back too."""
    send_id = engine.start_adhoc(request, collection, environment, actor)
    state = engine.wait(send_id, timeout)
    assert state.status != "running", "the send didn't finish in time"
    assert state.entry is not None
    return state.entry


def body_json(engine: ApiEngine, entry: HistoryEntry) -> Any:
    """The stored response body, parsed."""
    return json.loads(engine.history.read_body(entry.id))


def allow(engine: ApiEngine, name: str, *hosts: str) -> None:
    engine.hosts.set(name, list(hosts), "ui")
