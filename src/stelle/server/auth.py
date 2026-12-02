"""Local auth: who may call the server, and as whom.

Three random tokens are made at each launch:

- the UI token, put in the URL the browser opens and swapped for a cookie;
- the CLI token, in `.stelle/cli.json`, used by `stelle approvals` while a server runs;
- the MCP token, in `.stelle/server.json`, used by the `stelle mcp` bridge.

The UI and CLI tokens act as the user. The MCP token acts as `mcp:<client>` and
can't decide approvals, change allowances or read the audit log.
"""

import secrets as random
import threading
import time
from dataclasses import dataclass, field
from typing import Literal

from stelle.core.actions import Actor

CallerKind = Literal["ui", "cli", "mcp"]

CLIENT_HEADER = "X-Stelle-Client"
"""The MCP client's name, set by the bridge. Calls with the MCP token act as `mcp:<name>`."""


def _token() -> str:
    return random.token_urlsafe(32)


@dataclass(frozen=True)
class Credentials:
    ui_token: str = field(default_factory=_token, repr=False)
    cli_token: str = field(default_factory=_token, repr=False)
    mcp_token: str = field(default_factory=_token, repr=False)

    def kind_of(self, token: str) -> CallerKind | None:
        """Which token this is, compared in constant time."""
        found: CallerKind | None = None
        candidates: list[tuple[CallerKind, str]] = [
            ("ui", self.ui_token),
            ("cli", self.cli_token),
            ("mcp", self.mcp_token),
        ]
        for kind, known in candidates:
            if random.compare_digest(token.encode(), known.encode()):
                found = kind
        return found


@dataclass(frozen=True)
class Caller:
    kind: CallerKind
    actor: Actor

    @property
    def is_user(self) -> bool:
        return self.kind != "mcp"


LOGIN_LINK_SECONDS = 300
"""How long a link from `stelle open` works, if nobody opens it."""


class LoginLinks:
    """One-time codes for `stelle open`. Each one is swapped for the UI cookie once."""

    def __init__(self, ttl: float = LOGIN_LINK_SECONDS) -> None:
        self._ttl = ttl
        self._codes: dict[str, float] = {}
        self._lock = threading.Lock()

    def issue(self) -> str:
        code = _token()
        now = time.monotonic()
        with self._lock:
            self._codes = {c: t for c, t in self._codes.items() if t > now}
            self._codes[code] = now + self._ttl
        return code

    def redeem(self, code: str) -> bool:
        """True the first time a live code is used. False after that, or once it expires."""
        now = time.monotonic()
        with self._lock:
            found = next(
                (c for c in self._codes if random.compare_digest(c.encode(), code.encode())),
                None,
            )
            if found is None:
                return False
            expires = self._codes.pop(found)
        return expires > now


def cookie_name(port: int) -> str:
    """Cookies aren't scoped by port, so the name carries it. Two servers don't clash."""
    return f"stelle_ui_{port}"


@dataclass(frozen=True)
class LocalOrigin:
    """The server's own address. Anything else in `Host` or `Origin` is refused."""

    port: int

    @property
    def hosts(self) -> frozenset[str]:
        return frozenset({f"127.0.0.1:{self.port}", f"localhost:{self.port}"})

    @property
    def origins(self) -> frozenset[str]:
        return frozenset(f"http://{h}" for h in self.hosts)

    def host_ok(self, host: str | None) -> bool:
        return host is not None and host.lower() in self.hosts

    def origin_ok(self, origin: str | None) -> bool:
        return origin is None or origin.lower() in self.origins
