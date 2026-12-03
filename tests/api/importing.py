"""Helpers for the import and export tests."""

import io
from pathlib import Path
from typing import Any

from ruamel.yaml import YAML

from stelle.core.dispatcher import Completed, Dispatcher
from stelle.core.workspace import Workspace

FIXTURES = Path(__file__).parent / "fixtures" / "import"

CREDENTIALS = (
    "pm-collection-token-91XkQ",
    "pm-form-password-55tR",
    "pm-basic-password-8Uw",
    "pm-header-key-3Lp0",
    "pm-env-secret-Vb72",
    "ins-bearer-token-Qm28",
    "ins-station-key-7Hd",
    "ins-client-secret-K2v",
    "ins-basic-password-0Pz",
    "ins-env-password-W1x",
    "ins5-query-key-Rt3",
    "ins5-header-token-Lk9",
    "ins5-basic-password-Yy4",
    "bru-collection-token-Hh61",
    "bru-basic-password-Nn40",
    "bru-desk-key-Pq77",
    "bru-env-password-Cc19",
    "curl-basic-password-Tg5",
    "curl-cookie-session-Mm2",
    "curl-cmd-token-Ws8",
    "curl-query-key-Jj3",
    "curl-header-key-Bb7",
)
"""Every credential written into the fixtures. None may come out of an import."""


def fixture(name: str) -> str:
    return str(FIXTURES / name)


def do_import(dispatcher: Dispatcher, args: dict[str, Any], actor: str = "ui") -> dict[str, Any]:
    return output(dispatcher.call("api_import", args, actor))


def files(workspace: Workspace) -> dict[str, str]:
    """Every file under collections/, by path relative to it."""
    return {
        p.relative_to(workspace.collections).as_posix(): p.read_text(encoding="utf-8")
        for p in sorted(workspace.collections.rglob("*"))
        if p.is_file()
    }


def load(workspace: Workspace, path: str) -> dict[str, Any]:
    text = (workspace.collections / path).read_text(encoding="utf-8")
    loader: Any = YAML(typ="safe")
    data: dict[str, Any] = loader.load(io.StringIO(text))
    return data


def skipped(report: dict[str, Any]) -> list[tuple[str, str]]:
    return [(s["where"], s["what"]) for s in report["skipped"]]


def credentials(report: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {c["name"]: c for c in report["credentials"]}


def output(result: object) -> dict[str, Any]:
    """A finished call's output, for reading in tests."""
    assert isinstance(result, Completed), result
    out: dict[str, Any] = result.output
    return out
