"""Changing the shape of a collection: create, rename, move, reorder, duplicate, delete,
and environments. Each change touches as few files and lines as it can."""

from pathlib import Path
from typing import Any

import pytest

from stelle.api.engine import ApiEngine
from stelle.api.store import CollectionInfo, FolderInfo
from stelle.api.tree_actions import CookiesOut
from stelle.core.actions import registry as default_registry
from stelle.core.approvals import ApprovalStatus
from stelle.core.dispatcher import Completed, Dispatcher, Pending
from stelle.core.errors import StelleError
from stelle.core.workspace import Workspace
from tests.api.conftest import Write

MCP = "mcp:test"


@pytest.fixture
def shop(write: Write) -> str:
    write(
        "shop/collection.yaml",
        """
        name: Shop
        base_url: https://api.example.com
        """,
    )
    write("shop/list-orders.yaml", "id: req_000000000001\nmethod: GET\nurl: /orders\n")
    write("shop/create-order.yaml", "id: req_000000000002\nmethod: POST\nurl: /orders\n")
    write(
        "shop/customers/folder.yaml",
        """
        # Customers, kept in this order on purpose
        name: Customers
        order:
          - get-customer
          - list-customers
        """,
    )
    write("shop/customers/list-customers.yaml", "id: req_000000000003\nurl: /customers\n")
    write("shop/customers/get-customer.yaml", "id: req_000000000004\nurl: /customers/1\n")
    write("shop/environments/test.yaml", "name: Test\nvariables:\n  token: secret:shop_token\n")
    return "shop"


def ok(result: Completed | Pending) -> Any:
    assert isinstance(result, Completed), result
    return default_registry.get(result.action).output_model.model_validate(result.output)


def info(engine: ApiEngine, name: str) -> CollectionInfo:
    return engine.store.info(name)


def folder(collection: CollectionInfo, name: str) -> FolderInfo:
    return next(f for f in collection.folders if f.path.split("/")[-1] == name)


def test_create_collection_and_folder(dispatcher: Dispatcher, engine: ApiEngine) -> None:
    ok(dispatcher.call("api_create_collection", {"name": "billing", "base_url": "/v1"}, "ui"))
    ok(dispatcher.call("api_create_folder", {"parent": "billing", "name": "invoices"}, "ui"))
    created = info(engine, "billing")
    assert created.base_url == "/v1"
    assert [f.path for f in created.folders] == ["billing/invoices"]
    ok(
        dispatcher.call(
            "api_save_request", {"request": "billing/invoices/list", "definition": {}}, "ui"
        )
    )
    assert folder(info(engine, "billing"), "invoices").requests[0].path == "billing/invoices/list"


def test_create_refuses_what_exists(dispatcher: Dispatcher, shop: str) -> None:
    for name, args in [
        ("api_create_collection", {"name": "shop"}),
        ("api_create_folder", {"parent": "shop", "name": "customers"}),
        ("api_create_folder", {"parent": "shop", "name": "list-orders"}),
    ]:
        with pytest.raises(StelleError) as info:
            dispatcher.call(name, args, "ui")
        assert info.value.code == "item_exists"


def test_new_folder_goes_last_when_the_parent_has_an_order(
    dispatcher: Dispatcher, engine: ApiEngine, shop: str
) -> None:
    ok(dispatcher.call("api_create_folder", {"parent": "shop/customers", "name": "vip"}, "ui"))
    order = (engine.store.root / "shop/customers/folder.yaml").read_text()
    assert order.endswith("  - vip\n")


def test_rename_request_changes_name_and_file_and_keeps_the_id(
    dispatcher: Dispatcher, engine: ApiEngine, shop: str
) -> None:
    out = ok(
        dispatcher.call(
            "api_rename_item",
            {"kind": "request", "path": "shop/list-orders", "name": "All orders"},
            "ui",
        )
    )
    assert out.path == "shop/all-orders"
    loaded = engine.store.load("req_000000000001")
    assert loaded.located.path == "shop/all-orders"
    assert loaded.request.name == "All orders"
    assert not (engine.store.root / "shop/list-orders.yaml").exists()


def test_rename_updates_the_order_and_keeps_comments(
    dispatcher: Dispatcher, engine: ApiEngine, shop: str
) -> None:
    ok(
        dispatcher.call(
            "api_rename_item",
            {"kind": "request", "path": "shop/customers/get-customer", "name": "Fetch customer"},
            "ui",
        )
    )
    text = (engine.store.root / "shop/customers/folder.yaml").read_text()
    assert text.startswith("# Customers, kept in this order on purpose\n")
    assert "  - fetch-customer\n  - list-customers\n" in text


def test_rename_keeps_the_file_when_the_name_is_taken(
    dispatcher: Dispatcher, engine: ApiEngine, shop: str
) -> None:
    out = ok(
        dispatcher.call(
            "api_rename_item",
            {"kind": "request", "path": "shop/list-orders", "name": "Create order"},
            "ui",
        )
    )
    assert out.path == "shop/list-orders"
    assert engine.store.load("shop/list-orders").request.name == "Create order"


def test_rename_folder(dispatcher: Dispatcher, engine: ApiEngine, shop: str) -> None:
    out = ok(
        dispatcher.call(
            "api_rename_item", {"kind": "folder", "path": "shop/customers", "name": "Clients"}, "ui"
        )
    )
    assert out.path == "shop/clients"
    assert folder(info(engine, "shop"), "clients").name == "Clients"
    assert engine.store.load("req_000000000003").located.path == "shop/clients/list-customers"


def test_reorder_within_a_folder_changes_only_folder_yaml(
    dispatcher: Dispatcher, engine: ApiEngine, workspace: Workspace, shop: str
) -> None:
    before = {p: p.read_bytes() for p in workspace.collections.rglob("*.yaml")}
    ok(
        dispatcher.call(
            "api_move_item",
            {
                "kind": "request",
                "path": "shop/customers/list-customers",
                "to": "shop/customers",
                "position": 0,
            },
            "ui",
        )
    )
    after = {p: p.read_bytes() for p in workspace.collections.rglob("*.yaml")}
    changed = [
        p.relative_to(workspace.collections).as_posix() for p in after if after[p] != before[p]
    ]
    assert changed == ["shop/customers/folder.yaml"]
    requests = folder(info(engine, "shop"), "customers").requests
    assert [r.path for r in requests] == [
        "shop/customers/list-customers",
        "shop/customers/get-customer",
    ]


def test_reorder_a_folder_without_an_order_writes_one(
    dispatcher: Dispatcher, engine: ApiEngine, shop: str
) -> None:
    ok(
        dispatcher.call(
            "api_move_item",
            {"kind": "request", "path": "shop/list-orders", "to": "shop", "position": 0},
            "ui",
        )
    )
    assert [r.path for r in info(engine, "shop").requests] == [
        "shop/list-orders",
        "shop/create-order",
    ]


def test_move_to_another_folder(dispatcher: Dispatcher, engine: ApiEngine, shop: str) -> None:
    out = ok(
        dispatcher.call(
            "api_move_item",
            {"kind": "request", "path": "shop/customers/get-customer", "to": "shop", "position": 1},
            "ui",
        )
    )
    assert out.path == "shop/get-customer"
    assert [r.path for r in info(engine, "shop").requests][1] == "shop/get-customer"
    text = (engine.store.root / "shop/customers/folder.yaml").read_text()
    assert "get-customer" not in text


@pytest.mark.parametrize(
    ("args", "code"),
    [
        ({"kind": "folder", "path": "shop/customers", "to": "shop", "position": 0}, None),
        ({"kind": "request", "path": "shop/list-orders", "to": "other"}, "collection_not_found"),
        ({"kind": "request", "path": "shop/nope", "to": "shop"}, "request_not_found"),
        ({"kind": "folder", "path": "shop/nope", "to": "shop"}, "folder_not_found"),
    ],
)
def test_move_refusals(
    dispatcher: Dispatcher, shop: str, args: dict[str, Any], code: str | None
) -> None:
    if code is None:
        # A folder moved to its own parent is reordered there.
        assert isinstance(dispatcher.call("api_move_item", args, "ui"), Completed)
        return
    with pytest.raises(StelleError) as info:
        dispatcher.call("api_move_item", args, "ui")
    assert info.value.code == code


def test_move_folder_into_itself_is_refused(
    dispatcher: Dispatcher, write: Write, shop: str
) -> None:
    write("shop/customers/vip/folder.yaml", "name: VIP\n")
    with pytest.raises(StelleError) as info:
        dispatcher.call(
            "api_move_item",
            {"kind": "folder", "path": "shop/customers", "to": "shop/customers/vip"},
            "ui",
        )
    assert info.value.code == "invalid_move"


def test_move_between_collections_is_refused(
    dispatcher: Dispatcher, write: Write, shop: str
) -> None:
    write("other/collection.yaml", "name: Other\n")
    with pytest.raises(StelleError) as info:
        dispatcher.call(
            "api_move_item", {"kind": "request", "path": "shop/list-orders", "to": "other"}, "ui"
        )
    assert info.value.code == "invalid_move"


def test_duplicate_gets_a_new_id_and_sits_after_the_original(
    dispatcher: Dispatcher, engine: ApiEngine, shop: str
) -> None:
    out = ok(
        dispatcher.call("api_duplicate_request", {"path": "shop/customers/get-customer"}, "ui")
    )
    assert out.path == "shop/customers/get-customer-copy"
    copy = engine.store.load(out.path).request
    assert copy.id and copy.id != "req_000000000004"
    assert copy.name == "get-customer copy"
    assert copy.url == "/customers/1"
    paths = [r.path for r in folder(info(engine, "shop"), "customers").requests]
    assert paths == [
        "shop/customers/get-customer",
        "shop/customers/get-customer-copy",
        "shop/customers/list-customers",
    ]
    second = ok(
        dispatcher.call("api_duplicate_request", {"path": "shop/customers/get-customer"}, "ui")
    )
    assert second.path == "shop/customers/get-customer-copy-2"


def test_delete_request_and_folder(dispatcher: Dispatcher, engine: ApiEngine, shop: str) -> None:
    ok(dispatcher.call("api_delete_item", {"kind": "request", "path": "shop/list-orders"}, "ui"))
    assert [r.path for r in info(engine, "shop").requests] == ["shop/create-order"]
    out = ok(dispatcher.call("api_delete_item", {"kind": "folder", "path": "shop/customers"}, "ui"))
    assert out.requests_removed == 2
    assert info(engine, "shop").folders == []


def test_paths_that_leave_the_collection_are_refused(dispatcher: Dispatcher, shop: str) -> None:
    for path in ["shop/../etc", "shop/environments", "shop/collection", "../shop/x"]:
        with pytest.raises(StelleError) as info:
            dispatcher.call("api_delete_item", {"kind": "request", "path": path}, "ui")
        assert info.value.code in {"invalid_request_path", "collection_not_found"}, path


def test_mcp_changes_wait_for_approval(
    dispatcher: Dispatcher, engine: ApiEngine, shop: str
) -> None:
    pending = dispatcher.call(
        "api_rename_item", {"kind": "request", "path": "shop/list-orders", "name": "Orders"}, MCP
    )
    assert isinstance(pending, Pending)
    assert pending.summary == "Rename request shop/list-orders to 'Orders'"
    assert (engine.store.root / "shop/list-orders.yaml").exists()
    approval = dispatcher.approve(pending.approval_id, "ui")
    assert approval.status == ApprovalStatus.APPROVED
    assert engine.store.load("req_000000000001").located.path == "shop/orders"


def test_mcp_deletes_ask_even_with_write_allowed(dispatcher: Dispatcher, shop: str) -> None:
    dispatcher.allowances.grant("write", "ui")
    assert isinstance(
        dispatcher.call("api_create_folder", {"parent": "shop", "name": "new"}, MCP), Completed
    )
    pending = dispatcher.call("api_delete_item", {"kind": "folder", "path": "shop/new"}, MCP)
    assert isinstance(pending, Pending)
    assert "every request in it" in pending.summary


# Environments


def test_save_environment_keeps_comments_and_secret_references(
    dispatcher: Dispatcher, engine: ApiEngine, write: Write, shop: str
) -> None:
    file = write(
        "shop/environments/test.yaml",
        """
        # Test keys only
        name: Test
        variables:
          token: secret:shop_token
          region: eu
        """,
    )
    ok(
        dispatcher.call(
            "api_save_environment",
            {
                "collection": "shop",
                "name": "test",
                "title": "Test",
                "variables": {"token": "secret:shop_token", "region": "us"},
            },
            "ui",
        )
    )
    assert file.read_text() == (
        "# Test keys only\nname: Test\nvariables:\n  token: secret:shop_token\n  region: us\n"
    )


def test_create_rename_and_delete_environment(
    dispatcher: Dispatcher, engine: ApiEngine, shop: str
) -> None:
    ok(
        dispatcher.call(
            "api_save_environment",
            {"collection": "shop", "name": "staging", "variables": {"host": "stage.example.com"}},
            "ui",
        )
    )
    assert engine.store.environment_names("shop") == ["staging", "test"]
    ok(
        dispatcher.call(
            "api_save_environment",
            {
                "collection": "shop",
                "name": "staging",
                "rename_to": "stage",
                "variables": {"host": "stage.example.com"},
            },
            "ui",
        )
    )
    assert engine.store.environment_names("shop") == ["stage", "test"]
    with pytest.raises(StelleError) as info:
        dispatcher.call(
            "api_save_environment",
            {"collection": "shop", "name": "stage", "rename_to": "test", "variables": {}},
            "ui",
        )
    assert info.value.code == "item_exists"
    ok(dispatcher.call("api_delete_environment", {"collection": "shop", "name": "stage"}, "ui"))
    assert engine.store.environment_names("shop") == ["test"]


def test_bad_variable_names_are_refused(dispatcher: Dispatcher, shop: str) -> None:
    with pytest.raises(StelleError) as info:
        dispatcher.call(
            "api_save_environment",
            {"collection": "shop", "name": "x", "variables": {"has space": "1"}},
            "ui",
        )
    assert info.value.code == "invalid_arguments"


# Cookies


def test_cookies_are_listed_without_values_and_cleared(
    dispatcher: Dispatcher, engine: ApiEngine, shop: str
) -> None:
    from http.cookiejar import Cookie, CookieJar

    jar = CookieJar()
    jar.set_cookie(
        Cookie(
            0,
            "session",
            "s3cr3t-cookie-value",
            None,
            False,
            "api.example.com",
            True,
            False,
            "/",
            True,
            True,
            4102444800,
            False,
            None,
            None,
            {"HttpOnly": ""},
        )
    )
    engine.cookies.save("shop", "test", jar)
    out: CookiesOut = ok(
        dispatcher.call("api_list_cookies", {"collection": "shop", "environment": "test"}, MCP)
    )
    assert [c.name for c in out.cookies] == ["session"]
    assert "s3cr3t-cookie-value" not in out.model_dump_json()
    cleared = ok(
        dispatcher.call("api_clear_cookies", {"collection": "shop", "environment": "test"}, "ui")
    )
    assert cleared.cleared == 1
    assert engine.cookies.stored("shop", "test") == []


def test_cookie_jar_of_unknown_collection(dispatcher: Dispatcher) -> None:
    with pytest.raises(StelleError) as info:
        dispatcher.call("api_list_cookies", {"collection": "nope"}, "ui")
    assert info.value.code == "collection_not_found"


def test_store_sees_changes_made_on_disk(engine: ApiEngine, shop: str, tmp_path: Path) -> None:
    # The store caches parsed files; changes made here must show without a restart.
    assert len(info(engine, "shop").requests) == 2
    (engine.store.root / "shop/create-order.yaml").unlink()
    assert len(info(engine, "shop").requests) == 1
