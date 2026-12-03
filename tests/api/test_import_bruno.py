"""Importing Bruno collections: a folder of .bru files with bruno.json."""

import json
import shutil
from pathlib import Path

import pytest

from stelle.api.importers.bruno import Entry, parse_bru
from stelle.core.dispatcher import Dispatcher
from stelle.core.errors import StelleError
from stelle.core.workspace import Workspace
from tests.api.importing import CREDENTIALS, credentials, do_import, files, fixture, load, skipped


@pytest.fixture
def report(dispatcher: Dispatcher) -> dict[str, object]:
    return do_import(dispatcher, {"path": fixture("bruno")})


def test_folders_requests_and_environments_come_in(
    report: dict[str, object], workspace: Workspace
) -> None:
    assert report["format"] == "bruno"
    assert report["collection"] == "library-desk"
    assert report["requests"] == [
        "library-desk/members/find-member",
        "library-desk/members/join",
        "library-desk/members/photo",
        "library-desk/catalogue-search",
        "library-desk/renew-loan",
    ]
    assert report["folders"] == ["library-desk/members"]
    assert sorted(report["environments"]) == ["branch", "local"]  # type: ignore[arg-type]
    collection = load(workspace, "library-desk/collection.yaml")
    assert collection["name"] == "Library Desk"
    assert collection["variables"] == {"api_version": "v2"}
    assert collection["order"] == ["members", "catalogue-search", "renew-loan"]
    assert load(workspace, "library-desk/environments/local.yaml")["variables"] == {
        "base_url": "http://localhost:4000"
    }


def test_each_body_type_comes_in(report: dict[str, object], workspace: Workspace) -> None:
    del report
    join = load(workspace, "library-desk/members/join.yaml")
    assert join["method"] == "POST"
    assert json.loads(join["body"]["content"])["notes"] == "Prefers: mornings"
    assert join["variables"] == {"card_number": "0042-7781"}
    assert join["settings"]["timeout_seconds"] == 15

    photo = load(workspace, "library-desk/members/photo.yaml")
    assert photo["body"]["parts"] == [
        {"name": "caption", "value": "Library card photo"},
        {"name": "photo", "file": "photos/ada.jpg"},
        {"name": "old", "file": "photos/old.jpg", "enabled": False},
    ]
    renew = load(workspace, "library-desk/renew-loan.yaml")
    assert renew["body"] == {
        "type": "form",
        "fields": [{"name": "loan_id", "value": "L-889"}, {"name": "weeks", "value": "2"}],
    }
    search = load(workspace, "library-desk/catalogue-search.yaml")
    assert search["body"]["type"] == "graphql"
    assert search["body"]["query"].startswith("query Search($term: String!) {\n  search")
    assert json.loads(search["body"]["variables"]) == {"term": "engines"}


def test_params_headers_and_auth(report: dict[str, object], workspace: Workspace) -> None:
    del report
    find = load(workspace, "library-desk/members/find-member.yaml")
    assert find["url"] == "{{base_url}}/{{api_version}}/members/{{memberId}}"
    assert find["variables"] == {"memberId": "M-2041"}
    assert find["query"] == [
        {"name": "expand", "value": "loans"},
        {"name": "include_deleted", "value": "true", "enabled": False},
    ]
    assert find["headers"] == [
        {"name": "X-Client", "value": "stelle-fixture"},
        {"name": "Accept", "value": "application/json"},
    ]
    assert load(workspace, "library-desk/collection.yaml")["auth"] == {
        "type": "bearer",
        "token": "{{secret:library_desk_token}}",
    }
    assert load(workspace, "library-desk/renew-loan.yaml")["auth"] == {
        "type": "api_key",
        "key": "X-Desk-Key",
        "value": "{{secret:library_desk_x_desk_key}}",
    }
    assert load(workspace, "library-desk/catalogue-search.yaml")["auth"] == {"type": "none"}


def test_the_report_lists_what_was_left_out(report: dict[str, object]) -> None:
    assert skipped(report) == [
        ("Members/Find member", "the pre-request script"),
        ("Members/Find member", "the tests"),
        ("Renew loan", "the assertions"),
        ("the collection", "file paths as Bruno wrote them"),
    ]


def test_credentials_become_secret_references(
    report: dict[str, object], workspace: Workspace
) -> None:
    found = credentials(report)
    assert set(found) == {
        "library_desk_token",
        "library_desk_password",
        "library_desk_x_desk_key",
        "library_desk_desk_password",
        "library_desk_service_token",
    }
    branch = load(workspace, "library-desk/environments/branch.yaml")["variables"]
    assert branch["desk_password"] == "{{secret:library_desk_desk_password}}"
    assert branch["service_token"] == "{{secret:library_desk_service_token}}"
    assert "old_url" not in branch
    text = "\n".join(files(workspace).values())
    for value in CREDENTIALS:
        assert value not in text


def test_a_folder_without_bruno_json_is_refused(dispatcher: Dispatcher) -> None:
    with pytest.raises(StelleError) as caught:
        do_import(dispatcher, {"path": fixture("bruno-missing-config")})
    assert caught.value.code == "import_failed"
    assert "bruno-missing-config" in caught.value.message
    assert "bruno.json" in caught.value.message


def test_one_bru_file_is_refused(dispatcher: Dispatcher) -> None:
    with pytest.raises(StelleError) as caught:
        do_import(dispatcher, {"path": fixture("bruno/Renew loan.bru")})
    assert caught.value.code == "import_failed"
    assert "bruno.json" in caught.value.message


def test_a_broken_block_names_the_file_and_line(dispatcher: Dispatcher, tmp_path: Path) -> None:
    copy = tmp_path / "bruno"
    shutil.copytree(fixture("bruno"), copy)
    (copy / "Broken.bru").write_text("meta {\n  name: Broken\n\nget {\n  url: x\n}\n")
    with pytest.raises(StelleError) as caught:
        do_import(dispatcher, {"path": str(copy)})
    assert caught.value.code == "import_failed"
    assert "Broken.bru" in caught.value.message
    assert "line" in caught.value.message


def test_parse_bru_reads_dictionaries_text_and_lists() -> None:
    parsed = parse_bru(
        "meta {\n  name: A: B\n  seq: 2\n}\n\n"
        'body:json {\n  {\n    "a": 1\n  }\n}\n\n'
        "vars:secret [\n  one,\n  two\n]\n",
        "a.bru",
    )
    assert parsed.dicts["meta"] == [Entry("name", "A: B"), Entry("seq", "2")]
    assert parsed.texts["body:json"] == '{\n  "a": 1\n}'
    assert parsed.lists["vars:secret"] == ["one", "two"]
