"""Credentials written out in request files: found by where they sit, hidden from MCP
clients, kept when a save sends `[redacted]` back, and moved into the secret store."""

import json
from typing import Any

import pytest
from typer.testing import CliRunner

from stelle.api import literals
from stelle.api.engine import ApiEngine
from stelle.api.models import RequestDef
from stelle.api.move import move_to_secret_store
from stelle.api.schema import ReadRequestOut
from stelle.cli import api as api_cli
from stelle.cli import app
from stelle.core.audit import AuditFilter, AuditLog
from stelle.core.dispatcher import Completed, Dispatcher, Pending
from stelle.core.errors import StelleError
from stelle.core.secrets import EnvStore, Secrets
from stelle.core.workspace import Workspace
from tests.api.conftest import Write, run
from tests.api.server import TestServer

MCP = "mcp:test"

WRITTEN_OUT = """\
id: req_bbbbbbbbbbbb
name: Written out
url: /echo?api_key=url-key-Lm2Pq8&page=2
headers:
  - name: Authorization
    value: Bearer header-token-Vx7Qz3
  - name: X-Trace
    value: plain
query:
  - name: access_token
    value: query-token-Hd4Ks9
auth:
  type: api_key
  key: X-Api-Key
  value: apikey-value-Rt5Wn1
  add_to: header
variables:
  password: var-pass-Yb6Jc2
  greeting: hello
"""
VALUES = [
    "url-key-Lm2Pq8",
    "header-token-Vx7Qz3",
    "query-token-Hd4Ks9",
    "apikey-value-Rt5Wn1",
    "var-pass-Yb6Jc2",
]


def _request(data: dict[str, Any]) -> RequestDef:
    return RequestDef.model_validate({"url": "https://api.example.com/", **data})


@pytest.mark.parametrize(
    ("data", "field"),
    [
        ({"auth": {"type": "bearer", "token": "t-123"}}, "auth.token"),
        ({"auth": {"type": "basic", "username": "u", "password": "p-123"}}, "auth.password"),
        ({"auth": {"type": "digest", "username": "u", "password": "p-123"}}, "auth.password"),
        ({"auth": {"type": "api_key", "key": "k", "value": "v-123"}}, "auth.value"),
        (
            {
                "auth": {
                    "type": "oauth2",
                    "token_url": "https://id.example.com/token",
                    "client_id": "me",
                    "client_secret": "cs-123",
                }
            },
            "auth.client_secret",
        ),
        (
            {
                "auth": {
                    "type": "aws_sigv4",
                    "access_key": "{{secret:k}}",
                    "secret_key": "sk-123",
                    "region": "eu-west-2",
                    "service": "s3",
                }
            },
            "auth.secret_key",
        ),
        ({"headers": [{"name": "Cookie", "value": "sid=abc"}]}, "headers[0]"),
        ({"headers": [{"name": "X-Api-Key", "value": "abc"}]}, "headers[0]"),
        ({"query": [{"name": "token", "value": "abc"}]}, "query[0]"),
        ({"url": "https://api.example.com/?x=1&client_secret=abc"}, "url.client_secret"),
        (
            {"body": {"type": "form", "fields": [{"name": "password", "value": "abc"}]}},
            "body.fields[0]",
        ),
        (
            {"body": {"type": "multipart", "parts": [{"name": "api_key", "value": "abc"}]}},
            "body.parts[0]",
        ),
        ({"variables": {"secret": "abc"}}, "variables.secret"),
    ],
)
def test_each_place_a_credential_goes(data: dict[str, Any], field: str) -> None:
    request = _request(data)
    assert [item.field for item in literals.find(request)] == [field]
    hidden = literals.hidden(request)
    assert literals.find(hidden) == literals.find(request)
    assert "123" not in hidden.model_dump_json() or field == "auth.client_secret"
    assert literals.read_field(hidden, field) == "[redacted]"


@pytest.mark.parametrize(
    "value",
    [
        "{{token}}",
        "{{secret:token}}",
        " {{ secret:token }} ",
        "Bearer {{token}}",
        "{{a}}.{{b}}",
        "",
    ],
)
def test_references_and_templates_are_not_credentials(value: str) -> None:
    request = _request(
        {
            "auth": {"type": "bearer", "token": value},
            "headers": [{"name": "Authorization", "value": value}],
            "variables": {"password": value},
        }
    )
    assert literals.find(request) == []


def test_a_scheme_word_alone_is_not_a_credential() -> None:
    request = _request({"headers": [{"name": "Authorization", "value": "Bearer "}]})
    assert literals.find(request) == []


def test_names_that_dont_carry_credentials_are_left_alone() -> None:
    request = _request(
        {
            "headers": [{"name": "X-Trace", "value": "abc"}],
            "query": [{"name": "page", "value": "2"}],
            "variables": {"greeting": "hello"},
        }
    )
    assert literals.find(request) == []


# Reading and saving from MCP


def test_mcp_reads_references_as_written_and_never_a_literal(
    dispatcher: Dispatcher, collection: str, write: Write
) -> None:
    write("demo/written.yaml", WRITTEN_OUT)
    write(
        "demo/refs.yaml",
        """
        url: /echo?api_key={{key}}
        headers:
          - name: Authorization
            value: Bearer {{secret:db_pass}}
        auth:
          type: api_key
          key: X-Api-Key
          value: "{{secret:api_key}}"
        variables:
          password: "{{secret:db_pass}}"
          key: "{{other}}"
          other: x
        """,
    )
    refs = dispatcher.call("api_read_request", {"request": "demo/refs"}, MCP)
    assert isinstance(refs, Completed)
    out = ReadRequestOut.model_validate(refs.output)
    assert out.written_out == []
    assert out.request.url == "/echo?api_key={{key}}"
    assert out.request.headers[0].value == "Bearer {{secret:db_pass}}"
    assert out.request.auth.model_dump()["value"] == "{{secret:api_key}}"
    assert out.request.variables["password"] == "{{secret:db_pass}}"

    for actor in ("ui", "cli", MCP):
        result = dispatcher.call("api_read_request", {"request": "demo/written"}, actor)
        assert isinstance(result, Completed)
        read = ReadRequestOut.model_validate(result.output)
        assert [item.field for item in read.written_out] == [
            "auth.value",
            "url.api_key",
            "headers[0]",
            "query[0]",
            "variables.password",
        ]
        if actor == MCP:
            text = json.dumps(result.output)
            assert not [v for v in VALUES if v in text]
            assert read.request.headers[0].value == "[redacted]"
            assert read.request.headers[1].value == "plain"
            assert read.request.url == "/echo?api_key=[redacted]&page=2"
            assert read.request.variables["greeting"] == "hello"


def test_an_mcp_save_keeps_hidden_values_and_its_diff_shows_none(
    dispatcher: Dispatcher, collection: str, write: Write, workspace: Workspace
) -> None:
    file = write("demo/written.yaml", WRITTEN_OUT)
    read = dispatcher.call("api_read_request", {"request": "demo/written"}, MCP)
    assert isinstance(read, Completed)
    definition = ReadRequestOut.model_validate(read.output).request.definition()
    changed = definition.model_copy(update={"name": "Renamed"}).model_dump(mode="json")

    diff = dispatcher.call(
        "api_request_diff", {"request": "demo/written", "definition": changed}, MCP
    )
    assert isinstance(diff, Completed)
    assert "+name: Renamed" in str(diff.output["diff"])
    assert not [v for v in VALUES if v in json.dumps(diff.output)]

    pending = dispatcher.call(
        "api_save_request", {"request": "demo/written", "definition": changed}, MCP
    )
    assert isinstance(pending, Pending)
    approval = dispatcher.approve(pending.approval_id, "ui")
    assert approval.error is None, approval.error
    assert not [v for v in VALUES if v in json.dumps(approval.model_dump(mode="json"))]
    assert file.read_text() == WRITTEN_OUT.replace("name: Written out", "name: Renamed")


def test_an_mcp_save_cant_invent_a_hidden_value(
    dispatcher: Dispatcher, collection: str, write: Write
) -> None:
    definition = {
        "url": "/echo?token=[redacted]",
        "headers": [{"name": "Authorization", "value": "[redacted]"}],
    }
    dispatcher.allowances.grant("write", "ui")
    for request in ("demo/new-one", "demo/echo"):
        with pytest.raises(StelleError) as caught:
            dispatcher.call("api_save_request", {"request": request, "definition": definition}, MCP)
        assert caught.value.code == "invalid_arguments"


def test_a_written_out_credential_is_sent_but_not_kept(
    engine: ApiEngine, collection: str, write: Write, target: TestServer
) -> None:
    request = RequestDef.model_validate(
        {"url": "/echo", "headers": [{"name": "X-Api-Key", "value": "literal-key-Pp9Qq8"}]}
    )
    entry = run(engine, request, collection=collection)
    assert dict(target.hits[-1]["headers"])["x-api-key"] == "literal-key-Pp9Qq8"
    assert "literal-key-Pp9Qq8" not in entry.model_dump_json()


# Moving a credential into the secret store


def test_moving_a_credential_changes_only_its_line(
    engine: ApiEngine, collection: str, write: Write, target: TestServer
) -> None:
    file = write("demo/written.yaml", WRITTEN_OUT)
    moved = move_to_secret_store(
        engine, "demo/written", "headers[0]", "header_token", ["127.0.0.1"], "ui"
    )
    assert moved.secret == "secret:header_token" and moved.hosts == ["127.0.0.1"]
    expected = WRITTEN_OUT.replace(
        "value: Bearer header-token-Vx7Qz3", "value: Bearer {{secret:header_token}}"
    )
    assert file.read_text() == expected
    assert engine.secrets.store.get("header_token") == "header-token-Vx7Qz3"
    assert engine.hosts.get("header_token") == ["127.0.0.1"]

    move_to_secret_store(engine, "demo/written", "url.api_key", "url_key", ["127.0.0.1"], "cli")
    move_to_secret_store(engine, "demo/written", "auth.value", "the_key", ["127.0.0.1"], "cli")
    after = file.read_text().splitlines()
    before = WRITTEN_OUT.splitlines()
    changed = [i for i, (a, b) in enumerate(zip(before, after, strict=True)) if a != b]
    assert [after[i] for i in changed] == [
        "url: /echo?api_key={{secret:url_key}}&page=2",
        "    value: Bearer {{secret:header_token}}",
        "  value: '{{secret:the_key}}'",
    ]

    sent = run(engine, RequestDef(url="/echo"), collection=collection)
    assert sent.outcome == "done"
    planned = engine.plan_saved(engine.store.load("demo/written"), None)
    assert {"header_token", "url_key", "the_key"} <= planned.all_secrets


def test_moving_refuses_what_it_shouldnt_do(
    engine: ApiEngine, collection: str, write: Write
) -> None:
    file = write("demo/written.yaml", WRITTEN_OUT)

    def refused(field: str, name: str, hosts: list[str], actor: str = "ui") -> str:
        with pytest.raises(StelleError) as caught:
            move_to_secret_store(engine, "demo/written", field, name, hosts, actor)
        return caught.value.code

    assert refused("auth.value", "k", ["127.0.0.1"], actor=MCP) == "approval_not_allowed"
    assert refused("auth.value", "db_pass", ["127.0.0.1"]) == "secret_exists"
    assert refused("headers[1]", "k", ["127.0.0.1"]) == "literal_not_found"
    assert refused("auth.value", "k", []) == "invalid_arguments"
    assert refused("auth.value", "bad name", ["127.0.0.1"]) == "invalid_secret_name"
    assert refused("auth.value", "k", ["https://x/"]) == "invalid_host_pattern"
    assert file.read_text() == WRITTEN_OUT
    assert "k" not in engine.secrets.store.list()


def test_moving_needs_a_store_that_can_be_written(
    workspace: Workspace, collection: str, write: Write
) -> None:
    from stelle.api.engine import close_engine, engine_of

    write("demo/written.yaml", WRITTEN_OUT)
    close_engine(workspace)
    engine = engine_of(workspace, workspace.load_settings(), Secrets(EnvStore({})))
    with pytest.raises(StelleError) as caught:
        move_to_secret_store(engine, "demo/written", "auth.value", "k", ["127.0.0.1"], "ui")
    assert caught.value.code == "secret_store_read_only"
    assert "STELLE_SECRET_K" in caught.value.message


def test_the_cli_moves_a_credential_and_audits_it(
    workspace: Workspace,
    dispatcher: Dispatcher,
    collection: str,
    write: Write,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def make(ws: Workspace, passphrase: str | None) -> Dispatcher:
        return dispatcher

    monkeypatch.setattr(api_cli, "make_dispatcher", make)
    settings = workspace.load_settings()
    settings.audit.log_ui_and_cli = True
    settings.save(workspace.settings_file)
    write("demo/written.yaml", WRITTEN_OUT)
    args = ["api", "secrets", "move", "demo/written", "query[0]", "query_token"]
    result = CliRunner().invoke(
        app, [*args, "--host", "127.0.0.1", "--workspace", str(workspace.root)]
    )
    assert result.exit_code == 0, result.output
    assert "query[0] now reads {{secret:query_token}}" in result.output
    assert "query-token-Hd4Ks9" not in result.output
    assert dispatcher.secrets.store.get("query_token") == "query-token-Hd4Ks9"
    entries = AuditLog(workspace).read(AuditFilter(tool="api_move_secret"))
    assert [(e.actor, e.result["status"]) for e in entries] == [("cli", "ok")]
    assert "query-token-Hd4Ks9" not in entries[0].model_dump_json()
