"""`stelle api`: sending a saved request, secret hosts and cookies from the terminal."""

import json
import re
from typing import Any

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from stelle.api.engine import ApiEngine, engine_for
from stelle.api.results import HistoryItem
from stelle.cli import api as api_cli
from stelle.cli import app
from stelle.cli.common import ServerClient
from stelle.core.audit import AuditFilter, AuditLog
from stelle.core.dispatcher import Dispatcher
from stelle.core.workspace import Workspace
from stelle.server.app import create_app
from stelle.server.auth import Credentials
from stelle.server.runtime import CliInfo
from tests.api.conftest import CLI, Write, allow
from tests.api.server import TestServer
from tests.core.helpers import SECRET_NAME, SECRET_VALUE

ANSI = re.compile(r"\x1b\[[0-9;]*m")


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


@pytest.fixture
def local(dispatcher: Dispatcher, monkeypatch: pytest.MonkeyPatch) -> Dispatcher:
    """No server is running, and the CLI's own dispatcher is the test one."""

    def make(ws: Workspace, passphrase: str | None) -> Dispatcher:
        return dispatcher

    monkeypatch.setattr(api_cli, "make_dispatcher", make)
    return dispatcher


def _run(runner: CliRunner, ws: Workspace, *args: str) -> Any:
    return runner.invoke(app, [*args, "--workspace", str(ws.root)])


def _text(result: Any) -> str:
    return ANSI.sub("", result.output)


def test_send_prints_the_response(
    runner: CliRunner, workspace: Workspace, local: Dispatcher, collection: str, target: TestServer
) -> None:
    result = _run(runner, workspace, "api", "send", "demo/echo", "--env", "local")
    assert result.exit_code == 0, result.output
    lines = result.stdout.splitlines()
    assert lines[0] == f"POST {target.url}/echo"
    assert re.fullmatch(r"200 OK  HTTP/1\.1  \d+ bytes  \d+ ms", lines[1])
    assert "content-type: application/json" in lines
    body = json.loads(lines[-1])
    assert body["json"] == {"hello": "world"}
    assert dict(body["headers"])["x-greeting"] == "hi"
    assert re.search(r"Saved in the history as send_[0-9a-f]{12}\.", result.stderr)
    # It went through the dispatcher as the CLI.
    assert [item.actor for item in _history(local)] == ["cli"]


def _history(dispatcher: Dispatcher) -> list[HistoryItem]:
    engine = engine_for(dispatcher._context(CLI))  # pyright: ignore[reportPrivateUsage]
    return engine.history.search()[1]


def test_send_as_json_and_by_id(
    runner: CliRunner, workspace: Workspace, local: Dispatcher, collection: str, target: TestServer
) -> None:
    result = _run(runner, workspace, "api", "send", "req_0123456789ab", "-e", "local", "--json")
    assert result.exit_code == 0, result.output
    out = json.loads(result.stdout)
    assert out["status"] == "done"
    assert out["response"]["status"] == 200
    assert out["request"]["url"] == f"{target.url}/echo"
    assert out["timing"]["total_ms"] > 0
    assert json.loads(out["response"]["body_text"])["method"] == "POST"


def test_send_follows_redirects_and_shows_other_statuses(
    runner: CliRunner, workspace: Workspace, local: Dispatcher, collection: str, write: Write
) -> None:
    write("demo/moved.yaml", "url: /redirect/2\n")
    write("demo/gone.yaml", "url: /status/404\n")
    write("demo/picture.yaml", "url: /image.png\n")
    moved = _run(runner, workspace, "api", "send", "demo/moved")
    assert moved.exit_code == 0
    assert moved.stdout.count("  after 302 from ") == 2
    gone = _run(runner, workspace, "api", "send", "demo/gone")
    assert gone.exit_code == 0
    assert "404 Not Found" in gone.stdout
    assert gone.stdout.rstrip().endswith("status 404")
    picture = _run(runner, workspace, "api", "send", "demo/picture")
    assert "bytes of image/png, not shown. Use --json to get it.]" in picture.stdout


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["demo/nope"], "There's no request at demo/nope"),
        (["nope/x"], "There's no collection called 'nope'"),
        (["demo/echo", "--env", "nope"], "has no environment called 'nope'"),
        (["demo/echo"], "The variable {{who}} in the body isn't defined"),
        (["demo"], "isn't a request"),
    ],
)
def test_send_errors_are_one_line_and_exit_1(
    runner: CliRunner,
    workspace: Workspace,
    local: Dispatcher,
    collection: str,
    target: TestServer,
    args: list[str],
    message: str,
) -> None:
    result = _run(runner, workspace, "api", "send", *args)
    assert result.exit_code == 1
    assert message in _text(result)
    assert "Traceback" not in result.output
    assert target.hits == []


def test_send_with_a_secret_goes_only_to_its_hosts(
    runner: CliRunner,
    workspace: Workspace,
    local: Dispatcher,
    engine: ApiEngine,
    collection: str,
    target: TestServer,
) -> None:
    refused = _run(runner, workspace, "api", "send", "demo/secure/whoami")
    assert refused.exit_code == 1
    assert f"secret:{SECRET_NAME} may not be sent to 127.0.0.1" in _text(refused)
    assert target.hits == []

    allow(engine, SECRET_NAME, "127.0.0.1")
    for flags in ([], ["--json"]):
        sent = _run(runner, workspace, "api", "send", "demo/secure/whoami", *flags)
        assert sent.exit_code == 0, sent.output
        assert SECRET_VALUE not in sent.output
        assert f"Bearer secret:{SECRET_NAME}" in sent.output
    assert dict(target.hits[0]["headers"])["authorization"] == f"Bearer {SECRET_VALUE}"


def test_send_goes_through_the_running_server(
    runner: CliRunner,
    workspace: Workspace,
    dispatcher: Dispatcher,
    collection: str,
    target: TestServer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    credentials = Credentials()
    server_app = create_app(
        workspace, dispatcher.settings, dispatcher, credentials=credentials, port=7240
    )
    info = CliInfo(port=7240, pid=1, cli_token=credentials.cli_token)

    def client(given: CliInfo) -> ServerClient:
        assert given is info
        made = ServerClient(given)
        made._http = TestClient(  # pyright: ignore[reportAttributeAccessIssue, reportPrivateUsage]
            server_app,
            base_url="http://127.0.0.1:7240",
            headers={"Authorization": f"Bearer {credentials.cli_token}"},
        )
        return made

    def no_local_dispatcher(ws: Workspace, passphrase: str | None) -> Dispatcher:
        raise AssertionError("the running server should have been used")

    def running(ws: Workspace) -> CliInfo:
        return info

    monkeypatch.setattr(api_cli, "running_cli", running)
    monkeypatch.setattr(api_cli, "ServerClient", client)
    monkeypatch.setattr(api_cli, "make_dispatcher", no_local_dispatcher)

    result = _run(runner, workspace, "api", "send", "demo/echo", "--env", "local")
    assert result.exit_code == 0, result.output
    assert f"POST {target.url}/echo" in result.stdout
    assert [item.actor for item in _history(dispatcher)] == ["cli"]

    failed = _run(runner, workspace, "api", "send", "demo/nope")
    assert failed.exit_code == 1
    assert "There's no request at demo/nope" in _text(failed)


def test_hosts_set_and_list(runner: CliRunner, workspace: Workspace, engine: ApiEngine) -> None:
    empty = _run(runner, workspace, "api", "hosts", "list")
    assert empty.exit_code == 0
    assert "No secret may be sent anywhere yet." in empty.stdout

    saved = _run(
        runner, workspace, "api", "hosts", "set", "api_key", "API.example.com", "*.example.org"
    )
    assert saved.exit_code == 0, saved.output
    assert saved.stdout.strip() == (
        "secret:api_key may now be sent to *.example.org, api.example.com and nowhere else."
    )
    assert engine.hosts.get("api_key") == ["*.example.org", "api.example.com"]

    listed = _run(runner, workspace, "api", "hosts", "list")
    assert listed.stdout.strip() == "api_key: *.example.org, api.example.com"
    as_json = json.loads(_run(runner, workspace, "api", "hosts", "list", "--json").stdout)
    assert as_json == {"hosts": {"api_key": ["*.example.org", "api.example.com"]}}

    bad = _run(runner, workspace, "api", "hosts", "set", "api_key", "https://api.example.com/")
    assert bad.exit_code == 1
    assert "isn't a host" in _text(bad)
    assert engine.hosts.get("api_key") == ["*.example.org", "api.example.com"]

    cleared = _run(runner, workspace, "api", "hosts", "set", "api_key")
    assert cleared.stdout.strip() == "secret:api_key may not be sent anywhere now."
    assert engine.hosts.all() == {}


def test_setting_hosts_is_audited_when_cli_changes_are(
    runner: CliRunner, workspace: Workspace
) -> None:
    settings = workspace.load_settings()
    settings.audit.log_ui_and_cli = True
    settings.save(workspace.settings_file)
    _run(runner, workspace, "api", "hosts", "set", "api_key", "api.example.com")
    _run(runner, workspace, "api", "hosts", "set", "api_key", "not a host")
    entries = AuditLog(workspace).read(AuditFilter(tool="api_set_secret_hosts"))
    assert [(e.actor, e.result["status"]) for e in entries] == [("cli", "ok"), ("cli", "error")]
    assert entries[0].args == {"name": "api_key", "hosts": ["api.example.com"]}
    assert entries[0].result["hosts"] == 1


def test_cookies_clear(
    runner: CliRunner,
    workspace: Workspace,
    local: Dispatcher,
    collection: str,
    write: Write,
    engine: ApiEngine,
) -> None:
    write("demo/login.yaml", "url: /cookies/set?session=abc\n")
    assert _run(runner, workspace, "api", "send", "demo/login", "--env", "local").exit_code == 0
    assert len(engine.cookies.stored("demo", "local")) == 1

    other = _run(runner, workspace, "api", "cookies", "clear", "demo")
    assert other.stdout.strip() == "Deleted 0 cookies."
    cleared = _run(runner, workspace, "api", "cookies", "clear", "demo", "--env", "local")
    assert cleared.exit_code == 0
    assert cleared.stdout.strip() == "Deleted 1 cookie."
    assert engine.cookies.stored("demo", "local") == []

    for args in (["nope"], ["demo", "--env", "nope"]):
        missing = _run(runner, workspace, "api", "cookies", "clear", *args)
        assert missing.exit_code == 1


def test_help_lists_the_commands(runner: CliRunner) -> None:
    result = runner.invoke(app, ["api", "--help"])
    assert result.exit_code == 0
    for word in ("send", "hosts", "cookies"):
        assert word in result.output


# Import and export


def test_import_prints_what_came_in_and_what_didnt(
    runner: CliRunner, workspace: Workspace, local: Dispatcher, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.api.importing import FIXTURES

    monkeypatch.chdir(FIXTURES)  # a relative path is relative to where you are
    result = _run(
        runner,
        workspace,
        "api",
        "import",
        "postman.json",
        "--env-file",
        "postman.environment.json",
    )
    assert result.exit_code == 0, result.output
    text = _text(result)
    assert "Imported 9 requests into a new collection bookshop-api." in text
    assert "  bookshop-api/books/list-books" in text
    assert "Environments: staging" in text
    assert "  Books/Create book: the test script. Stelle doesn't run Postman's JavaScript." in text
    assert "  secret:bookshop_api_token (sent to shop.example.test, staging.shop.example.test)" in (
        text
    )
    assert "pm-collection-token-91XkQ" not in text


def test_import_a_curl_command_into_a_collection(
    runner: CliRunner, workspace: Workspace, local: Dispatcher, collection: str
) -> None:
    result = _run(
        runner,
        workspace,
        "api",
        "import",
        "--curl",
        "curl -X PUT https://x.test/a -d b=1",
        "--into",
        collection,
        "--json",
    )
    assert result.exit_code == 0, result.output
    report = json.loads(result.stdout)
    assert report["requests"] == ["demo/put-a"]
    assert report["new_collection"] is False


def test_import_needs_a_file_or_a_command(
    runner: CliRunner, workspace: Workspace, local: Dispatcher
) -> None:
    result = _run(runner, workspace, "api", "import")
    assert result.exit_code == 1
    assert "Give a file to import, or a curl command with --curl." in _text(result)


def test_import_failure_names_the_file(
    runner: CliRunner, workspace: Workspace, local: Dispatcher
) -> None:
    from tests.api.importing import fixture

    result = _run(runner, workspace, "api", "import", fixture("openapi-ref-loop.yaml"))
    assert result.exit_code == 1
    assert "openapi-ref-loop.yaml can't be imported" in _text(result)


def test_export_prints_the_code_and_notes(
    runner: CliRunner, workspace: Workspace, local: Dispatcher, collection: str
) -> None:
    result = _run(
        runner,
        workspace,
        "api",
        "export",
        f"{collection}/secure/whoami",
        "--as",
        "requests",
        "--env",
        "local",
    )
    assert result.exit_code == 0, result.output
    assert result.stdout.startswith("import os\n")
    assert 'SECRET_DB_PASS = os.environ["STELLE_SECRET_DB_PASS"]' in result.stdout
    assert "Set each secret's STELLE_SECRET_ variable before running it." in result.stderr
    assert SECRET_VALUE not in result.output


def test_export_as_json(
    runner: CliRunner, workspace: Workspace, local: Dispatcher, collection: str
) -> None:
    result = _run(
        runner, workspace, "api", "export", f"{collection}/echo", "--env", "local", "--json"
    )
    assert result.exit_code == 0, result.output
    out = json.loads(result.stdout)
    assert out["format"] == "curl"
    assert out["code"].startswith("curl ")
