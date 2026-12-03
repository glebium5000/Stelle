"""Importing one curl command, in bash or Windows cmd quoting."""

import pytest

from stelle.api.importers.curl import import_curl, split
from stelle.api.models import (
    BasicAuth,
    BearerAuth,
    BinaryBody,
    DigestAuth,
    FormBody,
    JsonBody,
    MultipartBody,
    NoAuth,
    RequestDef,
    TextBody,
)
from stelle.core.dispatcher import Dispatcher
from stelle.core.errors import StelleError
from stelle.core.workspace import Workspace
from tests.api.importing import CREDENTIALS, credentials, do_import, files, fixture, load, skipped


def one(command: str) -> RequestDef:
    return import_curl(command, None).requests()[0].request


def notes(command: str) -> list[str]:
    return [s.what for s in import_curl(command, None).skipped]


@pytest.mark.parametrize(
    ("command", "words"),
    [
        ("curl 'a b' \"c d\" e\\ f", ["curl", "a b", "c d", "e f"]),
        ('curl "say \\"hi\\" \\$HOME"', ["curl", 'say "hi" $HOME']),
        ("curl $'tab\\there\\x41'", ["curl", "tab\there\x41"]),
        ("curl 'it'\\''s'", ["curl", "it's"]),
        ("curl a \\\n  b # a comment", ["curl", "a", "b"]),
        # cmd: a caret escapes outside double quotes and is kept inside them.
        ('curl "https://x.test/" ^\n  -d a=1^&b=2', ["curl", "https://x.test/", "-d", "a=1&b=2"]),
        ('curl "https://x.test/" -H "A: b ^& c"', ["curl", "https://x.test/", "-H", "A: b ^& c"]),
        ('curl ^"https://x.test/?a=1^&b=2^"', ["curl", "https://x.test/?a=1&b=2"]),
        ('curl.exe "x" -d "{\\"a\\":1}"', ["curl.exe", "x", "-d", '{"a":1}']),
    ],
)
def test_split_reads_bash_and_cmd_quoting(command: str, words: list[str]) -> None:
    assert split(command)[0] == words


def test_split_stops_at_a_pipe_and_reports_the_rest() -> None:
    words, rest = split("curl https://x.test | jq .")
    assert words == ["curl", "https://x.test"]
    assert rest


def test_method_url_and_query() -> None:
    request = one("curl -X PATCH 'example.test/items?id=4&tag=a%20b'")
    assert request.method == "PATCH"
    assert request.url == "http://example.test/items"
    assert [(r.name, r.value) for r in request.query] == [("id", "4"), ("tag", "a b")]


def test_data_makes_a_post_and_picks_the_body_type() -> None:
    form = one("curl https://x.test -d a=1 -d b=2")
    assert form.method == "POST"
    assert isinstance(form.body, FormBody)
    assert [(r.name, r.value) for r in form.body.fields] == [("a", "1"), ("b", "2")]

    json_body = one(
        "curl https://x.test -H 'Content-Type: application/json' --data-raw '{\"a\":1}'"
    )
    assert isinstance(json_body.body, JsonBody)
    assert json_body.body.content == '{"a":1}'
    assert json_body.headers == []

    text = one("curl https://x.test -H 'Content-Type: text/csv' --data-binary 'a,b'")
    assert isinstance(text.body, TextBody)
    assert text.body.content_type == "text/csv"

    upload = one("curl https://x.test --data-binary @dump.bin -H 'Content-Type: image/png'")
    assert isinstance(upload.body, BinaryBody)
    assert (upload.body.file, upload.body.content_type) == ("dump.bin", "image/png")

    encoded = one("curl https://x.test --data-urlencode 'q=a&b' --data-urlencode 'n=1 2'")
    assert isinstance(encoded.body, FormBody)
    assert [(r.name, r.value) for r in encoded.body.fields] == [("q", "a&b"), ("n", "1 2")]
    # Content without a name is sent as it is, so the body stays text.
    bare = one("curl https://x.test --data-urlencode 'a b'")
    assert isinstance(bare.body, TextBody)
    assert bare.body.content == "a%20b"


def test_get_with_data_puts_it_in_the_query() -> None:
    request = one("curl -G https://x.test/find -d q=tea")
    assert request.method == "GET"
    assert [(r.name, r.value) for r in request.query] == [("q", "tea")]


def test_multipart_fields_and_files() -> None:
    request = one("curl https://x.test -F name=Ann -F 'cv=@docs/cv.pdf;type=application/pdf'")
    assert isinstance(request.body, MultipartBody)
    assert request.body.parts[0].value == "Ann"
    assert request.body.parts[1].file == "docs/cv.pdf"
    assert request.body.parts[1].content_type == "application/pdf"


def test_auth_options() -> None:
    assert one("curl -u ann:pw https://x.test").auth == BasicAuth(
        type="basic", username="ann", password="pw"
    )
    assert isinstance(one("curl --digest -u ann:pw https://x.test").auth, DigestAuth)
    bearer = one("curl -H 'Authorization: Bearer abc' https://x.test")
    assert bearer.auth == BearerAuth(type="bearer", token="abc")
    assert bearer.headers == []
    basic = one("curl -H 'Authorization: Basic YW5uOnB3' https://x.test")
    assert basic.auth == BasicAuth(type="basic", username="ann", password="pw")
    assert one("curl https://x.test").auth == NoAuth(type="none")


def test_settings_options() -> None:
    plain = one("curl https://x.test")
    assert plain.settings.follow_redirects is False
    following = one("curl -L --max-redirs 4 -k --http2 -m 7 --compressed https://x.test")
    assert following.settings.follow_redirects is None
    assert following.settings.max_redirects == 4
    assert following.settings.verify_tls is False
    assert following.settings.http2 is True
    assert following.settings.timeout_seconds == 7


def test_cookies_and_head() -> None:
    request = one("curl -I -b 'a=1; b=2' https://x.test")
    assert request.method == "HEAD"
    assert [(r.name, r.value) for r in request.headers] == [("Cookie", "a=1; b=2")]


def test_unknown_and_unsupported_options_are_reported() -> None:
    assert notes("curl --frobnicate 3 https://x.test") == [
        "the option --frobnicate and the value after it"
    ]
    assert notes("curl --frobnicate https://x.test") == ["the option --frobnicate"]
    assert "the option --cert" in notes("curl --cert me.pem https://x.test")


def test_a_command_without_a_url_is_refused() -> None:
    with pytest.raises(StelleError) as caught:
        import_curl("curl -H 'A: b'", None)
    assert caught.value.code == "import_failed"


def test_not_a_curl_command_is_refused() -> None:
    with pytest.raises(StelleError) as caught:
        import_curl("wget https://x.test", None)
    assert caught.value.code == "import_failed"


def test_bash_fixture(dispatcher: Dispatcher, workspace: Workspace) -> None:
    report = do_import(dispatcher, {"path": fixture("curl-bash.sh")})
    assert report["format"] == "curl"
    assert report["requests"] == ["files-example-test/put-api-v3-uploads"]
    request = load(workspace, "files-example-test/put-api-v3-uploads.yaml")
    assert request["method"] == "PUT"
    assert request["body"]["parts"][1] == {
        "name": "file",
        "file": "reports/q3.pdf",
        "content_type": "application/pdf",
    }
    assert request["auth"]["password"] == "{{secret:files_example_test_password}}"
    assert {"name": "Cookie", "value": "{{secret:files_example_test_cookie}}"} in request["headers"]
    assert request["settings"]["max_redirects"] == 3
    assert request["settings"]["verify_tls"] is False
    assert skipped(report) == [("the command", "the option --proxy-anyauth")]


def test_cmd_fixture(dispatcher: Dispatcher, workspace: Workspace) -> None:
    report = do_import(dispatcher, {"path": fixture("curl-cmd.txt")})
    request = load(workspace, "orders-example-test/post-api-orders.yaml")
    assert request["body"] == {
        "type": "json",
        "content": '{"sku":"BK-1001","qty":2,"note":"gift & wrap"}',
    }
    assert request["auth"] == {"type": "bearer", "token": "{{secret:orders_example_test_token}}"}
    assert list(credentials(report)) == ["orders_example_test_token"]


def test_urlencode_fixture(dispatcher: Dispatcher, workspace: Workspace) -> None:
    report = do_import(dispatcher, {"path": fixture("curl-urlencode.sh")})
    request = load(workspace, "search-example-test/post-find.yaml")
    assert request["body"]["fields"] == [
        {"name": "q", "value": "tea & cake"},
        {"name": "api_key", "value": "{{secret:search_example_test_api_key}}"},
        {"name": "lang", "value": "en"},
    ]
    assert set(credentials(report)) == {
        "search_example_test_api_key",
        "search_example_test_x_api_key",
    }
    text = "\n".join(files(workspace).values())
    for value in CREDENTIALS:
        assert value not in text


def test_a_command_goes_into_an_existing_collection(
    dispatcher: Dispatcher, workspace: Workspace, collection: str
) -> None:
    report = do_import(dispatcher, {"curl": "curl https://x.test/ping", "into": collection})
    assert report["new_collection"] is False
    assert report["requests"] == ["demo/get-ping"]
    again = do_import(dispatcher, {"curl": "curl https://x.test/ping", "into": collection})
    assert again["requests"] == []
    assert skipped(again) == [("demo/get-ping", "the request GET /ping")]
    assert (workspace.collections / "demo/collection.yaml").read_text().startswith("name: Demo")


def test_notes_never_quote_values() -> None:
    draft = import_curl(
        "curl https://x.test/a https://x.test/b?key=tok-Zz9 -H 'tok-Zz9' -F 'tok-Zz9' "
        "--frob=tok-Zz9",
        None,
    )
    text = " ".join(f"{s.where} {s.what} {s.reason}" for s in draft.skipped)
    assert "tok-Zz9" not in text
    assert sorted(s.what for s in draft.skipped) == [
        "1 more address after the first",
        "a form part with no =",
        "a header with no colon",
        "the option --frob",
    ]
