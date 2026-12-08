"""The API actions over HTTP, and the guard against sending to Stelle's own server."""

import json
import os
from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from stelle.api.engine import ApiEngine
from stelle.api.models import RequestDef
from stelle.core.dispatcher import Dispatcher
from stelle.core.errors import StelleError
from stelle.core.workspace import Workspace
from stelle.server.app import create_app
from stelle.server.auth import Credentials
from stelle.server.runtime import CliInfo, ServerInfo
from tests.api.conftest import run
from tests.api.server import TestServer

PORT = 7240
BASE = f"http://127.0.0.1:{PORT}"


@pytest.fixture
def credentials() -> Credentials:
    return Credentials()


@pytest.fixture
def mcp(
    workspace: Workspace, dispatcher: Dispatcher, credentials: Credentials
) -> Iterator[TestClient]:
    app = create_app(workspace, dispatcher.settings, dispatcher, credentials=credentials, port=PORT)
    headers = {"Authorization": f"Bearer {credentials.mcp_token}", "X-Stelle-Client": "test"}
    with TestClient(app, base_url=BASE, headers=headers) as client:
        yield client


def test_the_api_actions_are_tools(mcp: TestClient) -> None:
    tools = {t["name"]: t for t in mcp.get("/api/tools").json()}
    assert tools["api_read_request"]["needs_approval"] == "never"
    assert tools["api_cancel_send"]["needs_approval"] == "never"
    assert tools["api_send"]["needs_approval"] == "unless_allowed"
    assert tools["api_send_saved"]["needs_approval"] == "unless_allowed"
    assert tools["api_save_request"]["needs_approval"] == "unless_allowed"
    assert "uses" in json.dumps(tools["api_send_saved"])
    assert not any("host" in name for name in tools)


def test_an_mcp_send_over_http_waits_for_approval(
    mcp: TestClient, collection: str, target: TestServer, dispatcher: Dispatcher
) -> None:
    read = mcp.post("/api/actions/api_read_request", json={"request": "demo/echo"})
    assert read.status_code == 200, read.text
    assert read.json()["output"]["path"] == "demo/echo"

    response = mcp.post(
        "/api/actions/api_send_saved", json={"request": "demo/echo", "environment": "local"}
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "pending"
    assert target.hits == []
    dispatcher.approve(body["approval_id"], "ui")
    assert len(target.hits) == 1


def test_errors_keep_their_codes_over_http(mcp: TestClient, collection: str) -> None:
    response = mcp.post("/api/actions/api_read_request", json={"request": "demo/nope"})
    assert response.status_code == 404
    assert response.json()["code"] == "request_not_found"
    bad = mcp.post("/api/actions/api_read_request", json={"request": "demo/../x"})
    assert bad.status_code == 400
    assert bad.json()["code"] == "invalid_request_path"


@pytest.fixture
def user(
    workspace: Workspace, dispatcher: Dispatcher, credentials: Credentials
) -> Iterator[TestClient]:
    app = create_app(workspace, dispatcher.settings, dispatcher, credentials=credentials, port=PORT)
    headers = {"Authorization": f"Bearer {credentials.ui_token}"}
    with TestClient(app, base_url=BASE, headers=headers) as client:
        yield client


def test_host_lists_are_set_from_the_ui_and_not_from_mcp(
    user: TestClient, mcp: TestClient, engine: ApiEngine
) -> None:
    response = user.put("/api/secret-hosts/stripe_key", json={"hosts": ["api.stripe.com"]})
    assert response.status_code == 200, response.text
    assert response.json() == {"hosts": {"stripe_key": ["api.stripe.com"]}}
    assert engine.hosts.get("stripe_key") == ["api.stripe.com"]
    assert user.get("/api/secret-hosts").json()["hosts"]["stripe_key"] == ["api.stripe.com"]

    refused = mcp.put("/api/secret-hosts/stripe_key", json={"hosts": ["evil.example"]})
    assert refused.status_code == 403
    assert mcp.get("/api/secret-hosts").status_code == 403
    assert engine.hosts.get("stripe_key") == ["api.stripe.com"]

    bad = user.put("/api/secret-hosts/stripe_key", json={"hosts": ["*.com"]})
    assert bad.status_code == 400
    assert bad.json()["code"] == "invalid_host_pattern"


def test_the_engine_reads_stelles_ports_from_the_running_server(
    engine: ApiEngine, workspace: Workspace, target: TestServer
) -> None:
    assert engine.own_ports() == set()
    server = ServerInfo(
        port=target.port, pid=os.getpid(), mcp_token="t", started_at=datetime.now(UTC)
    )
    workspace.server_file.write_text(server.model_dump_json())
    assert engine.own_ports() == {target.port}
    with pytest.raises(StelleError) as caught:
        run(engine, RequestDef(url=f"{target.url}/echo"))
    assert caught.value.code == "own_server_refused"
    assert target.hits == []

    workspace.server_file.unlink()
    cli = CliInfo(port=target.port, pid=os.getpid(), cli_token="t")
    workspace.cli_file.write_text(cli.model_dump_json())
    assert engine.own_ports() == {target.port}

    # A file left by a server that has stopped doesn't count.
    stale = CliInfo(port=target.port, pid=2**22 + 12345, cli_token="t")
    workspace.cli_file.write_text(stale.model_dump_json())
    assert engine.own_ports() == set()
    assert run(engine, RequestDef(url=f"{target.url}/echo")).outcome == "done"


def test_upload_a_file_to_import(
    user: TestClient, mcp: TestClient, workspace: Workspace, collection: str
) -> None:
    command = b"curl https://api.example.com/items -H 'Accept: application/json'\n"
    first = user.put("/api/imports/My curl command.txt", content=command)
    assert first.status_code == 200, first.text
    assert first.json() == {"path": "imports/My-curl-command.txt"}
    assert (workspace.root / "imports/My-curl-command.txt").read_bytes() == command
    second = user.put("/api/imports/My curl command.txt", content=command)
    assert second.json() == {"path": "imports/My-curl-command-2.txt"}

    preview = user.post(
        "/api/actions/api_import_preview", json={"path": first.json()["path"], "into": "demo"}
    )
    assert preview.status_code == 200, preview.text
    assert preview.json()["output"]["requests"]

    escape = user.put("/api/imports/..%2F..%2Fevil.txt", content=command)
    assert escape.status_code != 200 or escape.json()["path"] == "imports/evil.txt"
    assert not (workspace.root.parent / "evil.txt").exists()
    assert not (workspace.root / "evil.txt").exists()
    bad = user.put("/api/imports/tool.exe", content=b"MZ")
    assert bad.status_code == 400 and bad.json()["code"] == "invalid_name"
    assert user.put("/api/imports/empty.json", content=b"").json()["code"] == "invalid_arguments"
    assert mcp.put("/api/imports/x.json", content=b"{}").status_code == 403


def test_whole_body_downloads_and_is_never_a_page(
    user: TestClient, mcp: TestClient, engine: ApiEngine, target: TestServer
) -> None:
    engine.settings.api.max_body_mb = 1
    big = run(engine, RequestDef(url=f"{target.url}/large?kb=1500&content_type=text/html"))
    response = user.get(f"/api/sends/{big.id}/body")
    assert response.status_code == 200
    assert len(response.content) == 1500 * 1024
    assert response.headers["content-type"] == "application/octet-stream"
    assert response.headers["content-disposition"].startswith("attachment;")
    assert response.headers["x-content-type-options"] == "nosniff"
    assert f"{big.id}.html" in response.headers["content-disposition"]

    small = run(engine, RequestDef(url=f"{target.url}/json-array"))
    assert user.get(f"/api/sends/{small.id}/body").status_code == 200
    assert user.get("/api/sends/nope/body").status_code == 404
    assert mcp.get(f"/api/sends/{small.id}/body").status_code == 403
