"""Collection files: reading, writing, round trips and request ids."""

import os
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from stelle.api.models import (
    BearerAuth,
    JsonBody,
    RequestDef,
    RequestFile,
    Row,
    to_plain,
)
from stelle.api.store import CollectionStore
from stelle.api.yamlio import Document, read
from stelle.core.errors import StelleError
from stelle.core.workspace import Workspace
from tests.api.conftest import Write
from tests.api.strategies import definitions
from tests.links import symlink

HANDWRITTEN = """\
# Customers API. Ask Dana before changing the auth.
id: req_0123456789ab
name:   "List customers"   # the spacing here is odd on purpose
method: GET
url: '{{base_url}}/customers'

query:
  - {name: limit, value: 010}
  - name: active
    value: yes
    enabled: false   # switched off for now
headers:
    - name: Accept
      value: application/json
    - name: X-Trace
      value: >-
        folded
        text
body:
  type: json
  content: |
    {
      "since": "{{since}}"
    }
auth: {type: bearer, token: "{{secret:api_key}}"}
settings:
  timeout_seconds: 5
"""


@pytest.fixture
def store(workspace: Workspace, write: Write) -> CollectionStore:
    write("shop/collection.yaml", "name: Shop\n")
    return CollectionStore(workspace)


def _changed_lines(diff: str) -> tuple[list[str], list[str]]:
    lines = diff.splitlines()
    removed = [line for line in lines if line.startswith("-") and not line.startswith("---")]
    added = [line for line in lines if line.startswith("+") and not line.startswith("+++")]
    return removed, added


# Reading


def test_scalars_are_read_as_the_text_in_the_file() -> None:
    data = read(HANDWRITTEN, "shop/list.yaml")
    request = RequestFile.model_validate(data)
    assert request.query[0] == Row(name="limit", value="010")
    assert request.query[1] == Row(name="active", value="yes", enabled=False)
    assert request.headers[1].value == "folded text"
    assert request.body == JsonBody(type="json", content='{\n  "since": "{{since}}"\n}\n')
    assert request.auth == BearerAuth(type="bearer", token="{{secret:api_key}}")
    assert request.settings.timeout_seconds == 5.0


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        ("- a\n- b\n", "top level has to be a mapping"),
        ("name: one\nname: two\n", "'name' is there twice"),
        ("name: [unclosed\n", "line "),
        ("name: ok\nsurprise: 1\n", "surprise"),
        ("method: 'GET /'\n", "method"),
        ("id: nope\n", "id"),
    ],
)
def test_a_bad_file_says_where_and_why(
    store: CollectionStore, write: Write, text: str, problem: str
) -> None:
    write("shop/broken.yaml", text)
    with pytest.raises(StelleError) as caught:
        store.load("shop/broken")
    assert caught.value.code == "invalid_collection_file"
    assert "collections/shop/broken.yaml" in caught.value.message
    assert problem in caught.value.message


def test_an_error_does_not_quote_the_file(store: CollectionStore, write: Write) -> None:
    write("shop/broken.yaml", "auth:\n  type: bearer\n  token: hunter2-in-the-file\n  extra: 1\n")
    with pytest.raises(StelleError) as caught:
        store.load("shop/broken")
    assert "hunter2" not in caught.value.message


def test_aliases_are_read_but_one_that_holds_itself_is_refused() -> None:
    data = read("a: &x {name: n}\nb: *x\n", "f.yaml")
    assert data == {"a": {"name": "n"}, "b": {"name": "n"}}
    with pytest.raises(StelleError, match="alias"):
        read("a: &x\n  b: *x\n", "f.yaml")


def test_a_broken_file_does_not_hide_the_rest(store: CollectionStore, write: Write) -> None:
    write("shop/good.yaml", "method: POST\nurl: /orders\n")
    write("shop/bad.yaml", "method: [\n")
    write("shop/admin/folder.yaml", "name: Admin area\n")
    write("shop/admin/users.yaml", "url: /users\n")
    write("shop/environments/prod.yaml", "variables:\n  base_url: https://example.com\n")
    info = store.info("shop")
    assert info.title == "Shop"
    assert info.environments == ["prod"]
    by_path = {r.path: r for r in info.requests}
    assert by_path["shop/good"].method == "POST"
    assert by_path["shop/bad"].error is not None
    assert [f.name for f in info.folders] == ["Admin area"]
    assert info.folders[0].requests[0].path == "shop/admin/users"


def test_order_comes_from_the_collection_file(store: CollectionStore, write: Write) -> None:
    write("shop/collection.yaml", "name: Shop\norder:\n  - zebra\n  - apple\n")
    for name in ("apple", "mango", "zebra"):
        write(f"shop/{name}.yaml", "url: /\n")
    assert [r.path for r in store.info("shop").requests] == [
        "shop/zebra",
        "shop/apple",
        "shop/mango",
    ]


# Round trips


def test_a_new_file_is_written_in_the_fixed_style(store: CollectionStore) -> None:
    definition = RequestDef(
        name="Create order",
        method="POST",
        url="/orders",
        headers=[Row(name="Accept", value="application/json")],
        body=JsonBody(type="json", content='{\n  "sku": "{{sku}}"\n}\n'),
        auth=BearerAuth(type="bearer", token="{{secret:api_key}}"),
    )
    saved = store.save("shop/orders/create", definition)
    assert saved.created
    text = (store.root / "shop/orders/create.yaml").read_text()
    assert text == (
        f"id: {saved.id}\n"
        "name: Create order\n"
        "method: POST\n"
        "url: /orders\n"
        "headers:\n"
        "  - name: Accept\n"
        "    value: application/json\n"
        "body:\n"
        "  type: json\n"
        "  content: |\n"
        "    {\n"
        '      "sku": "{{sku}}"\n'
        "    }\n"
        "auth:\n"
        "  type: bearer\n"
        "  token: '{{secret:api_key}}'\n"
    )
    assert "&" not in text and "*" not in text


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_saving_without_edits_keeps_every_byte(
    store: CollectionStore, write: Write, newline: str
) -> None:
    file = store.root / "shop/list.yaml"
    file.write_bytes(HANDWRITTEN.replace("\n", newline).encode())
    before = file.read_bytes()
    stamp = file.stat().st_mtime_ns
    loaded = store.load("shop/list")
    saved = store.save("shop/list", loaded.request.definition())
    assert not saved.changed
    assert saved.diff == ""
    assert file.read_bytes() == before
    assert file.stat().st_mtime_ns == stamp  # not even rewritten


def test_parse_and_render_keep_every_byte_of_a_file_stelle_wrote(store: CollectionStore) -> None:
    store.save("shop/a", RequestFile.model_validate(read(HANDWRITTEN, "f.yaml")).definition())
    text = (store.root / "shop/a.yaml").read_text()
    assert Document.parse(text, "f.yaml").render() == text
    crlf = text.replace("\n", "\r\n")
    assert Document.parse(crlf, "f.yaml").render() == crlf


def test_editing_one_header_changes_one_line_in_one_file(
    store: CollectionStore, write: Write
) -> None:
    write("shop/list.yaml", HANDWRITTEN)
    write("shop/other.yaml", "url: /other\n")
    before = {p: p.read_bytes() for p in store.root.rglob("*.yaml")}
    definition = store.load("shop/list").request.definition()
    definition.headers[0].value = "text/csv"
    saved = store.save("shop/list", definition)

    removed, added = _changed_lines(saved.diff)
    assert removed == ["-      value: application/json"]
    assert added == ["+      value: text/csv"]
    after = {p: p.read_bytes() for p in store.root.rglob("*.yaml")}
    changed = [p.name for p in before if before[p] != after[p]]
    assert changed == ["list.yaml"]
    # Comments, odd spacing and the flow-style rows are all still there.
    text = after[store.root / "shop/list.yaml"].decode()
    assert text == HANDWRITTEN.replace("value: application/json", "value: text/csv")


def test_adding_and_removing_rows_touches_only_those_rows(
    store: CollectionStore, write: Write
) -> None:
    write("shop/list.yaml", HANDWRITTEN)
    definition = store.load("shop/list").request.definition()
    definition.headers.append(Row(name="X-New", value="1"))
    saved = store.save("shop/list", definition)
    removed, added = _changed_lines(saved.diff)
    assert removed == []
    assert added == ["+    - name: X-New", "+      value: '1'"]

    definition = store.load("shop/list").request.definition()
    del definition.query[1]
    saved = store.save("shop/list", definition)
    removed, added = _changed_lines(saved.diff)
    assert added == []
    assert [line.strip("- ") for line in removed] == [
        "name: active",
        "value: yes",
        "enabled: false   # switched off for now",
    ]


def test_an_edited_value_keeps_its_quotes_and_a_block_becomes_one_line(
    store: CollectionStore, write: Write
) -> None:
    write("shop/list.yaml", HANDWRITTEN)
    definition = store.load("shop/list").request.definition()
    definition.url = "/v2/customers"
    definition.name = "All customers"
    definition.headers[1].value = "short"
    definition.body = JsonBody(type="json", content="{}")
    saved = store.save("shop/list", definition)
    removed, added = _changed_lines(saved.diff)
    assert added == [
        # An edited line is written the way ruamel spaces it. Its comment stays.
        '+name: "All customers"      # the spacing here is odd on purpose',
        "+url: '/v2/customers'",
        "+      value: short",
        "+  content: '{}'",
    ]
    assert len(removed) == 9
    assert store.load("shop/list").request.definition() == definition


def test_a_new_key_goes_where_new_files_have_it(store: CollectionStore, write: Write) -> None:
    write("shop/min.yaml", "url: /a\nsettings:\n  timeout_seconds: 5\n")
    definition = store.load("shop/min").request.definition()
    definition.method = "DELETE"
    definition.name = "Remove"
    store.save("shop/min", definition)
    lines = (store.root / "shop/min.yaml").read_text().splitlines()
    assert [line.split(":")[0] for line in lines] == [
        "id",
        "name",
        "method",
        "url",
        "settings",
        "  timeout_seconds",
    ]


def test_a_file_with_aliases_is_rewritten_whole_rather_than_wrong(
    store: CollectionStore, write: Write
) -> None:
    write(
        "shop/alias.yaml",
        "url: /a\nquery:\n  - &row {name: a, value: '1'}\n  - *row\n",
    )
    definition = store.load("shop/alias").request.definition()
    definition.query[1].value = "2"
    store.save("shop/alias", definition)
    again = store.load("shop/alias").request
    assert [row.value for row in again.query] == ["1", "2"]
    assert "*row" not in (store.root / "shop/alias.yaml").read_text()


@settings(
    deadline=None, max_examples=150, suppress_health_check=[HealthCheck.function_scoped_fixture]
)
@given(definition=definitions)
def test_any_request_survives_a_round_trip(definition: RequestDef) -> None:
    request = RequestFile(id="req_0123456789ab", **definition.model_dump())
    text = Document.new(to_plain(request)).render()
    assert RequestFile.model_validate(read(text, "f.yaml")) == request
    # Opening what Stelle wrote and writing it again gives the same bytes.
    assert Document.parse(text, "f.yaml").render() == text
    assert "&id" not in text


@settings(
    deadline=None, max_examples=100, suppress_health_check=[HealthCheck.function_scoped_fixture]
)
@given(
    definition=definitions.filter(lambda d: bool(d.headers)),
    index=st.integers(0, 3),
    value=st.text(alphabet="abcdefghijklmnopqrstuvwxyz0123456789-/", min_size=1, max_size=20),
)
def test_any_one_header_edit_changes_one_line(
    tmp_path_factory: pytest.TempPathFactory, definition: RequestDef, index: int, value: str
) -> None:
    workspace = Workspace.init(tmp_path_factory.mktemp("prop") / "ws")
    (workspace.collections / "c").mkdir(parents=True)
    (workspace.collections / "c/collection.yaml").write_text("name: C\n")
    store = CollectionStore(workspace)
    store.save("c/r", definition)

    header = definition.headers[index % len(definition.headers)]
    old = header.value
    if old == value or "\n" in old:
        return  # a block of several lines is replaced by one line, which is more than one
    edited = definition.model_copy(deep=True)
    edited.headers[index % len(definition.headers)].value = value
    saved = store.save("c/r", edited)

    removed, added = _changed_lines(saved.diff)
    assert len(added) == 1
    assert len(removed) == (0 if old == "" else 1)
    assert store.load("c/r").request.definition() == edited


# Ids and paths


def test_a_request_keeps_its_id_when_it_moves(store: CollectionStore, write: Write) -> None:
    saved = store.save("shop/orders/create", RequestDef(url="/orders"))
    assert saved.id.startswith("req_")
    assert store.locate(saved.id).path == "shop/orders/create"

    old = store.root / "shop/orders/create.yaml"
    new = store.root / "shop/archive/2026/make-order.yaml"
    new.parent.mkdir(parents=True)
    os.replace(old, new)

    assert store.locate(saved.id).path == "shop/archive/2026/make-order"
    again = store.save(saved.id, RequestDef(url="/orders", method="POST"))
    assert again.id == saved.id
    assert again.path == "shop/archive/2026/make-order"
    assert not old.exists()


def test_a_file_without_an_id_gets_one_on_its_first_save(
    store: CollectionStore, write: Write
) -> None:
    write("shop/plain.yaml", "url: /a\n")
    assert store.info("shop").requests[0].id is None
    saved = store.save("shop/plain", RequestDef(url="/b"))
    removed, added = _changed_lines(saved.diff)
    assert removed == ["-url: /a"]
    assert added == [f"+id: {saved.id}", "+url: /b"]


def test_two_files_with_one_id_are_reported(store: CollectionStore, write: Write) -> None:
    write("shop/a.yaml", "id: req_aaaaaaaaaaaa\nurl: /a\n")
    write("shop/copy/a.yaml", "id: req_aaaaaaaaaaaa\nurl: /a\n")
    with pytest.raises(StelleError) as caught:
        store.locate("req_aaaaaaaaaaaa")
    assert caught.value.code == "request_id_conflict"
    assert "shop/a" in caught.value.message and "shop/copy/a" in caught.value.message
    assert store.load("shop/copy/a").request.url == "/a"


@pytest.mark.parametrize(
    "reference",
    [
        "shop",
        "shop/../other/x",
        "shop/.hidden",
        "/etc/passwd",
        "shop//x",
        "shop/collection",
        "shop/admin/folder",
        "shop/environments/prod",
        "shop/ x",
        "shop/x.",
        "shop/.stelle/x",
        "shop/" + "/".join("abcdefghijklmn"),
    ],
)
def test_paths_that_are_not_requests_are_refused(store: CollectionStore, reference: str) -> None:
    with pytest.raises(StelleError) as caught:
        store.save(reference, RequestDef(url="/"))
    assert caught.value.code == "invalid_request_path"


def test_reserved_windows_names_are_refused(store: CollectionStore) -> None:
    with pytest.raises(StelleError, match="reserved name on Windows"):
        store.save("shop/con", RequestDef(url="/"))


def test_saving_through_a_link_is_refused(
    store: CollectionStore, tmp_path: Path, write: Write
) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    symlink(store.root / "shop/link", outside, directory=True)
    with pytest.raises(StelleError) as caught:
        store.save("shop/link/x", RequestDef(url="/"))
    assert caught.value.code == "invalid_request_path"
    assert list(outside.iterdir()) == []


def test_unknown_collections_and_requests(store: CollectionStore) -> None:
    with pytest.raises(StelleError) as caught:
        store.load("nope/x")
    assert caught.value.code == "collection_not_found"
    assert "shop" in caught.value.message
    with pytest.raises(StelleError) as caught:
        store.load("shop/missing")
    assert caught.value.code == "request_not_found"
    with pytest.raises(StelleError) as caught:
        store.load("req_ffffffffffff")
    assert caught.value.code == "request_not_found"
    with pytest.raises(StelleError) as caught:
        store.environment("shop", "prod")
    assert caught.value.code == "environment_not_found"


# Values the redactor hid


def test_a_redacted_value_sent_back_keeps_what_the_file_has(
    store: CollectionStore, write: Write
) -> None:
    write("shop/a.yaml", "url: /a\nauth:\n  type: bearer\n  token: literal-token-value\n")
    definition = RequestDef(url="/b", auth=BearerAuth(type="bearer", token="[redacted]"))
    saved = store.save("shop/a", definition)
    removed, added = _changed_lines(saved.diff)
    assert removed == ["-url: /a"]
    assert "+url: /b" in added
    assert store.load("shop/a").request.auth == BearerAuth(
        type="bearer", token="literal-token-value"
    )


def test_a_redacted_value_with_nothing_to_keep_is_refused(store: CollectionStore) -> None:
    definition = RequestDef(url="/b", auth=BearerAuth(type="bearer", token="[redacted]"))
    with pytest.raises(StelleError) as caught:
        store.save("shop/new", definition)
    assert caught.value.code == "invalid_arguments"
    assert not (store.root / "shop/new.yaml").exists()
