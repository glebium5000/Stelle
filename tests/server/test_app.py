import logging
from pathlib import Path
from typing import Any

import pytest

from stelle.core.dispatcher import Dispatcher
from stelle.core.workspace import Workspace
from stelle.server.auth import Credentials, cookie_name
from tests.server.conftest import PORT, Clients

# (method, path, body) for every endpoint. `{id}` is a pending approval.
Endpoint = tuple[str, str, dict[str, Any] | None]
ANY_TOKEN: list[Endpoint] = [
    ("GET", "/api/health", None),
    ("GET", "/api/tools", None),
    ("POST", "/api/actions/stelle_ping", {}),
    ("GET", "/api/approvals/{id}", None),
]
USER_ONLY: list[Endpoint] = [
    ("GET", "/api/approvals", None),
    ("POST", "/api/approvals/{id}/approve", None),
    ("POST", "/api/approvals/{id}/reject", None),
    ("GET", "/api/allowances", None),
    ("POST", "/api/allowances", {"action_class": "write"}),
    ("DELETE", "/api/allowances?action_class=write", None),
    ("GET", "/api/audit", None),
    ("GET", "/api/audit/entries", None),
    ("GET", "/api/audit/verify", None),
]


def _pending(clients: Clients) -> str:
    response = clients.mcp.post("/api/actions/stelle_note", json={"text": "hello"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "pending"
    return body["approval_id"]


def _request(clients: Clients, who: str, method: str, path: str, body: Any) -> Any:
    return clients.by_name(who).request(method, path, json=body)


@pytest.mark.parametrize(("method", "path", "body"), ANY_TOKEN + USER_ONLY)
@pytest.mark.parametrize("who", ["ui", "cli"])
def test_user_tokens_reach_every_endpoint(
    clients: Clients, who: str, method: str, path: str, body: Any
) -> None:
    path = path.replace("{id}", _pending(clients))
    response = _request(clients, who, method, path, body)
    assert response.status_code == 200, response.text


@pytest.mark.parametrize(("method", "path", "body"), ANY_TOKEN)
def test_mcp_token_calls_actions_and_reads_status(
    clients: Clients, method: str, path: str, body: Any
) -> None:
    path = path.replace("{id}", _pending(clients))
    response = _request(clients, "mcp", method, path, body)
    assert response.status_code == 200, response.text


@pytest.mark.parametrize(("method", "path", "body"), USER_ONLY)
def test_mcp_token_cant_decide_allow_or_read_audit(
    clients: Clients, workspace: Workspace, method: str, path: str, body: Any
) -> None:
    approval_id = _pending(clients)
    response = _request(clients, "mcp", method, path.replace("{id}", approval_id), body)
    assert response.status_code == 403
    assert response.json()["code"] == "not_permitted"
    status = clients.ui.get(f"/api/approvals/{approval_id}").json()["status"]
    assert status == "pending"
    assert clients.ui.get("/api/allowances").json() == {"allowed": []}
    assert not workspace.notes_file.exists()


@pytest.mark.parametrize(("method", "path", "body"), ANY_TOKEN + USER_ONLY)
def test_no_token_gets_401(clients: Clients, method: str, path: str, body: Any) -> None:
    response = _request(clients, "anon", method, path.replace("{id}", "ap_000000000000"), body)
    assert response.status_code == 401
    assert response.json()["code"] == "not_authenticated"


def test_401_says_how_to_sign_in(clients: Clients) -> None:
    # A server that `stelle mcp` started never printed a link, so point at `stelle open`.
    response = clients.anon.get("/api/health")
    assert "stelle open" in response.json()["message"]


def test_placeholder_says_to_install_before_building(clients: Clients) -> None:
    page = clients.ui.get("/").text
    assert page.index("pnpm -C ui install") < page.index("pnpm -C ui build")


def test_wrong_token_gets_401(clients: Clients) -> None:
    response = clients.anon.get("/api/health", headers={"Authorization": "Bearer nope"})
    assert response.status_code == 401
    # The cookie only carries the UI token.
    clients.anon.cookies.set(cookie_name(PORT), "nope")
    assert clients.anon.get("/api/health").status_code == 401


def test_mcp_token_in_cookie_is_not_the_ui(clients: Clients, credentials: Credentials) -> None:
    clients.anon.cookies.set(cookie_name(PORT), credentials.mcp_token)
    assert clients.anon.get("/api/audit").status_code == 401


@pytest.mark.parametrize(
    "host",
    ["evil.example:7240", "attacker.test", "127.0.0.1:7241", "localhost", "0.0.0.0:7240", ""],
)
def test_foreign_host_gets_403(clients: Clients, host: str) -> None:
    # DNS rebinding: the attacker's name resolves to 127.0.0.1, but Host still says it.
    response = clients.ui.get("/api/health", headers={"Host": host})
    assert response.status_code == 403
    assert response.json()["code"] == "forbidden_host"


@pytest.mark.parametrize("host", ["127.0.0.1:7240", "localhost:7240", "LOCALHOST:7240"])
def test_own_host_is_accepted(clients: Clients, host: str) -> None:
    assert clients.ui.get("/api/health", headers={"Host": host}).status_code == 200


@pytest.mark.parametrize(
    "origin",
    ["https://evil.example", "http://127.0.0.1:7241", "http://localhost", "null", "file://"],
)
def test_foreign_origin_gets_403(clients: Clients, origin: str) -> None:
    for who in ("ui", "mcp"):
        response = clients.by_name(who).post(
            "/api/actions/stelle_ping", json={}, headers={"Origin": origin}
        )
        assert response.status_code == 403
        assert response.json()["code"] == "forbidden_origin"


@pytest.mark.parametrize("origin", ["http://127.0.0.1:7240", "http://localhost:7240"])
def test_own_origin_is_accepted(clients: Clients, origin: str) -> None:
    response = clients.ui.post("/api/actions/stelle_ping", json={}, headers={"Origin": origin})
    assert response.status_code == 200


def test_ui_token_in_url_becomes_cookie(clients: Clients, credentials: Credentials) -> None:
    response = clients.anon.get(f"/?token={credentials.ui_token}")
    assert response.status_code == 303
    assert response.headers["location"] == "/"
    cookie = response.headers["set-cookie"]
    assert cookie.startswith(f"{cookie_name(PORT)}={credentials.ui_token};")
    assert "HttpOnly" in cookie
    assert "SameSite=strict" in cookie or "SameSite=Strict" in cookie
    assert "Path=/" in cookie

    page = clients.anon.get("/")
    assert page.status_code == 200
    assert "Stelle is running" in page.text
    assert clients.anon.get("/api/health").status_code == 200


def test_token_exchange_keeps_other_parameters(clients: Clients, credentials: Credentials) -> None:
    response = clients.anon.get(f"/data?tab=2&token={credentials.ui_token}&x=a+b")
    assert response.status_code == 303
    assert response.headers["location"] == "/data?tab=2&x=a+b"


@pytest.mark.parametrize("which", ["mcp_token", "cli_token", "bogus"])
def test_only_the_ui_token_works_in_the_url(
    clients: Clients, credentials: Credentials, which: str
) -> None:
    token = getattr(credentials, which, "bogus")
    response = clients.anon.get(f"/?token={token}")
    assert response.status_code == 401
    assert "set-cookie" not in response.headers


def test_page_without_token_is_401(clients: Clients) -> None:
    response = clients.anon.get("/")
    assert response.status_code == 401
    assert "stelle open" in response.text


def test_approval_flow(clients: Clients, workspace: Workspace) -> None:
    approval_id = _pending(clients)
    assert not workspace.notes_file.exists()
    status = clients.mcp.post("/api/actions/approval_status", json={"approval_id": approval_id})
    assert status.json()["output"]["status"] == "pending"

    approved = clients.cli.post(f"/api/approvals/{approval_id}/approve")
    assert approved.status_code == 200
    assert approved.json()["status"] == "approved"
    assert approved.json()["decided_by"] == "cli"
    assert workspace.notes_file.read_text(encoding="utf-8") == "hello\n"

    status = clients.mcp.post("/api/actions/approval_status", json={"approval_id": approval_id})
    output = status.json()["output"]
    assert output["status"] == "approved"
    assert output["result"] == {"file": ".stelle/notes.txt", "lines": 1}

    again = clients.ui.post(f"/api/approvals/{approval_id}/approve")
    assert again.status_code == 409
    assert again.json()["code"] == "approval_already_decided"


def test_mcp_client_name_is_the_actor(clients: Clients) -> None:
    clients.mcp.post("/api/actions/stelle_ping", json={})
    entries = clients.ui.get("/api/audit", params={"actor": "mcp"}).json()
    assert [e["actor"] for e in entries] == ["mcp:claude-code"]
    bad = clients.mcp.post(
        "/api/actions/stelle_ping", json={}, headers={"X-Stelle-Client": "not a name!"}
    )
    assert bad.status_code == 400
    assert bad.json()["code"] == "invalid_actor"


def test_session_allowances(clients: Clients, workspace: Workspace) -> None:
    assert clients.ui.post("/api/allowances", json={"action_class": "write"}).json() == {
        "allowed": ["write"]
    }
    ran = clients.mcp.post("/api/actions/stelle_note", json={"text": "straight in"})
    assert ran.json()["status"] == "ok"
    assert workspace.notes_file.read_text(encoding="utf-8") == "straight in\n"

    refused = clients.ui.post("/api/allowances", json={"action_class": "destructive"})
    assert refused.status_code == 400
    assert refused.json()["code"] == "allowance_not_permitted"

    revoked = clients.ui.delete("/api/allowances", params={"action_class": "write"})
    assert revoked.json() == {"allowed": []}
    assert clients.mcp.post("/api/actions/stelle_note", json={"text": "x"}).json()["status"] == (
        "pending"
    )


def test_errors_are_json_with_code(clients: Clients) -> None:
    missing = clients.mcp.post("/api/actions/no_such_action", json={})
    assert missing.status_code == 404
    assert missing.json()["code"] == "action_not_found"

    invalid = clients.mcp.post("/api/actions/stelle_note", json={"text": ""})
    assert invalid.status_code == 422
    assert invalid.json()["code"] == "invalid_arguments"

    not_object = clients.mcp.post("/api/actions/stelle_ping", json=[1, 2])
    assert not_object.status_code == 422
    assert not_object.json()["code"] == "invalid_request"

    no_approval = clients.mcp.get("/api/approvals/ap_000000000000")
    assert no_approval.status_code == 404
    assert no_approval.json()["code"] == "approval_not_found"

    no_endpoint = clients.ui.get("/api/nothing-here")
    assert no_endpoint.status_code == 404
    assert no_endpoint.json()["code"] == "not_found"


def test_unexpected_error_has_no_details(
    clients: Clients, dispatcher: Dispatcher, caplog: pytest.LogCaptureFixture
) -> None:
    response = clients.ui.post(
        "/api/actions/db_fail", json={"host": "h", "password": "secret:db_pass"}
    )
    assert response.status_code == 500
    body = response.json()
    assert body["code"] == "internal_error"
    assert "RuntimeError" not in body["message"]
    assert "Traceback" not in response.text
    assert "login failed" not in response.text
    assert "RuntimeError: login failed for password secret:db_pass" in caplog.text


def test_tools_come_from_the_registry(clients: Clients) -> None:
    tools = {t["name"]: t for t in clients.mcp.get("/api/tools").json()}
    assert {"stelle_ping", "approval_status", "stelle_note"} <= set(tools)
    assert tools["stelle_ping"]["needs_approval"] == "never"
    assert tools["stelle_note"]["needs_approval"] == "unless_allowed"
    assert tools["db_drop"]["needs_approval"] == "always"
    assert "approval_status" in tools["stelle_note"]["description"]
    assert tools["stelle_note"]["input_schema"]["required"] == ["text"]


def test_ping(clients: Clients, workspace: Workspace) -> None:
    output = clients.mcp.post("/api/actions/stelle_ping", json={}).json()["output"]
    assert output["workspace"] == workspace.root.name
    assert output["uptime_seconds"] >= 0


def test_audit_filters_and_verify(clients: Clients) -> None:
    clients.mcp.post("/api/actions/stelle_ping", json={})
    approval_id = _pending(clients)
    clients.ui.post(f"/api/approvals/{approval_id}/reject")

    everything = clients.ui.get("/api/audit").json()
    assert [e["tool"] for e in everything] == ["stelle_ping", "stelle_note", "stelle_note"]
    assert len(clients.ui.get("/api/audit", params={"tool": "stelle_ping"}).json()) == 1
    assert len(clients.ui.get("/api/audit", params={"actor": "ui"}).json()) == 1
    assert len(clients.ui.get("/api/audit", params={"limit": 2}).json()) == 2
    future = clients.ui.get("/api/audit", params={"since": "2999-01-01T00:00:00Z"}).json()
    assert future == []
    assert clients.ui.get("/api/audit/verify").json() == {
        "ok": True,
        "entries": 3,
        "line": None,
        "reason": None,
    }


def test_audit_pages_newest_first(clients: Clients) -> None:
    for _ in range(3):
        clients.mcp.post("/api/actions/stelle_ping", json={})
    approval_id = _pending(clients)
    clients.ui.post(f"/api/approvals/{approval_id}/reject")

    page = clients.ui.get("/api/audit/entries", params={"limit": 2}).json()
    assert page["total"] == 5
    assert page["offset"] == 0
    assert [e["tool"] for e in page["entries"]] == ["stelle_note", "stelle_note"]
    assert page["entries"][0]["actor"] == "ui"
    assert page["entries"][0]["approval"]["decision"] == "rejected"
    assert page["tools"] == ["stelle_note", "stelle_ping"]
    assert page["actors"] == ["mcp:claude-code", "ui"]

    rest = clients.ui.get("/api/audit/entries", params={"offset": 2, "limit": 10}).json()
    assert [e["tool"] for e in rest["entries"]] == ["stelle_ping"] * 3
    stamps = [e["ts"] for e in page["entries"] + rest["entries"]]
    assert stamps == sorted(stamps, reverse=True)

    pings = clients.cli.get(
        "/api/audit/entries", params={"tool": "stelle_ping", "actor": "mcp"}
    ).json()
    assert pings["total"] == 3
    assert pings["tools"] == ["stelle_note", "stelle_ping"]
    future = clients.ui.get("/api/audit/entries", params={"since": "2999-01-01T00:00:00Z"})
    assert future.json()["total"] == 0
    assert future.json()["entries"] == []
    assert clients.ui.get("/api/audit/entries", params={"limit": 501}).status_code == 422


def test_allowance_grant_is_in_the_audit_log(clients: Clients) -> None:
    clients.ui.post("/api/allowances", json={"action_class": "write"})
    ran = clients.mcp.post("/api/actions/stelle_note", json={"text": "allowed"})
    assert ran.json()["status"] == "ok"
    entries = clients.ui.get("/api/audit/entries").json()["entries"]
    assert [e["tool"] for e in entries] == ["stelle_note", "session_allow"]
    assert entries[0]["approval"] == {"decision": "allowed_for_session"}
    assert entries[1]["actor"] == "ui"
    assert entries[1]["approval"]["decision"] == "granted"


def test_verify_names_an_edited_line(clients: Clients, workspace: Workspace) -> None:
    for _ in range(3):
        clients.mcp.post("/api/actions/stelle_ping", json={})
    assert clients.ui.get("/api/audit/verify").json()["ok"] is True
    lines = workspace.audit_file.read_text(encoding="utf-8").splitlines()
    lines[1] = lines[1].replace('"stelle_ping"', '"stelle_pong"')
    workspace.audit_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
    result = clients.ui.get("/api/audit/verify").json()
    assert result["ok"] is False
    assert result["line"] == 2
    assert "changed" in result["reason"]


def test_list_approvals_by_status(clients: Clients) -> None:
    first = _pending(clients)
    _pending(clients)
    clients.ui.post(f"/api/approvals/{first}/reject")
    pending = clients.ui.get("/api/approvals", params={"status": "pending"}).json()
    assert len(pending) == 1
    assert len(clients.ui.get("/api/approvals").json()) == 2


def test_serves_built_ui(clients: Clients, static_dir: Path) -> None:
    (static_dir / "index.html").write_text("<p>built ui</p>", encoding="utf-8")
    (static_dir / "assets").mkdir()
    (static_dir / "assets" / "app.js").write_text("console.log(1)", encoding="utf-8")
    (static_dir.parent / "outside.txt").write_text("private", encoding="utf-8")

    assert clients.ui.get("/").text == "<p>built ui</p>"
    assert clients.ui.get("/assets/app.js").text == "console.log(1)"
    # Client-side routes get the app.
    assert clients.ui.get("/data/tables").text == "<p>built ui</p>"
    for path in ("/../outside.txt", "/%2e%2e/outside.txt", "/assets/../../outside.txt"):
        assert "private" not in clients.ui.get(path).text
    # Assets need the cookie like everything else.
    assert clients.anon.get("/assets/app.js").status_code == 401


def test_logs_have_no_tokens(
    clients: Clients, credentials: Credentials, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    clients.anon.get(f"/?token={credentials.ui_token}")
    clients.mcp.post("/api/actions/stelle_ping", json={})
    # The test client logs its own request URLs; only the server's logs count.
    server_logs = [r.getMessage() for r in caplog.records if not r.name.startswith("httpx")]
    for token in (credentials.ui_token, credentials.cli_token, credentials.mcp_token):
        assert all(token not in line for line in server_logs)
