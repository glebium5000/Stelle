"""A known secret must never appear in an HTTP response or the server's log.

Uses the actions from `tests.core.helpers` that leak the secret on purpose.
"""

import logging

import pytest
from httpx2 import Response

from stelle.core.workspace import Workspace
from tests.core.helpers import SECRET_NAME, SECRET_VALUE
from tests.server.conftest import Clients

REF = f"secret:{SECRET_NAME}"


def test_secret_never_in_responses(
    clients: Clients, workspace: Workspace, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    responses: list[Response] = []

    def keep(response: Response) -> Response:
        responses.append(response)
        return response

    by_ref = {"host": "db.local", "password": REF}
    by_value = {"host": "db.local", "password": SECRET_VALUE}

    # By value first, before anything resolves the reference.
    for args in (by_value, by_ref):
        for who in ("ui", "cli", "mcp"):
            client = clients.by_name(who)
            keep(client.post("/api/actions/db_read", json=args))
            keep(client.post("/api/actions/db_fail_stelle", json=args))
            keep(client.post("/api/actions/db_write", json=args))
            keep(client.post("/api/actions/db_fail", json=args))

    ids: list[str] = []
    for args in (by_value, by_ref):
        for name in ("db_write", "db_connect", "db_drop", "db_fail"):
            body = keep(clients.mcp.post(f"/api/actions/{name}", json=args)).json()
            assert body["status"] == "pending"
            ids.append(body["approval_id"])
    for approval_id in ids[::2]:
        keep(clients.ui.post(f"/api/approvals/{approval_id}/approve"))
    for approval_id in ids[1::2]:
        keep(clients.cli.post(f"/api/approvals/{approval_id}/reject"))
    for approval_id in ids:
        keep(clients.mcp.get(f"/api/approvals/{approval_id}"))
        keep(clients.mcp.post("/api/actions/approval_status", json={"approval_id": approval_id}))

    keep(clients.ui.post("/api/allowances", json={"action_class": "network"}))
    for args in (by_value, by_ref):
        keep(clients.mcp.post("/api/actions/db_connect", json=args))
        keep(clients.mcp.post("/api/actions/db_fail", json=args))

    # Bad arguments carrying the value, and an unknown action.
    keep(clients.mcp.post("/api/actions/db_read", json={"password": SECRET_VALUE, "host": [1]}))
    keep(clients.mcp.post("/api/actions/nope", json={"token": SECRET_VALUE}))
    keep(clients.mcp.post("/api/actions/db_read", json=[SECRET_VALUE]))

    keep(clients.ui.get("/api/approvals"))
    keep(clients.ui.get("/api/audit"))
    keep(clients.cli.get("/api/audit/verify"))

    assert len(responses) > 60
    statuses = {r.status_code for r in responses}
    assert {200, 404, 422, 500} <= statuses
    for response in responses:
        assert SECRET_VALUE not in response.text, (response.request.url, response.text)
    server_logs = [r.getMessage() for r in caplog.records if not r.name.startswith("httpx")]
    assert all(SECRET_VALUE not in line for line in server_logs)
    notes = workspace.notes_file
    assert not notes.exists()
