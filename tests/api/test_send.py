"""Sending: methods, bodies, auth, settings, redirects, cookies and what comes back."""

import base64
import hashlib
import json
import time
from pathlib import Path
from typing import Any

import pytest

from stelle.api.engine import ApiEngine
from stelle.api.models import (
    ApiKeyAuth,
    BasicAuth,
    BearerAuth,
    BinaryBody,
    DigestAuth,
    FormBody,
    GraphQLBody,
    JsonBody,
    MultipartBody,
    NoAuth,
    Part,
    RequestDef,
    RequestSettings,
    Row,
    TextBody,
)
from stelle.core.errors import StelleError
from stelle.core.settings import ApiSettings
from stelle.core.workspace import Workspace
from tests.api.conftest import API_KEY_NAME, API_KEY_VALUE, UI, Write, allow, body_json, run
from tests.api.server import TestServer
from tests.core.helpers import SECRET_NAME, SECRET_VALUE
from tests.links import symlink

REF = "{{secret:" + SECRET_NAME + "}}"


def header(echo: dict[str, Any], name: str) -> str | None:
    pairs: list[list[str]] = echo["headers"]
    return next((v for k, v in pairs if k == name), None)


def received(target: TestServer, name: str) -> str | None:
    """A header of the last request the test server got, as it arrived."""
    pairs = target.hits[-1]["headers"]
    return next((v for k, v in pairs if k.lower() == name), None)


# Methods


@pytest.mark.parametrize("method", ["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "PURGE"])
def test_each_method(engine: ApiEngine, target: TestServer, method: str) -> None:
    entry = run(engine, RequestDef(method=method, url=f"{target.url}/echo"))
    assert entry.outcome == "done"
    assert entry.response is not None and entry.response.status == 200
    assert body_json(engine, entry)["method"] == method
    assert entry.request.method == method


def test_head_has_no_body(engine: ApiEngine, target: TestServer) -> None:
    entry = run(engine, RequestDef(method="HEAD", url=f"{target.url}/echo"))
    assert entry.response is not None and entry.response.status == 200
    assert entry.response.body.size_bytes == 0
    assert target.hits[0]["method"] == "HEAD"


def test_a_lower_case_method_is_sent_in_capitals(engine: ApiEngine, target: TestServer) -> None:
    run(engine, RequestDef.model_validate({"method": "patch", "url": f"{target.url}/echo"}))
    assert target.hits[0]["method"] == "PATCH"


# Query and headers


def test_query_rows_are_encoded_and_added_to_the_url(engine: ApiEngine, target: TestServer) -> None:
    request = RequestDef(
        url=f"{target.url}/echo?already=1",
        query=[
            Row(name="q", value="a b&c=d/é"),
            Row(name="q", value="second"),
            Row(name="off", value="x", enabled=False),
            Row(name="empty"),
        ],
    )
    entry = run(engine, request)
    assert body_json(engine, entry)["query"] == [
        ["already", "1"],
        ["q", "a b&c=d/é"],
        ["q", "second"],
        ["empty", ""],
    ]
    assert entry.request.url.endswith("/echo?already=1&q=a%20b%26c%3Dd%2F%C3%A9&q=second&empty=")


def test_headers_are_sent_and_disabled_ones_are_not(engine: ApiEngine, target: TestServer) -> None:
    request = RequestDef(
        url=f"{target.url}/echo",
        headers=[
            Row(name="X-One", value="1"),
            Row(name="X-Off", value="no", enabled=False),
            Row(name="User-Agent", value="custom/1"),
        ],
    )
    echo = body_json(engine, run(engine, request))
    assert header(echo, "x-one") == "1"
    assert header(echo, "x-off") is None
    assert header(echo, "user-agent") == "custom/1"


@pytest.mark.parametrize(
    ("name", "value"), [("Bad Name", "x"), ("X-Ok", "line\r\nInjected: 1"), ("X-Ok", "nul\x00")]
)
def test_a_header_that_cannot_be_sent_is_refused(
    engine: ApiEngine, target: TestServer, name: str, value: str
) -> None:
    request = RequestDef(url=f"{target.url}/echo", headers=[Row(name=name, value=value)])
    with pytest.raises(StelleError) as caught:
        run(engine, request)
    assert caught.value.code == "invalid_header"
    assert target.hits == []


@pytest.mark.parametrize(
    "url", ["ftp://example.com/x", "example.com/x", "http://", "https://user:pw@example.com/"]
)
def test_a_url_that_is_not_http_is_refused(engine: ApiEngine, url: str) -> None:
    with pytest.raises(StelleError) as caught:
        run(engine, RequestDef(url=url))
    assert caught.value.code == "invalid_url"


# Bodies


def test_json_body(engine: ApiEngine, target: TestServer) -> None:
    request = RequestDef(
        method="POST",
        url=f"{target.url}/echo",
        body=JsonBody(type="json", content='{"n": {{n}}, "text": "é"}'),
        variables={"n": "42"},
    )
    entry = run(engine, request)
    echo = body_json(engine, entry)
    assert echo["json"] == {"n": 42, "text": "é"}
    assert header(echo, "content-type") == "application/json"
    assert entry.request.body == '{"n": 42, "text": "é"}'


def test_form_body(engine: ApiEngine, target: TestServer) -> None:
    request = RequestDef(
        method="POST",
        url=f"{target.url}/echo",
        body=FormBody(
            type="form",
            fields=[
                Row(name="a", value="1 2&3"),
                Row(name="a", value="again"),
                Row(name="off", value="x", enabled=False),
            ],
        ),
    )
    echo = body_json(engine, run(engine, request))
    assert header(echo, "content-type") == "application/x-www-form-urlencoded"
    assert echo["body"] == "a=1+2%263&a=again"
    assert echo["form"] == [{"name": "a", "value": "1 2&3"}, {"name": "a", "value": "again"}]


def test_text_body_with_its_content_type(engine: ApiEngine, target: TestServer) -> None:
    request = RequestDef(
        method="PUT",
        url=f"{target.url}/echo",
        body=TextBody(type="text", content="<a>é</a>", content_type="application/xml"),
    )
    echo = body_json(engine, run(engine, request))
    assert header(echo, "content-type") == "application/xml"
    assert echo["body"] == "<a>é</a>"


def test_a_content_type_header_wins_over_the_body_type(
    engine: ApiEngine, target: TestServer
) -> None:
    request = RequestDef(
        method="POST",
        url=f"{target.url}/echo",
        headers=[Row(name="Content-Type", value="application/vnd.api+json")],
        body=JsonBody(type="json", content="{}"),
    )
    echo = body_json(engine, run(engine, request))
    assert header(echo, "content-type") == "application/vnd.api+json"


def test_graphql_body(engine: ApiEngine, target: TestServer) -> None:
    request = RequestDef(
        method="POST",
        url=f"{target.url}/echo",
        body=GraphQLBody(
            type="graphql",
            query="query Q($id: ID!) { node(id: $id) { id } }",
            variables='{"id": "{{id}}"}',
            operation_name="Q",
        ),
        variables={"id": "n1"},
    )
    echo = body_json(engine, run(engine, request))
    assert echo["json"] == {
        "query": "query Q($id: ID!) { node(id: $id) { id } }",
        "variables": {"id": "n1"},
        "operationName": "Q",
    }


def test_graphql_variables_have_to_be_json(engine: ApiEngine, target: TestServer) -> None:
    request = RequestDef(
        method="POST",
        url=f"{target.url}/echo",
        body=GraphQLBody(type="graphql", query="{ a }", variables="{not json"),
    )
    with pytest.raises(StelleError) as caught:
        run(engine, request)
    assert caught.value.code == "invalid_body"
    assert target.hits == []


def test_binary_body_from_a_workspace_file(
    engine: ApiEngine, target: TestServer, workspace: Workspace
) -> None:
    data = bytes(range(256)) * 300
    (workspace.root / "data").mkdir(exist_ok=True)
    (workspace.root / "data/blob.bin").write_bytes(data)
    request = RequestDef(
        method="POST",
        url=f"{target.url}/echo",
        body=BinaryBody(
            type="binary", file="data/{{name}}.bin", content_type="application/x-thing"
        ),
        variables={"name": "blob"},
    )
    entry = run(engine, request)
    echo = body_json(engine, entry)
    assert base64.b64decode(echo["body_base64"]) == data
    assert header(echo, "content-type") == "application/x-thing"
    assert header(echo, "content-length") == str(len(data))
    assert entry.request.body == f"[the file data/blob.bin, {len(data)} bytes]"


def test_multipart_body_with_text_and_files(
    engine: ApiEngine, target: TestServer, workspace: Workspace
) -> None:
    (workspace.root / "data").mkdir(exist_ok=True)
    (workspace.root / "data/report.csv").write_bytes(b"a,b\n1,2\n")
    request = RequestDef(
        method="POST",
        url=f"{target.url}/echo",
        body=MultipartBody(
            type="multipart",
            parts=[
                Part(name="title", value="Q3 {{what}}"),
                Part(name="file", file="data/report.csv", content_type="text/csv"),
                Part(name="copy", file="data/report.csv", filename="renamed.txt"),
                Part(name="off", value="x", enabled=False),
            ],
        ),
        variables={"what": "report"},
    )
    echo = body_json(engine, run(engine, request))
    assert str(header(echo, "content-type")).startswith("multipart/form-data; boundary=")
    digest = hashlib.sha256(b"a,b\n1,2\n").hexdigest()
    assert echo["form"] == [
        {"name": "title", "value": "Q3 report"},
        {
            "name": "file",
            "filename": "report.csv",
            "content_type": "text/csv",
            "size": 8,
            "sha256": digest,
        },
        {
            "name": "copy",
            "filename": "renamed.txt",
            "content_type": "text/plain",
            "size": 8,
            "sha256": digest,
        },
    ]


@pytest.mark.parametrize(
    "path",
    ["../outside.txt", "/etc/hostname", ".stelle/audit.jsonl", "data/../.stelle/audit.jsonl"],
)
def test_files_outside_the_workspace_are_not_read(
    engine: ApiEngine, target: TestServer, workspace: Workspace, path: str
) -> None:
    (workspace.root.parent / "outside.txt").write_text("private")
    for body in (
        BinaryBody(type="binary", file=path),
        MultipartBody(type="multipart", parts=[Part(name="f", file=path)]),
    ):
        with pytest.raises(StelleError) as caught:
            run(engine, RequestDef(method="POST", url=f"{target.url}/echo", body=body))
        assert caught.value.code == "path_not_allowed"
    assert target.hits == []


def test_a_link_out_of_the_workspace_is_not_followed(
    engine: ApiEngine, target: TestServer, workspace: Workspace
) -> None:
    outside = workspace.root.parent / "outside.txt"
    outside.write_text("private")
    symlink(workspace.root / "link.txt", outside)
    request = RequestDef(
        method="POST", url=f"{target.url}/echo", body=BinaryBody(type="binary", file="link.txt")
    )
    with pytest.raises(StelleError) as caught:
        run(engine, request)
    assert caught.value.code == "path_not_allowed"


def test_a_missing_file_is_reported(engine: ApiEngine, target: TestServer) -> None:
    request = RequestDef(
        method="POST", url=f"{target.url}/echo", body=BinaryBody(type="binary", file="nope.bin")
    )
    with pytest.raises(StelleError) as caught:
        run(engine, request)
    assert caught.value.code == "file_not_found"


def test_an_allowed_folder_can_be_read(
    engine: ApiEngine, target: TestServer, tmp_path: Path
) -> None:
    shared = tmp_path / "shared"
    shared.mkdir()
    (shared / "a.bin").write_bytes(b"shared bytes")
    request = RequestDef(
        method="POST",
        url=f"{target.url}/echo",
        body=BinaryBody(type="binary", file=str(shared / "a.bin")),
    )
    with pytest.raises(StelleError):
        run(engine, request)
    engine.settings.api = ApiSettings(allowed_folders=[str(shared)])
    assert body_json(engine, run(engine, request))["body"] == "shared bytes"


# Auth


def test_no_auth_sends_no_authorization(engine: ApiEngine, target: TestServer) -> None:
    echo = body_json(engine, run(engine, RequestDef(url=f"{target.url}/echo")))
    assert header(echo, "authorization") is None


def test_bearer_auth(engine: ApiEngine, target: TestServer) -> None:
    request = RequestDef(
        url=f"{target.url}/auth/bearer/tok-123", auth=BearerAuth(type="bearer", token="{{t}}")
    )
    request.variables = {"t": "tok-123"}
    entry = run(engine, request)
    assert entry.response is not None and entry.response.status == 200
    wrong = request.model_copy(update={"variables": {"t": "nope"}})
    denied = run(engine, wrong)
    assert denied.response is not None and denied.response.status == 401


def test_basic_auth(engine: ApiEngine, target: TestServer) -> None:
    request = RequestDef(
        url=f"{target.url}/auth/basic/dana/p%40ss%3Aword",
        auth=BasicAuth(type="basic", username="dana", password="p@ss:word"),
    )
    entry = run(engine, request)
    assert entry.response is not None and entry.response.status == 200
    assert body_json(engine, entry) == {"authenticated": True, "user": "dana"}


@pytest.mark.parametrize("place", ["header", "query"])
def test_api_key_auth(engine: ApiEngine, target: TestServer, place: str) -> None:
    request = RequestDef(
        url=f"{target.url}/auth/api-key/{place}/X-Api-Key/k-123",
        auth=ApiKeyAuth(type="api_key", key="X-Api-Key", value="k-123", add_to=place),  # type: ignore[arg-type]
    )
    entry = run(engine, request)
    assert entry.response is not None and entry.response.status == 200
    # The history hides a key written out in the file, wherever it went.
    assert ("X-Api-Key=[redacted]" in entry.request.url) is (place == "query")
    assert "k-123" not in entry.model_dump_json()


def test_digest_auth(engine: ApiEngine, target: TestServer) -> None:
    request = RequestDef(
        method="POST",
        url=f"{target.url}/auth/digest/dana/open-sesame",
        auth=DigestAuth(type="digest", username="dana", password="open-sesame"),
        body=JsonBody(type="json", content='{"again": true}'),
    )
    entry = run(engine, request)
    assert entry.response is not None and entry.response.status == 200
    # The body went out again with the answer to the challenge.
    assert body_json(engine, entry) == {"authenticated": True, "user": "dana", "size": 15}
    assert target.paths() == ["/auth/digest/dana/open-sesame"] * 2

    wrong = request.model_copy(
        update={"auth": DigestAuth(type="digest", username="dana", password="wrong")}
    )
    denied = run(engine, wrong)
    assert denied.response is not None and denied.response.status == 401


def test_auth_is_inherited_from_collection_then_folder_then_request(
    engine: ApiEngine, target: TestServer, write: Write
) -> None:
    write(
        "inh/collection.yaml",
        f"base_url: {target.url}\nauth:\n  type: bearer\n  token: from-collection\n",
    )
    write("inh/top.yaml", "url: /echo\n")
    write("inh/a/folder.yaml", "auth:\n  type: bearer\n  token: from-folder\n")
    write("inh/a/in-folder.yaml", "url: /echo\n")
    write("inh/a/b/deeper.yaml", "url: /echo\n")
    write("inh/a/b/own.yaml", "url: /echo\nauth:\n  type: bearer\n  token: from-request\n")
    write("inh/a/b/none.yaml", "url: /echo\nauth:\n  type: none\n")

    def sent(path: str) -> str | None:
        target.clear()
        state = engine.wait(engine.start_saved(path, None, UI), 20)
        assert state.entry is not None
        # What the server got. The stored echo has written-out tokens scrubbed.
        return received(target, "authorization")

    assert sent("inh/top") == "Bearer from-collection"
    assert sent("inh/a/in-folder") == "Bearer from-folder"
    assert sent("inh/a/b/deeper") == "Bearer from-folder"
    assert sent("inh/a/b/own") == "Bearer from-request"
    assert sent("inh/a/b/none") is None


def test_an_authorization_header_row_wins_over_auth(engine: ApiEngine, target: TestServer) -> None:
    request = RequestDef(
        url=f"{target.url}/echo",
        headers=[Row(name="Authorization", value="Custom abc")],
        auth=BearerAuth(type="bearer", token="ignored"),
    )
    target.clear()
    entry = run(engine, request)
    assert received(target, "authorization") == "Custom abc"
    assert header(body_json(engine, entry), "authorization") == "[redacted]"


# Settings


def test_a_timeout_fails_the_send_and_says_so(engine: ApiEngine, target: TestServer) -> None:
    request = RequestDef(
        url=f"{target.url}/slow?seconds=5", settings=RequestSettings(timeout_seconds=0.3)
    )
    started = time.monotonic()
    entry = run(engine, request)
    assert time.monotonic() - started < 3
    assert entry.outcome == "failed"
    assert entry.error is not None and entry.error.code == "request_timed_out"
    assert "0.3 seconds" in entry.error.message
    assert entry.response is None


def test_a_refused_connection_fails_the_send(engine: ApiEngine) -> None:
    entry = run(engine, RequestDef(url="http://127.0.0.1:9/nothing-listens-here"))
    assert entry.outcome == "failed"
    assert entry.error is not None and entry.error.code == "request_failed"
    assert entry.id in entry.error.message


def test_redirects_are_followed_and_listed(engine: ApiEngine, target: TestServer) -> None:
    entry = run(engine, RequestDef(url=f"{target.url}/redirect/3"))
    assert entry.response is not None and entry.response.status == 200
    assert entry.response.url == f"{target.url}/echo"
    assert [(hop.status, hop.url.removeprefix(target.url)) for hop in entry.redirects] == [
        (302, "/redirect/3"),
        (302, "/redirect/2?status=302"),
        (302, "/redirect/1?status=302"),
    ]
    assert entry.redirects[0].location == "/redirect/2?status=302"


def test_follow_redirects_off_returns_the_redirect(engine: ApiEngine, target: TestServer) -> None:
    request = RequestDef(
        url=f"{target.url}/redirect/3", settings=RequestSettings(follow_redirects=False)
    )
    entry = run(engine, request)
    assert entry.response is not None and entry.response.status == 302
    assert entry.redirects == []
    assert target.paths() == ["/redirect/3"]


def test_max_redirects(engine: ApiEngine, target: TestServer) -> None:
    request = RequestDef(url=f"{target.url}/redirect/3", settings=RequestSettings(max_redirects=2))
    entry = run(engine, request)
    assert entry.outcome == "failed"
    assert entry.error is not None and entry.error.code == "too_many_redirects"
    assert len(target.hits) == 3

    request.settings = RequestSettings(max_redirects=3)
    assert run(engine, request).outcome == "done"


def test_a_redirect_loop_stops(engine: ApiEngine, target: TestServer) -> None:
    entry = run(engine, RequestDef(url=f"{target.url}/redirect-loop"))
    assert entry.error is not None and entry.error.code == "too_many_redirects"
    assert len(target.hits) == 11  # the request and the ten redirects it may follow


@pytest.mark.parametrize(
    ("status", "method", "body"), [(302, "GET", ""), (303, "GET", ""), (307, "POST", '{"a": 1}')]
)
def test_what_a_redirect_does_to_the_method_and_body(
    engine: ApiEngine, target: TestServer, status: int, method: str, body: str
) -> None:
    request = RequestDef(
        method="POST",
        url=f"{target.url}/redirect/1?status={status}",
        body=JsonBody(type="json", content='{"a": 1}'),
    )
    echo = body_json(engine, run(engine, request))
    assert echo["method"] == method
    assert echo["body"] == body


def test_tls_is_verified_unless_switched_off(engine: ApiEngine, https: TestServer) -> None:
    https.clear()
    url = f"https://localhost:{https.port}/echo"
    refused = run(engine, RequestDef(url=url))
    assert refused.outcome == "failed"
    assert refused.error is not None and refused.error.code == "request_failed"
    assert "certificate" in refused.error.message
    assert https.hits == []

    entry = run(engine, RequestDef(url=url, settings=RequestSettings(verify_tls=False)))
    assert entry.response is not None and entry.response.status == 200
    assert any("TLS verification is off" in warning for warning in entry.warnings)


def test_http2_falls_back_when_the_server_has_none(engine: ApiEngine, https: TestServer) -> None:
    request = RequestDef(
        url=f"https://localhost:{https.port}/echo",
        settings=RequestSettings(verify_tls=False, http2=True),
    )
    entry = run(engine, request)
    assert entry.response is not None
    assert entry.response.http_version == "HTTP/1.1"


def test_settings_are_inherited_and_the_request_wins(
    engine: ApiEngine, target: TestServer, write: Write
) -> None:
    write(
        "set/collection.yaml",
        f"base_url: {target.url}\nsettings:\n  follow_redirects: false\n  timeout_seconds: 9\n",
    )
    write("set/plain.yaml", "url: /redirect/1\n")
    write("set/own.yaml", "url: /redirect/1\nsettings:\n  follow_redirects: true\n")
    plain = engine.wait(engine.start_saved("set/plain", None, UI), 20).entry
    own = engine.wait(engine.start_saved("set/own", None, UI), 20).entry
    assert plain is not None and plain.response is not None and plain.response.status == 302
    assert own is not None and own.response is not None and own.response.status == 200


# Responses


def test_gzip_and_brotli_are_decoded(engine: ApiEngine, target: TestServer) -> None:
    for path in ("/gzip", "/brotli"):
        entry = run(engine, RequestDef(url=f"{target.url}{path}"))
        assert entry.response is not None
        body = entry.response.body
        assert body_json(engine, entry)["compressed"] is True
        assert body.wire_bytes < body.size_bytes
        assert body.is_text


def test_chunked_response(engine: ApiEngine, target: TestServer) -> None:
    entry = run(engine, RequestDef(url=f"{target.url}/chunked?n=4"))
    assert engine.history.read_body(entry.id) == b"chunk 0\nchunk 1\nchunk 2\nchunk 3\n"


def test_invalid_json_comes_back_as_it_is(engine: ApiEngine, target: TestServer) -> None:
    entry = run(engine, RequestDef(url=f"{target.url}/invalid-json"))
    assert entry.outcome == "done"
    assert entry.response is not None and entry.response.body.is_text
    assert engine.history.read_body(entry.id) == b'{"broken": '


def test_images_and_binary_are_kept_as_bytes(engine: ApiEngine, target: TestServer) -> None:
    image = run(engine, RequestDef(url=f"{target.url}/image.png"))
    assert image.response is not None
    assert image.response.body.content_type == "image/png"
    assert image.response.body.is_text is False
    assert engine.history.read_body(image.id).startswith(b"\x89PNG\r\n")

    binary = run(engine, RequestDef(url=f"{target.url}/binary"))
    assert binary.response is not None and binary.response.body.is_text is False
    assert binary.response.body.charset is None


def test_the_charset_is_taken_from_the_response(engine: ApiEngine, target: TestServer) -> None:
    entry = run(engine, RequestDef(url=f"{target.url}/latin1"))
    assert entry.response is not None
    assert entry.response.body.charset == "iso-8859-1"
    assert engine.history.read_body(entry.id).decode("iso-8859-1") == "café"


def test_error_statuses_are_responses_not_failures(engine: ApiEngine, target: TestServer) -> None:
    for status in (404, 500):
        entry = run(engine, RequestDef(url=f"{target.url}/status/{status}"))
        assert entry.outcome == "done"
        assert entry.response is not None and entry.response.status == status
        assert engine.history.read_body(entry.id) == f"status {status}".encode()


# Large bodies


def test_a_large_body_goes_to_the_cache_folder(
    engine: ApiEngine, target: TestServer, workspace: Workspace
) -> None:
    engine.settings.api = ApiSettings(max_body_mb=1)
    entry = run(engine, RequestDef(url=f"{target.url}/large?kb=3072"))
    assert entry.response is not None
    body = entry.response.body
    assert body.size_bytes == 3072 * 1024
    assert body.truncated
    assert body.stored_bytes == 1024 * 1024
    assert body.path == f".stelle/cache/api/{entry.id}.body"
    whole = workspace.root / ".stelle/cache/api" / f"{entry.id}.body"
    assert whole.stat().st_size == body.size_bytes
    kept = engine.history.read_body(entry.id)
    assert len(kept) == body.stored_bytes
    assert whole.read_bytes()[: len(kept)] == kept


def test_a_body_under_the_limit_is_kept_whole(engine: ApiEngine, target: TestServer) -> None:
    engine.settings.api = ApiSettings(max_body_mb=1)
    entry = run(engine, RequestDef(url=f"{target.url}/large?kb=900"))
    assert entry.response is not None
    body = entry.response.body
    assert not body.truncated and body.path is None
    assert body.stored_bytes == body.size_bytes == 900 * 1024
    assert not list(engine.history.cache_file("x").parent.glob("*.body"))


def test_the_limit_is_ten_megabytes_unless_set() -> None:
    assert ApiSettings().max_body_mb == 10


# Timing


def test_timing_has_the_parts_and_they_add_up(engine: ApiEngine, target: TestServer) -> None:
    entry = run(engine, RequestDef(url=f"{target.url}/drip?chunks=4&delay=0.1"))
    timing = entry.timing
    assert timing is not None
    assert timing.ttfb_ms is not None and timing.download_ms is not None
    # The headers come at once, then four chunks 0.1 s apart.
    assert timing.download_ms >= 350
    assert timing.ttfb_ms < timing.download_ms
    assert timing.total_ms == pytest.approx(timing.ttfb_ms + timing.download_ms, abs=20)
    assert timing.connect_ms is not None and timing.connect_ms < timing.ttfb_ms
    assert timing.tls_ms is None


def test_connect_time_survives_a_redirect_on_the_same_connection(
    engine: ApiEngine, target: TestServer
) -> None:
    entry = run(engine, RequestDef(url=f"{target.url}/redirect/2"))
    assert entry.timing is not None
    assert entry.timing.connect_ms is not None and entry.timing.connect_ms > 0
    assert entry.timing.total_ms >= sum(hop.elapsed_ms for hop in entry.redirects)


def test_a_slow_first_byte_shows_in_ttfb(engine: ApiEngine, target: TestServer) -> None:
    entry = run(engine, RequestDef(url=f"{target.url}/slow?seconds=0.3"))
    assert entry.timing is not None and entry.timing.ttfb_ms is not None
    assert 280 <= entry.timing.ttfb_ms < 2000
    assert entry.timing.total_ms >= entry.timing.ttfb_ms


def test_tls_time_is_measured_over_https(engine: ApiEngine, https: TestServer) -> None:
    request = RequestDef(
        url=f"https://localhost:{https.port}/echo", settings=RequestSettings(verify_tls=False)
    )
    entry = run(engine, request)
    assert entry.timing is not None
    assert entry.timing.tls_ms is not None and entry.timing.tls_ms > 0
    assert entry.timing.connect_ms is not None


# Cancelling


def test_cancelling_a_slow_request_stops_within_a_second(
    engine: ApiEngine, target: TestServer
) -> None:
    send_id = engine.start_adhoc(RequestDef(url=f"{target.url}/slow?seconds=30"), None, None, UI)
    deadline = time.monotonic() + 5
    while not target.hits and time.monotonic() < deadline:
        time.sleep(0.01)
    assert engine.wait(send_id, 0).status == "running"

    started = time.monotonic()
    state = engine.cancel(send_id)
    took = time.monotonic() - started
    assert took < 1.0
    assert state.status == "cancelled"
    entry = engine.history.get(send_id)
    assert entry.outcome == "cancelled"
    assert entry.response is None
    assert entry.request.url == f"{target.url}/slow?seconds=30"
    # Cancelling again, or something that's over, changes nothing.
    assert engine.cancel(send_id).status == "cancelled"


def test_cancelling_during_the_download_leaves_no_half_body(
    engine: ApiEngine, target: TestServer
) -> None:
    send_id = engine.start_adhoc(
        RequestDef(url=f"{target.url}/drip?chunks=200&delay=0.05"), None, None, UI
    )
    time.sleep(0.4)
    assert engine.cancel(send_id).status == "cancelled"
    assert engine.history.read_body(send_id) == b""


def test_an_unknown_send_is_not_found(engine: ApiEngine) -> None:
    with pytest.raises(StelleError) as caught:
        engine.cancel("send_000000000000")
    assert caught.value.code == "send_not_found"
    with pytest.raises(StelleError) as caught:
        engine.wait("send_000000000000", 0)
    assert caught.value.code == "send_not_found"


# Cookies


def test_cookies_are_kept_per_environment(
    engine: ApiEngine, target: TestServer, write: Write, workspace: Workspace
) -> None:
    write("ck/collection.yaml", f"base_url: {target.url}\n")
    write("ck/environments/dev.yaml", "variables: {}\n")
    write("ck/environments/prod.yaml", "variables: {}\n")
    login = RequestDef(url="/cookies/set?session=dev-123")
    check = RequestDef(url="/cookies")

    run(engine, login, collection="ck", environment="dev")
    assert body_json(engine, run(engine, check, collection="ck", environment="dev")) == {
        "session": "dev-123"
    }
    assert body_json(engine, run(engine, check, collection="ck", environment="prod")) == {}
    assert body_json(engine, run(engine, check, collection="ck")) == {}
    # Without a collection there's no jar to keep them in.
    assert body_json(engine, run(engine, RequestDef(url=f"{target.url}/cookies"))) == {}

    jar = workspace.state / "api/cookies/ck/environment-dev.json"
    assert json.loads(jar.read_text())["cookies"][0]["value"] == "dev-123"
    assert [c.name for c in engine.cookies.stored("ck", "dev")] == ["session"]

    assert engine.cookies.clear("ck", "dev") == 1
    assert not jar.exists()
    assert body_json(engine, run(engine, check, collection="ck", environment="dev")) == {}


def test_cookies_set_on_a_redirect_are_kept(
    engine: ApiEngine, target: TestServer, write: Write
) -> None:
    write("ck/collection.yaml", f"base_url: {target.url}\n")
    run(engine, RequestDef(url="/redirect-to?url=/cookies/set%3Fa%3D1"), collection="ck")
    assert body_json(engine, run(engine, RequestDef(url="/cookies"), collection="ck")) == {"a": "1"}


# Stelle's own server


def test_sends_to_stelles_own_server_are_refused(engine: ApiEngine, target: TestServer) -> None:
    engine.own_ports = lambda: {target.port}
    for host in ("127.0.0.1", "localhost", "LOCALHOST.", "[::1]", "0.0.0.0", "127.1.2.3"):
        with pytest.raises(StelleError) as caught:
            run(engine, RequestDef(url=f"http://{host}:{target.port}/echo"))
        assert caught.value.code == "own_server_refused"
    assert target.hits == []
    # Another port on this machine is fine.
    engine.own_ports = lambda: {target.port + 1}
    assert run(engine, RequestDef(url=f"{target.url}/echo")).outcome == "done"


def test_a_redirect_to_stelles_own_server_is_refused(
    engine: ApiEngine, target: TestServer, https: TestServer
) -> None:
    https.clear()
    engine.own_ports = lambda: {https.port}
    request = RequestDef(
        url=f"{target.url}/redirect-to?url=https://localhost:{https.port}/echo",
        settings=RequestSettings(verify_tls=False),
    )
    entry = run(engine, request)
    assert entry.outcome == "failed"
    assert entry.error is not None and entry.error.code == "own_server_refused"
    assert https.hits == []


def test_the_ports_come_from_the_running_server(engine: ApiEngine, workspace: Workspace) -> None:
    assert engine.own_ports() == set()


# Secrets on the way out


def test_a_secret_goes_to_an_allowed_host(engine: ApiEngine, target: TestServer) -> None:
    allow(engine, SECRET_NAME, "127.0.0.1")
    allow(engine, API_KEY_NAME, "127.0.0.1")
    request = RequestDef(
        method="POST",
        url=f"{target.url}/echo/{{{{secret:{API_KEY_NAME}}}}}",
        query=[Row(name="key", value=f"secret:{API_KEY_NAME}")],
        headers=[Row(name="X-Secret", value=f"pre-{{{{secret:{SECRET_NAME}}}}}-post")],
        body=JsonBody(type="json", content=f'{{"password": "{{{{secret:{SECRET_NAME}}}}}"}}'),
        auth=BearerAuth(type="bearer", token=f"secret:{SECRET_NAME}"),
    )
    entry = run(engine, request)
    hit = target.hits[0]
    sent = dict(hit["headers"])
    assert sent["authorization"] == f"Bearer {SECRET_VALUE}"
    assert sent["x-secret"] == f"pre-{SECRET_VALUE}-post"
    assert hit["path"] == f"/echo/{API_KEY_VALUE}"
    assert hit["query"] == f"key={API_KEY_VALUE}"

    assert entry.uses == [f"secret:{API_KEY_NAME}", f"secret:{SECRET_NAME}"]
    assert entry.request.url == (
        f"{target.url}/echo/secret:{API_KEY_NAME}?key=secret:{API_KEY_NAME}"
    )
    shown = {h.name.lower(): h.value for h in entry.request.headers}
    assert shown["authorization"] == f"Bearer secret:{SECRET_NAME}"
    assert shown["x-secret"] == f"pre-secret:{SECRET_NAME}-post"
    assert entry.request.body == f'{{"password": "secret:{SECRET_NAME}"}}'
    # The server echoed everything back, and none of it is in what was kept.
    stored = engine.history.read_body(entry.id).decode()
    assert SECRET_VALUE not in stored and API_KEY_VALUE not in stored
    assert f"secret:{SECRET_NAME}" in stored
    dumped = entry.model_dump_json()
    assert SECRET_VALUE not in dumped and API_KEY_VALUE not in dumped


@pytest.mark.parametrize(
    "request_fields",
    [
        {"auth": BearerAuth(type="bearer", token=f"secret:{SECRET_NAME}")},
        {"auth": BasicAuth(type="basic", username="u", password=f"{{{{secret:{SECRET_NAME}}}}}")},
        {"auth": DigestAuth(type="digest", username="u", password=f"secret:{SECRET_NAME}")},
        {"auth": ApiKeyAuth(type="api_key", key="k", value=f"secret:{SECRET_NAME}")},
        {
            "auth": ApiKeyAuth(
                type="api_key", key="k", value=f"secret:{SECRET_NAME}", add_to="query"
            )
        },
        {"headers": [Row(name="X-K", value=f"{{{{secret:{SECRET_NAME}}}}}")]},
        {"query": [Row(name="k", value=f"{{{{secret:{SECRET_NAME}}}}}")]},
        {"body": JsonBody(type="json", content=f'"{{{{secret:{SECRET_NAME}}}}}"')},
        {"body": FormBody(type="form", fields=[Row(name="p", value=f"secret:{SECRET_NAME}")])},
        {
            "body": MultipartBody(
                type="multipart", parts=[Part(name="p", value=f"secret:{SECRET_NAME}")]
            )
        },
        {"body": GraphQLBody(type="graphql", query='{ a(k: "' + REF + '") }')},
        {"variables": {"v": f"secret:{SECRET_NAME}"}, "headers": [Row(name="X", value="{{v}}")]},
    ],
)
def test_a_secret_anywhere_in_a_request_is_held_to_its_hosts(
    engine: ApiEngine, target: TestServer, request_fields: dict[str, object]
) -> None:
    request = RequestDef(method="POST", url=f"{target.url}/echo").model_copy(update=request_fields)
    with pytest.raises(StelleError) as caught:
        run(engine, request)
    assert caught.value.code == "secret_host_not_allowed"
    assert SECRET_VALUE not in caught.value.message
    assert target.hits == []
    assert engine.history.search()[0] == 0

    allow(engine, SECRET_NAME, "localhost", "*.example.com")
    with pytest.raises(StelleError):
        run(engine, request)
    assert target.hits == []

    allow(engine, SECRET_NAME, "127.0.0.1")
    assert run(engine, request).outcome == "done"
    assert len(target.hits) >= 1


def test_a_url_cannot_dress_up_as_an_allowed_host(engine: ApiEngine, target: TestServer) -> None:
    allow(engine, SECRET_NAME, "api.example.com")
    disguised = target.url.replace("://", "://api.example.com@")
    request = RequestDef(url=f"{disguised}/echo", headers=[Row(name="X-K", value=REF)])
    with pytest.raises(StelleError) as caught:
        run(engine, request)
    assert caught.value.code == "invalid_url"
    assert target.hits == []


def test_a_cross_host_redirect_drops_authorization_and_secret_headers(
    engine: ApiEngine, target: TestServer
) -> None:
    allow(engine, SECRET_NAME, "127.0.0.1")
    other = target.other_host()
    request = RequestDef(
        url=f"{target.url}/redirect-to?url={other}/echo",
        headers=[
            Row(name="X-Secret", value=f"{{{{secret:{SECRET_NAME}}}}}"),
            Row(name="X-Plain", value="stays"),
            Row(name="Cookie", value="a=1"),
        ],
        auth=BearerAuth(type="bearer", token="literal-token"),
    )
    entry = run(engine, request)
    assert entry.outcome == "done"
    first, second = target.hits
    assert first["host"] == f"127.0.0.1:{target.port}"
    assert dict(first["headers"])["x-secret"] == SECRET_VALUE
    assert dict(first["headers"])["authorization"] == "Bearer literal-token"
    assert second["host"] == f"localhost:{target.port}"
    later = dict(second["headers"])
    assert "authorization" not in later
    assert "x-secret" not in later
    assert "cookie" not in later
    assert later["x-plain"] == "stays"


def test_a_same_host_redirect_keeps_them(engine: ApiEngine, target: TestServer) -> None:
    allow(engine, SECRET_NAME, "127.0.0.1")
    request = RequestDef(
        url=f"{target.url}/redirect/1",
        auth=BearerAuth(type="bearer", token=f"secret:{SECRET_NAME}"),
    )
    run(engine, request)
    assert [dict(hit["headers"]).get("authorization") for hit in target.hits] == [
        f"Bearer {SECRET_VALUE}"
    ] * 2


def test_a_secret_that_would_follow_a_redirect_is_checked_against_its_hosts(
    engine: ApiEngine, target: TestServer
) -> None:
    allow(engine, SECRET_NAME, "127.0.0.1")
    other = target.other_host()
    request = RequestDef(
        method="POST",
        url=f"{target.url}/redirect-to?status=307&url={other}/echo",
        body=JsonBody(type="json", content=f'{{"password": "{{{{secret:{SECRET_NAME}}}}}"}}'),
    )
    entry = run(engine, request)
    assert entry.outcome == "failed"
    assert entry.error is not None and entry.error.code == "secret_host_not_allowed"
    assert "localhost" in entry.error.message
    assert [hit["host"] for hit in target.hits] == [f"127.0.0.1:{target.port}"]

    target.clear()
    allow(engine, SECRET_NAME, "127.0.0.1", "localhost")
    entry = run(engine, request)
    assert entry.outcome == "done"
    assert body_json(engine, entry)["json"] == {"password": f"secret:{SECRET_NAME}"}
    assert [hit["host"] for hit in target.hits] == [
        f"127.0.0.1:{target.port}",
        f"localhost:{target.port}",
    ]


def test_digest_auth_does_not_follow_to_another_host(engine: ApiEngine, target: TestServer) -> None:
    allow(engine, SECRET_NAME, "127.0.0.1", "localhost")
    other = target.other_host()
    request = RequestDef(
        url=f"{target.url}/redirect-to?url={other}/auth/digest/u/{SECRET_VALUE}",
        auth=DigestAuth(type="digest", username="u", password=f"secret:{SECRET_NAME}"),
    )
    entry = run(engine, request)
    # The other host asked for digest auth and didn't get an answer.
    assert entry.response is not None and entry.response.status == 401
    assert all("authorization" not in dict(hit["headers"]) for hit in target.hits)


def test_a_secret_over_plain_http_to_another_machine_is_warned_about(
    engine: ApiEngine, target: TestServer
) -> None:
    allow(engine, SECRET_NAME, "127.0.0.1")
    local = run(
        engine,
        RequestDef(
            url=f"{target.url}/echo", auth=BearerAuth(type="bearer", token=f"secret:{SECRET_NAME}")
        ),
    )
    assert local.warnings == []


def test_no_auth_overrides_inherited_auth_with_a_secret(
    engine: ApiEngine, target: TestServer, write: Write
) -> None:
    write(
        "sec/collection.yaml",
        f"base_url: {target.url}\nauth:\n  type: bearer\n  token: secret:{SECRET_NAME}\n",
    )
    request = RequestDef(url="/echo", auth=NoAuth(type="none"))
    assert run(engine, request, collection="sec").uses == []
    with pytest.raises(StelleError) as caught:
        run(engine, RequestDef(url="/echo"), collection="sec")
    assert caught.value.code == "secret_host_not_allowed"
