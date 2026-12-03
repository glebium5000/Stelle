"""Importing Postman v2.1 collections and environments."""

import json
from pathlib import Path

import pytest

from stelle.core.dispatcher import Dispatcher
from stelle.core.errors import StelleError
from stelle.core.workspace import Workspace
from tests.api.importing import CREDENTIALS, credentials, do_import, files, fixture, load, skipped


@pytest.fixture
def report(dispatcher: Dispatcher) -> dict[str, object]:
    return do_import(
        dispatcher,
        {
            "path": fixture("postman.json"),
            "environment_files": [fixture("postman.environment.json")],
        },
    )


def test_folders_requests_and_environments_come_in(
    report: dict[str, object], workspace: Workspace
) -> None:
    assert report["format"] == "postman"
    assert report["collection"] == "bookshop-api"
    assert report["new_collection"] is True
    assert report["requests"] == [
        "bookshop-api/books/list-books",
        "bookshop-api/books/get-book",
        "bookshop-api/books/create-book",
        "bookshop-api/books/upload-cover",
        "bookshop-api/accounts/log-in",
        "bookshop-api/accounts/me",
        "bookshop-api/accounts/refresh-with-oauth",
        "bookshop-api/search",
        "bookshop-api/import-stock",
    ]
    assert report["folders"] == ["bookshop-api/books", "bookshop-api/accounts"]
    assert report["environments"] == ["staging"]

    collection = load(workspace, "bookshop-api/collection.yaml")
    assert collection["name"] == "Bookshop API"
    assert collection["variables"] == {
        "base_url": "https://shop.example.test/api",
        "page_size": "20",
    }
    assert collection["order"] == ["books", "accounts", "search", "import-stock"]
    env = load(workspace, "bookshop-api/environments/staging.yaml")
    assert env["variables"]["base_url"] == "https://staging.shop.example.test/api"


def test_each_body_type_comes_in(report: dict[str, object], workspace: Workspace) -> None:
    del report
    create = load(workspace, "bookshop-api/books/create-book.yaml")
    assert create["body"]["type"] == "json"
    assert json.loads(create["body"]["content"])["title"] == "Persuasion"

    cover = load(workspace, "bookshop-api/books/upload-cover.yaml")
    assert cover["body"]["parts"] == [
        {"name": "caption", "value": "Front cover"},
        {"name": "image", "file": "covers/persuasion.png"},
    ]

    login = load(workspace, "bookshop-api/accounts/log-in.yaml")
    assert login["body"]["type"] == "form"
    assert [f["name"] for f in login["body"]["fields"]] == ["username", "password", "remember"]
    assert login["body"]["fields"][2]["enabled"] is False

    search = load(workspace, "bookshop-api/search.yaml")
    assert search["body"]["type"] == "graphql"
    assert search["body"]["query"].startswith("query Find")

    stock = load(workspace, "bookshop-api/import-stock.yaml")
    assert stock["body"] == {
        "type": "binary",
        "file": "stock/today.csv",
        "content_type": "text/csv",
    }
    assert "headers" not in stock


def test_urls_query_and_path_variables(report: dict[str, object], workspace: Workspace) -> None:
    del report
    listing = load(workspace, "bookshop-api/books/list-books.yaml")
    assert listing["url"] == "{{base_url}}/books"
    assert [(q["name"], q["value"]) for q in listing["query"]] == [
        ("limit", "{{page_size}}"),
        ("sort", "title"),
        ("debug", "true"),
    ]
    assert listing["query"][2]["enabled"] is False
    book = load(workspace, "bookshop-api/books/get-book.yaml")
    assert book["url"] == "{{base_url}}/books/{{bookId}}"
    assert book["variables"] == {"bookId": "978-0141439518"}


def test_auth_at_each_level(report: dict[str, object], workspace: Workspace) -> None:
    del report
    assert load(workspace, "bookshop-api/collection.yaml")["auth"] == {
        "type": "bearer",
        "token": "{{secret:bookshop_api_token}}",
    }
    assert load(workspace, "bookshop-api/accounts/folder.yaml")["auth"] == {"type": "none"}
    me = load(workspace, "bookshop-api/accounts/me.yaml")
    assert me["auth"] == {
        "type": "basic",
        "username": "clerk",
        "password": "{{secret:bookshop_api_password_2}}",
    }
    assert "auth" not in load(workspace, "bookshop-api/books/create-book.yaml")


def test_the_report_lists_what_was_left_out(report: dict[str, object]) -> None:
    assert skipped(report) == [
        ("the collection", "the pre-request script"),
        ("the collection", "the variable old_flag"),
        ("Books/List books", "1 saved example response"),
        ("Books/Create book", "the test script"),
        ("Accounts/Refresh with OAuth", "oauth2 auth"),
        ("environment Staging", "the variable unused"),
    ]


def test_credentials_become_secret_references(
    report: dict[str, object], workspace: Workspace
) -> None:
    found = credentials(report)
    assert set(found) == {
        "bookshop_api_token",
        "bookshop_api_password",
        "bookshop_api_password_2",
        "bookshop_api_x_api_key",
        "bookshop_api_admin_password",
    }
    assert found["bookshop_api_x_api_key"]["where"] == ["Accounts/Me: X-Api-Key header"]
    assert found["bookshop_api_token"]["hosts"] == [
        "shop.example.test",
        "staging.shop.example.test",
    ]
    assert found["bookshop_api_admin_password"]["hosts"] == ["staging.shop.example.test"]
    text = "\n".join(files(workspace).values())
    for value in CREDENTIALS:
        assert value not in text
    assert "{{secret:bookshop_api_admin_password}}" in text


def test_an_environment_file_alone_goes_into_a_collection(
    report: dict[str, object], dispatcher: Dispatcher, workspace: Workspace
) -> None:
    del report
    (workspace.collections / "bookshop-api/environments/staging.yaml").unlink()
    out = do_import(
        dispatcher, {"path": fixture("postman.environment.json"), "into": "bookshop-api"}
    )
    assert out["requests"] == []
    assert out["environments"] == ["staging"]
    assert (workspace.collections / "bookshop-api/environments/staging.yaml").is_file()


def test_v2_0_is_refused_with_the_place(dispatcher: Dispatcher) -> None:
    with pytest.raises(StelleError) as caught:
        do_import(dispatcher, {"path": fixture("postman-v2.0.json")})
    assert caught.value.code == "import_failed"
    assert "postman-v2.0.json" in caught.value.message
    assert "info.schema" in caught.value.message
    assert "v2.1" in caught.value.message


def test_bad_json_is_refused_with_line_and_column(dispatcher: Dispatcher) -> None:
    with pytest.raises(StelleError) as caught:
        do_import(dispatcher, {"path": fixture("postman-bad.json")})
    assert caught.value.code == "import_failed"
    assert "postman-bad.json" in caught.value.message
    assert "line 8, column 3" in caught.value.message
    assert '"A"' not in caught.value.message


def test_a_collection_that_isnt_v2_1_is_refused(dispatcher: Dispatcher, tmp_path: Path) -> None:
    source = tmp_path / "thing.json"
    source.write_text(json.dumps({"info": {"name": "x"}, "item": []}))
    with pytest.raises(StelleError) as caught:
        do_import(dispatcher, {"path": str(source), "format": "postman"})
    assert caught.value.code == "import_failed"
