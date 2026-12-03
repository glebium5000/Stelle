"""Importing Insomnia exports: v4 JSON and v5 YAML."""

import json
from pathlib import Path

import pytest

from stelle.core.dispatcher import Dispatcher
from stelle.core.errors import StelleError
from stelle.core.workspace import Workspace
from tests.api.importing import CREDENTIALS, credentials, do_import, files, fixture, load, skipped


@pytest.fixture
def v4(dispatcher: Dispatcher) -> dict[str, object]:
    return do_import(dispatcher, {"path": fixture("insomnia-v4.json")})


@pytest.fixture
def v5(dispatcher: Dispatcher) -> dict[str, object]:
    return do_import(dispatcher, {"path": fixture("insomnia-v5.yaml")})


def test_v4_folders_requests_and_environments(v4: dict[str, object], workspace: Workspace) -> None:
    assert v4["format"] == "insomnia"
    assert v4["requests"] == [
        "weather-station/readings/latest-reading",
        "weather-station/readings/submit-reading",
        "weather-station/readings/upload-photo",
        "weather-station/get-token",
        "weather-station/alerts-by-oauth",
    ]
    assert v4["folders"] == ["weather-station/readings"]
    assert v4["environments"] == ["production"]
    # The base environment holds the collection's variables; sub-environments are environments.
    assert load(workspace, "weather-station/collection.yaml")["variables"] == {
        "base_url": "http://localhost:8080/api",
        "units": "metric",
    }
    production = load(workspace, "weather-station/environments/production.yaml")
    assert production["variables"] == {
        "base_url": "https://weather.example.test/api",
        "admin.password": "{{secret:weather_station_admin_password}}",
    }
    assert load(workspace, "weather-station/readings/folder.yaml")["variables"] == {
        "station": "north-field"
    }


def test_v4_templates_bodies_and_auth(v4: dict[str, object], workspace: Workspace) -> None:
    del v4
    latest = load(workspace, "weather-station/readings/latest-reading.yaml")
    assert latest["url"] == "{{base_url}}/stations/{{station}}/latest"
    assert latest["query"][1] == {"name": "verbose", "value": "1", "enabled": False}

    submit = load(workspace, "weather-station/readings/submit-reading.yaml")
    assert submit["body"]["type"] == "json"
    assert '"station": "{{station}}"' in submit["body"]["content"]
    assert submit["auth"] == {"type": "bearer", "token": "{{secret:weather_station_token}}"}
    assert submit["settings"]["follow_redirects"] is False

    photo = load(workspace, "weather-station/readings/upload-photo.yaml")
    assert photo["body"]["parts"][1] == {"name": "photo", "file": "photos/storm.jpg"}
    assert photo["auth"]["type"] == "api_key"

    token = load(workspace, "weather-station/get-token.yaml")
    assert token["body"]["type"] == "form"
    assert token["auth"]["username"] == "station-admin"


def test_v4_report(v4: dict[str, object]) -> None:
    assert skipped(v4) == [
        ("the export", "1 gRPC request"),
        ("Readings/Submit reading", "Insomnia template tags, written {% ... %}"),
        ("Alerts by OAuth", "OAuth 2.0 auth"),
    ]
    assert set(credentials(v4)) == {
        "weather_station_token",
        "weather_station_x_station_key",
        "weather_station_client_secret",
        "weather_station_password",
        "weather_station_admin_password",
    }


def test_v5_folders_requests_and_environments(v5: dict[str, object], workspace: Workspace) -> None:
    assert v5["requests"] == [
        "parcel-tracker/parcels/track-parcel",
        "parcel-tracker/parcels/register-parcel",
        "parcel-tracker/list-depots",
        "parcel-tracker/parcel-query",
    ]
    assert v5["environments"] == ["live"]
    assert load(workspace, "parcel-tracker/collection.yaml")["variables"] == {
        "base_url": "http://localhost:3000",
        "depot": "leeds-01",
        "parcel_id": "P-1001",
    }
    track = load(workspace, "parcel-tracker/parcels/track-parcel.yaml")
    # Folder headers are pushed down to each request in the folder.
    assert track["headers"][0] == {"name": "X-Depot", "value": "{{depot}}"}
    assert track["url"] == "{{base_url}}/parcels/{{parcel_id}}"


def test_v5_bodies_and_auth(v5: dict[str, object], workspace: Workspace) -> None:
    del v5
    register = load(workspace, "parcel-tracker/parcels/register-parcel.yaml")
    assert register["body"]["type"] == "text"
    assert register["body"]["content_type"] == "application/xml"
    assert register["auth"] == {
        "type": "api_key",
        "key": "api_key",
        "value": "{{secret:parcel_tracker_api_key}}",
        "add_to": "query",
    }
    query = load(workspace, "parcel-tracker/parcel-query.yaml")
    assert query["body"]["type"] == "graphql"
    assert json.loads(query["body"]["variables"]) == {"id": "P-1001"}
    depots = load(workspace, "parcel-tracker/list-depots.yaml")
    assert depots["headers"] == [
        {"name": "Authorization", "value": "Token {{secret:parcel_tracker_token}}"}
    ]


def test_v5_report(v5: dict[str, object]) -> None:
    assert skipped(v5) == [("Parcels/Register parcel", "the scripts")]


def test_no_credential_is_written(
    v4: dict[str, object], v5: dict[str, object], workspace: Workspace
) -> None:
    text = "\n".join(files(workspace).values()) + json.dumps([v4, v5])
    for value in CREDENTIALS:
        assert value not in text


def test_an_older_export_format_is_refused(dispatcher: Dispatcher, tmp_path: Path) -> None:
    source = tmp_path / "old.json"
    source.write_text(json.dumps({"_type": "export", "__export_format": 3, "resources": []}))
    with pytest.raises(StelleError) as caught:
        do_import(dispatcher, {"path": str(source), "format": "insomnia"})
    assert caught.value.code == "import_failed"
    assert "old.json" in caught.value.message
    assert "__export_format" in caught.value.message


def test_bad_yaml_names_the_line_without_quoting_it(dispatcher: Dispatcher, tmp_path: Path) -> None:
    source = tmp_path / "broken.yaml"
    source.write_text("type: collection.insomnia.rest/5.0\nname: [unclosed\nsecretish: q\n")
    with pytest.raises(StelleError) as caught:
        do_import(dispatcher, {"path": str(source)})
    assert caught.value.code == "import_failed"
    assert "broken.yaml" in caught.value.message
    assert "line" in caught.value.message
    assert "unclosed" not in caught.value.message
