"""Which hosts a secret may go to: patterns, storage and who may change them."""

import json
import stat
import sys

import pytest

from stelle.api.hosts import HostBindings, check_pattern, host_matches
from stelle.core.errors import StelleError
from stelle.core.workspace import Workspace


@pytest.mark.parametrize(
    ("pattern", "host", "expected"),
    [
        ("api.example.com", "api.example.com", True),
        ("api.example.com", "API.Example.COM.", True),
        ("api.example.com", "example.com", False),
        ("api.example.com", "evil-api.example.com", False),
        ("api.example.com", "api.example.com.evil.net", False),
        ("*.example.com", "api.example.com", True),
        ("*.example.com", "a.b.example.com", True),
        ("*.example.com", "example.com", False),
        ("*.example.com", "badexample.com", False),
        ("*.example.com", "example.com.evil.net", False),
        ("*.example.com", "127.0.0.1", False),
        ("127.0.0.1", "127.0.0.1", True),
        ("127.0.0.1", "localhost", False),
        ("::1", "[::1]", True),
        ("xn--bcher-kva.example", "bücher.example", True),
    ],
)
def test_matching(pattern: str, host: str, expected: bool) -> None:
    assert host_matches(pattern, host) is expected


@pytest.mark.parametrize(
    ("given", "stored"),
    [
        ("API.Example.com", "api.example.com"),
        ("*.Example.com", "*.example.com"),
        ("bücher.example", "xn--bcher-kva.example"),
        ("[::1]", "::1"),
        ("10.0.0.1", "10.0.0.1"),
        ("localhost", "localhost"),
    ],
)
def test_patterns_are_normalised(given: str, stored: str) -> None:
    assert check_pattern(given) == stored


@pytest.mark.parametrize(
    "pattern",
    [
        "",
        "*",
        "*.com",
        "*.*.example.com",
        "api.*.example.com",
        "https://api.example.com",
        "api.example.com:443",
        "api.example.com/path",
        "user@example.com",
        "exa mple.com",
        "-bad.example.com",
        "a" * 300 + ".com",
    ],
)
def test_bad_patterns_are_refused(pattern: str) -> None:
    with pytest.raises(StelleError) as caught:
        check_pattern(pattern)
    assert caught.value.code == "invalid_host_pattern"


def test_a_secret_with_no_list_goes_nowhere(workspace: Workspace) -> None:
    bindings = HostBindings(workspace)
    assert bindings.get("api_key") == []
    with pytest.raises(StelleError) as caught:
        bindings.check({"api_key"}, "api.example.com")
    assert caught.value.code == "secret_host_not_allowed"
    assert "secret:api_key" in caught.value.message
    assert "api.example.com" in caught.value.message
    assert "Nothing was sent" in caught.value.message


def test_setting_a_list_replaces_it(workspace: Workspace) -> None:
    bindings = HostBindings(workspace)
    assert bindings.set("api_key", ["B.example.com", "a.example.com", "a.example.com"], "cli") == [
        "a.example.com",
        "b.example.com",
    ]
    bindings.check({"api_key"}, "a.example.com")
    bindings.set("api_key", ["*.example.org"], "ui")
    with pytest.raises(StelleError) as caught:
        bindings.check({"api_key"}, "a.example.com")
    assert "*.example.org" in caught.value.message
    bindings.set("api_key", [], "ui")
    assert bindings.all() == {}


def test_every_secret_in_a_request_has_to_be_allowed(workspace: Workspace) -> None:
    bindings = HostBindings(workspace)
    bindings.set("one", ["api.example.com"], "ui")
    with pytest.raises(StelleError) as caught:
        bindings.check({"one", "two"}, "api.example.com")
    assert "secret:two" in caught.value.message


def test_mcp_clients_cannot_change_a_list(workspace: Workspace) -> None:
    bindings = HostBindings(workspace)
    with pytest.raises(StelleError) as caught:
        bindings.set("api_key", ["evil.example.net"], "mcp:test")
    assert caught.value.code == "approval_not_allowed"
    assert bindings.all() == {}


def test_a_bad_entry_saves_nothing(workspace: Workspace) -> None:
    bindings = HostBindings(workspace)
    bindings.set("api_key", ["api.example.com"], "ui")
    with pytest.raises(StelleError):
        bindings.set("api_key", ["ok.example.com", "https://nope"], "ui")
    with pytest.raises(StelleError) as caught:
        bindings.set("bad name!", ["ok.example.com"], "ui")
    assert caught.value.code == "invalid_secret_name"
    assert bindings.all() == {"api_key": ["api.example.com"]}


def test_the_lists_live_in_private_state_not_in_collections(workspace: Workspace) -> None:
    HostBindings(workspace).set("api_key", ["api.example.com"], "ui")
    path = workspace.state / "api" / "secret-hosts.json"
    assert json.loads(path.read_text()) == {"version": 1, "hosts": {"api_key": ["api.example.com"]}}
    if sys.platform != "win32":
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert not any(workspace.collections.rglob("*hosts*"))


def test_an_unreadable_file_allows_nothing(workspace: Workspace) -> None:
    bindings = HostBindings(workspace)
    bindings.set("api_key", ["api.example.com"], "ui")
    (workspace.state / "api" / "secret-hosts.json").write_text("{not json")
    assert bindings.allows("api_key", "api.example.com") is False
