"""What the API view's routes and the tree actions return never holds a secret's value (STL-13).

A request refers to a secret and another holds a credential written out in full. Each is
created, duplicated, renamed, moved and deleted, from the UI and through an MCP approval,
and sent to a server that echoes everything and sets a cookie with the value. Then every
response, the audit log and the routes the view uses are searched for the values.
"""

import json
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel

from stelle.api.engine import engine_for
from stelle.core.actions import Actor
from stelle.core.actions import registry as default_registry
from stelle.core.dispatcher import Completed, Dispatcher, Pending
from stelle.core.errors import StelleError
from stelle.core.secrets import KeyringStore, Secrets
from stelle.core.workspace import Workspace
from stelle.server.app import create_app
from stelle.server.auth import Credentials
from tests.api.conftest import Write
from tests.api.server import TestServer
from tests.core.helpers import InMemoryKeyring

SECRET = "view-leak-secret-Qz7Kp2"
WRITTEN = "view-leak-written-Hm4Vd8"
MCP = "mcp:test"


@pytest.fixture
def setup(workspace: Workspace) -> Iterator[tuple[Dispatcher, TestClient]]:
    store = KeyringStore(InMemoryKeyring())
    store.set("view_key", SECRET)
    settings = workspace.load_settings()
    settings.audit.log_ui_and_cli = True
    d = Dispatcher(workspace, settings=settings, secrets=Secrets(store), registry=default_registry)
    engine_for(d._context(Actor.parse("ui"))).hosts.set(  # pyright: ignore[reportPrivateUsage]
        "view_key", ["127.0.0.1"], "ui"
    )
    credentials = Credentials()
    app = create_app(workspace, settings, d, credentials=credentials, port=7241)
    headers = {"Authorization": f"Bearer {credentials.ui_token}"}
    with TestClient(app, base_url="http://127.0.0.1:7241", headers=headers) as client:
        yield d, client


def test_the_view_and_tree_actions_return_no_secret(
    setup: tuple[Dispatcher, TestClient], target: TestServer, write: Write, workspace: Workspace
) -> None:
    d, user = setup
    write("view/collection.yaml", f"base_url: {target.url}\n")
    write("view/environments/env.yaml", 'variables:\n  key: "{{secret:view_key}}"\n')
    write(
        "view/uses.yaml",
        "method: POST\nurl: /echo\nheaders:\n  - name: X-Key\n    value: '{{key}}'\n",
    )
    write(
        "view/written.yaml",
        f"url: /echo\nauth:\n  type: bearer\n  token: {WRITTEN}\n",
    )

    returned: list[str] = []

    def keep(value: Any) -> Any:
        if isinstance(value, StelleError):
            returned.extend([value.message, str(value)])
        elif isinstance(value, BaseModel):
            returned.append(value.model_dump_json())
        else:
            returned.append(json.dumps(value, default=str))
        return value

    def approved(name: str, args: dict[str, Any]) -> Any:
        pending = keep(d.call(name, args, MCP))
        assert isinstance(pending, Pending), pending
        keep(d.approval_status(pending.approval_id))
        return keep(d.approve(pending.approval_id, "ui"))

    # Sends, so the history, the cookie jar and the stored bodies have the value in play.
    sent = keep(d.call("api_send_saved", {"request": "view/uses", "environment": "env"}, "ui"))
    assert isinstance(sent, Completed)
    cookie = {
        "url": f"{target.url}/cookies/set?k={{{{secret:view_key}}}}",
        "auth": {"type": "none"},
    }
    keep(d.call("api_send", {"request": cookie, "collection": "view", "environment": "env"}, "ui"))
    keep(d.call("api_send_saved", {"request": "view/written"}, "ui"))
    assert SECRET in json.dumps(target.hits) and WRITTEN in json.dumps(target.hits)

    # The tree, from the UI and through approvals.
    def path_of(out: Any) -> str:
        assert isinstance(out, Completed) or getattr(out, "error", None) is None, out
        output = out.output if isinstance(out, Completed) else out.result
        return str(output["path"])

    keep(d.call("api_create_folder", {"parent": "view", "name": "inner"}, "ui"))
    copy = path_of(keep(d.call("api_duplicate_request", {"path": "view/written"}, "ui")))
    keep(d.call("api_duplicate_request", {"path": "view/uses"}, "ui"))
    approved("api_duplicate_request", {"path": "view/written"})
    renamed = path_of(
        keep(d.call("api_rename_item", {"kind": "request", "path": copy, "name": "Renamed"}, "ui"))
    )
    approved("api_move_item", {"kind": "request", "path": renamed, "to": "view/inner"})
    keep(
        d.call("api_move_item", {"kind": "request", "path": "view/uses", "to": "view/inner"}, "ui")
    )
    approved(
        "api_save_environment",
        {"collection": "view", "name": "second", "variables": {"key": "{{secret:view_key}}"}},
    )
    approved("api_delete_item", {"kind": "folder", "path": "view/inner"})
    for actor in ("ui", MCP):
        keep(d.call("api_list_cookies", {"collection": "view", "environment": "env"}, actor))
        keep(d.call("api_list_collections", {}, actor))
        keep(d.call("api_list_environments", {"collection": "view"}, actor))
    approved("api_clear_cookies", {"collection": "view", "environment": "env"})

    # The routes only the view uses.
    keep(user.get("/api/secret-hosts").text)
    keep(user.put("/api/secret-hosts/view_key", json={"hosts": ["127.0.0.1"]}).text)
    keep(user.get(f"/api/sends/{sent.output['send_id']}/body").text)
    keep(user.get("/api/secrets").text)
    keep(user.put("/api/imports/leak.json", content=b'{"info": {}}').text)

    returned.extend(a.model_dump_json() for a in d.approvals.list())
    returned.extend(e.model_dump_json() for e in d.audit.read())
    assert len(returned) > 30
    for text in returned:
        assert SECRET not in text, text[:300]
        # A credential written out in a file is the user's to see in the UI, never MCP's.
        if '"actor":"mcp' in text or "mcp:" in text:
            assert WRITTEN not in text, text[:300]
    assert d.audit.verify().ok
    for path in workspace.root.rglob("*"):
        if path.is_file() and path.suffix != ".yaml":
            assert SECRET.encode() not in path.read_bytes(), path
