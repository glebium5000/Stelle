"""Importing OpenAPI 3.0 and 3.1 files."""

import json
from pathlib import Path

import pytest

from stelle.core.dispatcher import Dispatcher
from stelle.core.errors import StelleError
from stelle.core.workspace import Workspace
from tests.api.importing import credentials, do_import, fixture, load, skipped


@pytest.fixture
def v30(dispatcher: Dispatcher) -> dict[str, object]:
    return do_import(dispatcher, {"path": fixture("openapi-3.0.yaml")})


@pytest.fixture
def v31(dispatcher: Dispatcher) -> dict[str, object]:
    return do_import(dispatcher, {"path": fixture("openapi-3.1.json")})


def test_one_request_per_operation_in_folders_by_tag(v30: dict[str, object]) -> None:
    assert v30["format"] == "openapi"
    assert v30["requests"] == [
        "allotment-bookings/plots/list-plots",
        "allotment-bookings/plots/create-plot",
        "allotment-bookings/plots/get-plot",
        "allotment-bookings/tools/hire-tool",
        "allotment-bookings/tools/upload-tool-photo",
        "allotment-bookings/members/import-members",
        "allotment-bookings/health-check",
    ]
    assert v30["folders"] == [
        "allotment-bookings/plots",
        "allotment-bookings/tools",
        "allotment-bookings/members",
    ]


def test_servers_become_environments_with_base_url(
    v30: dict[str, object], workspace: Workspace
) -> None:
    assert v30["environments"] == ["production", "local"]
    assert load(workspace, "allotment-bookings/collection.yaml")["base_url"] == (
        "https://allotments.example.test/v1"
    )
    assert load(workspace, "allotment-bookings/environments/local.yaml")["variables"] == {
        "base_url": "http://localhost:5050/v1"
    }


def test_parameters_become_variables_with_examples(
    v30: dict[str, object], workspace: Workspace
) -> None:
    del v30
    listing = load(workspace, "allotment-bookings/plots/list-plots.yaml")
    assert listing["name"] == "List plots"
    assert listing["url"] == "/plots"
    assert listing["query"] == [
        {"name": "limit", "value": "{{limit}}", "enabled": False},
        {"name": "site", "value": "{{site}}"},
    ]
    assert listing["variables"] == {"limit": "25", "site": "north"}

    plot = load(workspace, "allotment-bookings/plots/get-plot.yaml")
    assert plot["name"] == "getPlot"
    assert plot["url"] == "/plots/{{plotId}}"
    assert plot["variables"]["plotId"] == "17"
    assert plot["headers"] == [
        {"name": "X-Request-Id", "value": "{{X-Request-Id}}", "enabled": False}
    ]


def test_bodies_are_built_from_schemas_and_examples(
    v30: dict[str, object], v31: dict[str, object], workspace: Workspace
) -> None:
    del v30, v31
    create = load(workspace, "allotment-bookings/plots/create-plot.yaml")
    body = json.loads(create["body"]["content"])
    assert body["site"] == "north"
    assert body["size"] == {"width_m": 5.5, "length_m": 10}
    # The schema refers to itself; the loop stops instead of going on forever.
    assert body["tenant"]["referred_by"] is None

    hire = load(workspace, "allotment-bookings/tools/hire-tool.yaml")
    assert hire["body"]["fields"] == [
        {"name": "tool", "value": "rotavator"},
        {"name": "days", "value": "1"},
    ]
    photo = load(workspace, "allotment-bookings/tools/upload-tool-photo.yaml")
    assert photo["body"]["parts"][1] == {"name": "image", "file": "files/image"}

    schedule = load(workspace, "choir-rota/rehearsals/schedule-rehearsal.yaml")
    assert json.loads(schedule["body"]["content"])["room"] == "Hall B"
    notes = load(workspace, "choir-rota/rehearsals/put-notes.yaml")
    assert notes["body"] == {"type": "text", "content": "Watch the tempo in bar 12."}


def test_security_schemes_become_auth_with_secret_references(
    v30: dict[str, object], v31: dict[str, object], workspace: Workspace
) -> None:
    assert load(workspace, "allotment-bookings/collection.yaml")["auth"] == {
        "type": "bearer",
        "token": "{{secret:allotment_bookings_bearer_auth}}",
    }
    assert load(workspace, "allotment-bookings/health-check.yaml")["auth"] == {"type": "none"}
    assert load(workspace, "allotment-bookings/tools/hire-tool.yaml")["auth"] == {
        "type": "api_key",
        "key": "X-Society-Key",
        "value": "{{secret:allotment_bookings_api_key_header}}",
    }
    assert set(credentials(v30)) == {
        "allotment_bookings_bearer_auth",
        "allotment_bookings_api_key_header",
    }
    schedule = load(workspace, "choir-rota/rehearsals/schedule-rehearsal.yaml")
    assert schedule["auth"] == {
        "type": "basic",
        "username": "{{basic_auth_username}}",
        "password": "{{secret:choir_rota_basic_auth}}",
    }
    assert credentials(v31)["choir_rota_api_key_query"]["hosts"] == ["eu.rota.example.test"]


def test_server_variables_take_their_defaults(v31: dict[str, object], workspace: Workspace) -> None:
    assert v31["environments"] == ["default"]
    assert load(workspace, "choir-rota/collection.yaml")["base_url"] == (
        "https://eu.rota.example.test/api"
    )


def test_the_report_lists_what_was_left_out(v30: dict[str, object], v31: dict[str, object]) -> None:
    assert skipped(v30) == [
        ("GET /plots/{plotId}", "the cookie parameter session"),
        ("PUT /tools/{toolId}/photo", "the file to upload"),
        (
            "paths./members/import.post.requestBody",
            "the $ref to https://schemas.example.test/members.yaml#/MembersImport",
        ),
        ("POST /members/import", "the security scheme oauth (OAuth 2.0)"),
    ]
    assert skipped(v31) == [("the API", "webhooks")]


def test_a_ref_loop_is_refused_with_the_place(dispatcher: Dispatcher) -> None:
    with pytest.raises(StelleError) as caught:
        do_import(dispatcher, {"path": fixture("openapi-ref-loop.yaml")})
    assert caught.value.code == "import_failed"
    assert "openapi-ref-loop.yaml" in caught.value.message
    assert "comes back to itself" in caught.value.message


def test_swagger_2_is_refused(dispatcher: Dispatcher) -> None:
    with pytest.raises(StelleError) as caught:
        do_import(dispatcher, {"path": fixture("swagger-2.0.json"), "format": "openapi"})
    assert caught.value.code == "import_failed"
    assert "Swagger 2.0" in caught.value.message


def test_an_alias_bomb_is_refused(dispatcher: Dispatcher, tmp_path: Path) -> None:
    lines = ["openapi: 3.0.0", "a0: &a0 [x, x, x, x, x, x, x, x, x, x]"]
    for i in range(1, 9):
        lines.append(f"a{i}: &a{i} [{', '.join(f'*a{i - 1}' for _ in range(10))}]")
    source = tmp_path / "bomb.yaml"
    source.write_text("\n".join(lines) + "\n")
    with pytest.raises(StelleError) as caught:
        do_import(dispatcher, {"path": str(source)})
    assert caught.value.code == "import_failed"
