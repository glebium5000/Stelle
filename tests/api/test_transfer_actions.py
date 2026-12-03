"""api_import, api_import_preview and api_export_code through the dispatcher, from each
kind of caller."""

import shutil
from pathlib import Path

import pytest

from stelle.core.approvals import ApprovalStatus
from stelle.core.dispatcher import Completed, Dispatcher, Pending
from stelle.core.errors import StelleError
from stelle.core.workspace import Workspace
from tests.api.conftest import Write
from tests.api.importing import CREDENTIALS, fixture, output

ACTORS = ["ui", "cli", "mcp:test"]


@pytest.fixture
def inside(workspace: Workspace) -> str:
    """The Postman fixture copied into the workspace, where MCP may read it."""
    target = workspace.root / "imports" / "postman.json"
    target.parent.mkdir()
    shutil.copy(fixture("postman.json"), target)
    return "imports/postman.json"


@pytest.mark.parametrize("actor", ACTORS)
def test_export_runs_for_every_caller(actor: str, dispatcher: Dispatcher, collection: str) -> None:
    done = dispatcher.call(
        "api_export_code",
        {"request": f"{collection}/echo", "format": "httpx", "environment": "local"},
        actor,
    )
    assert isinstance(done, Completed)
    assert output(done)["path"] == "demo/echo"
    assert "import httpx" in output(done)["code"]


@pytest.mark.parametrize("actor", ["ui", "cli"])
def test_import_runs_for_the_user(actor: str, dispatcher: Dispatcher, inside: str) -> None:
    done = dispatcher.call("api_import", {"path": inside}, actor)
    assert isinstance(done, Completed)
    assert len(output(done)["requests"]) == 9


def test_preview_writes_nothing(dispatcher: Dispatcher, inside: str, workspace: Workspace) -> None:
    done = dispatcher.call("api_import_preview", {"path": inside}, "mcp:test")
    assert isinstance(done, Completed)
    assert len(output(done)["requests"]) == 9
    assert not (workspace.collections / "bookshop-api").exists()


def test_mcp_import_asks_and_lists_the_requests(
    dispatcher: Dispatcher, inside: str, workspace: Workspace
) -> None:
    preview = dispatcher.call("api_import_preview", {"path": inside}, "mcp:test")
    assert isinstance(preview, Completed)
    creates: list[str] = output(preview)["requests"]
    pending = dispatcher.call("api_import", {"path": inside, "creates": creates}, "mcp:test")
    assert isinstance(pending, Pending)
    assert pending.summary.startswith(
        "Import imports/postman.json as a new collection, creating 9 requests: "
        "bookshop-api/books/list-books, bookshop-api/books/get-book"
    )
    assert not (workspace.collections / "bookshop-api").exists()
    approval = dispatcher.approvals.approve(pending.approval_id, "ui")
    assert approval.status == ApprovalStatus.APPROVED, approval.error
    assert (workspace.collections / "bookshop-api/books/list-books.yaml").is_file()


def test_an_approved_import_that_would_now_create_other_requests_stops(
    dispatcher: Dispatcher, inside: str, workspace: Workspace
) -> None:
    pending = dispatcher.call(
        "api_import", {"path": inside, "creates": ["bookshop-api/other"]}, "mcp:test"
    )
    assert isinstance(pending, Pending)
    approval = dispatcher.approvals.approve(pending.approval_id, "ui")
    assert approval.error is not None
    assert approval.error.code == "import_changed"
    assert not (workspace.collections / "bookshop-api").exists()


def test_a_curl_command_is_masked_before_it_is_stored(
    dispatcher: Dispatcher, workspace: Workspace
) -> None:
    command = "curl https://x.test/me -H 'Authorization: Bearer curl-cmd-token-Ws8' --frobnicate"
    pending = dispatcher.call("api_import", {"curl": command}, "mcp:test")
    assert isinstance(pending, Pending)
    approval = dispatcher.approvals.get(pending.approval_id)
    assert "curl-cmd-token-Ws8" not in str(approval.args)
    assert "curl-cmd-token-Ws8" not in pending.summary
    assert "{{secret:x_test_token}}" in str(approval.args["curl"])
    done = dispatcher.approvals.approve(pending.approval_id, "ui")
    assert done.result is not None
    request = (workspace.collections / "x-test/get-me.yaml").read_text()
    assert "{{secret:x_test_token}}" in request
    # The masked command drops the unknown option, so the note travels beside it.
    assert "--frobnicate" in str(approval.args["curl_skipped"])


def test_a_curl_command_that_cant_be_read_fails_without_quoting_it(
    dispatcher: Dispatcher,
) -> None:
    with pytest.raises(StelleError) as caught:
        dispatcher.call("api_import_preview", {"curl": "wget pw-SECRET-9"}, "mcp:test")
    assert caught.value.code == "import_failed"
    assert "pw-SECRET-9" not in caught.value.message
    with pytest.raises(StelleError) as both:
        dispatcher.call("api_import_preview", {"curl": "curl x", "path": "a"}, "ui")
    assert "path" in both.value.message


@pytest.mark.parametrize(
    ("path", "code"),
    [
        ("../outside.json", "path_not_allowed"),
        (".stelle/state.json", "path_not_allowed"),
        ("//server/share/export.json", "path_not_allowed"),
        ("imports/missing.json", "file_not_found"),
    ],
)
def test_mcp_only_reads_inside_the_workspace(
    path: str, code: str, dispatcher: Dispatcher, workspace: Workspace
) -> None:
    shutil.copy(fixture("postman.json"), workspace.root.parent / "outside.json")
    (workspace.root / ".stelle").mkdir(exist_ok=True)
    shutil.copy(fixture("postman.json"), workspace.root / ".stelle" / "state.json")
    with pytest.raises(StelleError) as caught:
        dispatcher.call("api_import_preview", {"path": path}, "mcp:test")
    assert caught.value.code == code


def test_mcp_reads_an_absolute_path_outside_only_from_an_allowed_folder(
    dispatcher: Dispatcher, tmp_path: Path
) -> None:
    folder = tmp_path / "exports"
    folder.mkdir()
    shutil.copy(fixture("postman.json"), folder / "postman.json")
    args = {"path": str(folder / "postman.json")}
    with pytest.raises(StelleError) as caught:
        dispatcher.call("api_import_preview", args, "mcp:test")
    assert caught.value.code == "path_not_allowed"
    dispatcher.settings.api.allowed_folders = [str(folder)]
    assert isinstance(dispatcher.call("api_import_preview", args, "mcp:test"), Completed)
    # The user's own calls read from anywhere.
    assert isinstance(
        dispatcher.call("api_import_preview", {"path": fixture("bruno")}, "ui"), Completed
    )


def test_files_over_20_mb_are_refused(dispatcher: Dispatcher, workspace: Workspace) -> None:
    big = workspace.root / "big.json"
    with big.open("wb") as handle:
        handle.truncate(20 * 1024 * 1024 + 1)
    with pytest.raises(StelleError) as caught:
        dispatcher.call("api_import_preview", {"path": "big.json"}, "ui")
    assert caught.value.code == "import_failed"
    assert "20 MB" in caught.value.message


def test_into_a_collection_that_isnt_there(dispatcher: Dispatcher, inside: str) -> None:
    with pytest.raises(StelleError) as caught:
        dispatcher.call("api_import_preview", {"path": inside, "into": "nope"}, "ui")
    assert caught.value.code == "collection_not_found"


def test_existing_requests_are_skipped_never_overwritten(
    dispatcher: Dispatcher, collection: str, write: Write, workspace: Workspace
) -> None:
    write(f"{collection}/books/list-books.yaml", "name: Mine\nurl: /mine\n")
    out = dispatcher.call("api_import", {"path": fixture("postman.json"), "into": collection}, "ui")
    assert isinstance(out, Completed)
    assert "demo/books/list-books" not in output(out)["requests"]
    assert [s["where"] for s in output(out)["skipped"] if s["what"].startswith("the request")] == [
        "demo/books/list-books"
    ]
    assert (
        (workspace.collections / "demo/books/list-books.yaml").read_text().startswith("name: Mine")
    )
    wheres = [s["where"] for s in output(out)["skipped"]]
    assert "collection demo" in wheres  # its auth and variables stay the collection's own


def test_export_to_mcp_hides_credentials_written_in_the_file(
    dispatcher: Dispatcher, collection: str, write: Write
) -> None:
    write(
        f"{collection}/literal.yaml",
        """
        method: POST
        url: /echo?api_key=pm-header-key-3Lp0&page=2
        headers:
          - name: Authorization
            value: Bearer pm-collection-token-91XkQ
          - name: X-Plain
            value: visible
        body:
          type: json
          content: '{"password": "pm-form-password-55tR", "name": "Ann"}'
        auth:
          type: basic
          username: ann
          password: pm-basic-password-8Uw
        """,
    )
    for format in ("curl", "curl-ps", "httpx", "requests", "fetch", "go"):
        done = dispatcher.call(
            "api_export_code", {"request": f"{collection}/literal", "format": format}, "mcp:test"
        )
        assert isinstance(done, Completed)
        code = output(done)["code"]
        for value in CREDENTIALS:
            assert value not in code, format
        assert "visible" in code and "Ann" in code and "page=2" in code
    user = dispatcher.call("api_export_code", {"request": f"{collection}/literal"}, "ui")
    assert isinstance(user, Completed)
    assert "pm-collection-token-91XkQ" in output(user)["code"]
