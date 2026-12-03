"""Shared pieces of the CLI: the workspace option, errors, output, prompts and the server client."""

import functools
import json
import os
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Annotated, Any, NoReturn

import httpx
import typer
from pydantic import BaseModel

from stelle.core.errors import StelleError
from stelle.core.settings import Settings
from stelle.core.workspace import Workspace
from stelle.server.runtime import CliInfo

PASSPHRASE_ENV = "STELLE_SECRETS_PASSPHRASE"

HERE = Path(".")

WorkspaceOption = Annotated[
    Path,
    typer.Option(
        "--workspace",
        "-w",
        help="The workspace folder. Defaults to the current folder.",
        envvar="STELLE_WORKSPACE",
        file_okay=False,
    ),
]
JsonOption = Annotated[bool, typer.Option("--json", help="Print JSON instead of text.")]


class ClientError(Exception):
    """An error the running server sent back."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def fail(message: str, code: int = 1) -> NoReturn:
    typer.echo(f"Error: {message}", err=True)
    raise typer.Exit(code)


def handle_errors[**P, R](func: Callable[P, R]) -> Callable[P, R]:
    """Print Stelle's errors as one line on stderr and exit 1. No tracebacks:
    they can hold secret values."""

    @functools.wraps(func)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
        try:
            return func(*args, **kwargs)
        except (StelleError, ClientError) as exc:
            fail(exc.message)

    return wrapper


def open_workspace(path: Path) -> Workspace:
    return Workspace.open(path)


def stdin_is_tty() -> bool:
    return sys.stdin.isatty()


def stdout_is_tty() -> bool:
    return sys.stdout.isatty()


def passphrase_for(settings: Settings) -> str | None:
    """The secrets file passphrase, from STELLE_SECRETS_PASSPHRASE or a hidden prompt.

    None when the workspace doesn't use the file backend.
    """
    if settings.secrets.backend != "file":
        return None
    from_env = os.environ.get(PASSPHRASE_ENV)
    if from_env:
        return from_env
    if not stdin_is_tty():
        fail(
            f"The secrets file needs its passphrase. Set {PASSPHRASE_ENV}, or run this "
            "in a terminal to be asked for it."
        )
    value: str = typer.prompt("Passphrase for the secrets file", hide_input=True, err=True)
    return value


_BIDI = frozenset("\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069")


def printable(text: str) -> str:
    """`text` with control characters written as `\\uXXXX`, safe to show in a terminal.

    Text an MCP client chose, such as a SQL statement or a note, can hold escape
    sequences that hide or rewrite lines, and bidirectional marks that reorder
    them. Line breaks stay.
    """

    def unsafe(c: str) -> bool:
        code = ord(c)
        return (code < 0x20 and c != "\n") or 0x7F <= code <= 0x9F or c in _BIDI

    if not any(unsafe(c) for c in text):
        return text
    return "".join(f"\\u{ord(c):04x}" if unsafe(c) else c for c in text)


def echo(text: str = "", *, err: bool = False) -> None:
    """`typer.echo` through `printable`."""
    typer.echo(printable(text), err=err)


def print_json(value: BaseModel | Sequence[BaseModel]) -> None:
    if isinstance(value, BaseModel):
        data: Any = value.model_dump(mode="json")
    else:
        data = [item.model_dump(mode="json") for item in value]
    # Inside JSON strings, \uXXXX is a valid escape, so the output stays valid JSON.
    echo(json.dumps(data, indent=2, ensure_ascii=False))


class ServerClient:
    """Talks to the running server as `cli`, with the token from `.stelle/cli.json`."""

    def __init__(self, info: CliInfo, transport: httpx.BaseTransport | None = None) -> None:
        self._http = httpx.Client(
            base_url=info.url,
            headers={"Authorization": f"Bearer {info.cli_token}"},
            timeout=httpx.Timeout(10.0, read=300.0),
            trust_env=False,  # never send a localhost call through a proxy
            transport=transport,
        )

    def request(self, method: str, path: str, **kwargs: Any) -> Any:
        try:
            response = self._http.request(method, path, **kwargs)
        except httpx.TransportError as exc:
            raise ClientError(
                "server_unreachable",
                f"Couldn't reach the running Stelle server ({type(exc).__name__}). "
                "Check it's still running, or stop it and try again.",
            ) from None
        if response.is_success:
            return response.json()
        try:
            body = response.json()
            raise ClientError(str(body["code"]), str(body["message"]))
        except (ValueError, KeyError, TypeError):
            raise ClientError(
                "server_error", f"The server answered {response.status_code}."
            ) from None

    def close(self) -> None:
        self._http.close()
