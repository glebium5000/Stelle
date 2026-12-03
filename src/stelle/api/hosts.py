"""Which hosts each secret may be sent to.

The lists live in `.stelle/api/secret-hosts.json`, beside the rest of the
workspace's private state and outside the collection files, so a collection
someone else wrote can't widen them. Only the UI and the CLI can change a
list. There is no action for it, so no MCP tool.
"""

import contextlib
import ipaddress
import json
import re
import threading
from collections.abc import Iterable

from pydantic import BaseModel, ValidationError

from stelle.core.actions import Actor
from stelle.core.errors import StelleError
from stelle.core.private_files import write_private
from stelle.core.secrets import check_name
from stelle.core.workspace import Workspace

_LABEL = r"[a-z0-9_]([a-z0-9_-]{0,61}[a-z0-9_])?"
_HOSTNAME = re.compile(rf"^{_LABEL}(\.{_LABEL})*\Z")
MAX_HOSTS = 100


class _HostsFile(BaseModel):
    version: int = 1
    hosts: dict[str, list[str]] = {}


def normalise_host(host: str) -> str:
    """A host name as it's compared: lower case, no trailing dot, no IPv6 brackets."""
    host = host.strip().lower().rstrip(".")
    if host.startswith("[") and host.endswith("]"):
        host = host[1:-1]
    if not host.isascii():
        # Compare international names in their ASCII form, whichever way they were typed.
        with contextlib.suppress(UnicodeError):
            host = ".".join(
                label if label == "*" else label.encode("idna").decode("ascii")
                for label in host.split(".")
            )
    return host


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


def check_pattern(pattern: str) -> str:
    """Check an allowed-host entry and return it normalised.

    An entry is an exact host name or IP address, or `*.example.com` for every
    subdomain of `example.com`.
    """
    text = normalise_host(pattern)
    if _is_ip(text):
        return text
    name = text[2:] if text.startswith("*.") else text
    if not name or len(text) > 253 or not _HOSTNAME.match(name):
        raise _invalid(pattern)
    if text.startswith("*.") and "." not in name:
        raise StelleError(
            "invalid_host_pattern",
            f"{pattern!r} would match every host under a top-level domain. "
            "Name the domain, like *.example.com.",
        )
    return text


def _invalid(pattern: str) -> StelleError:
    return StelleError(
        "invalid_host_pattern",
        f"{pattern!r} isn't a host. Use an exact name like api.example.com, an IP address, "
        "or *.example.com for every subdomain. Leave out the scheme, port and path.",
    )


def host_matches(pattern: str, host: str) -> bool:
    """Whether `host` is the host `pattern` names, or a subdomain of it for `*.` patterns."""
    host = normalise_host(host)
    if pattern.startswith("*."):
        return not _is_ip(host) and host.endswith(pattern[1:]) and len(host) > len(pattern) - 1
    return host == pattern


class HostBindings:
    def __init__(self, workspace: Workspace) -> None:
        self._path = workspace.state / "api" / "secret-hosts.json"
        self._lock = threading.Lock()

    def all(self) -> dict[str, list[str]]:
        """Every secret that has a list, with its hosts."""
        return dict(self._read().hosts)

    def get(self, name: str) -> list[str]:
        return list(self._read().hosts.get(check_name(name), []))

    def allows(self, name: str, host: str) -> bool:
        return any(host_matches(pattern, host) for pattern in self.get(name))

    def set(self, name: str, hosts: Iterable[str], actor: str | Actor) -> list[str]:
        """Replace the hosts a secret may go to. An empty list means nowhere."""
        who = Actor.parse(actor)
        if not who.is_user:
            raise StelleError(
                "approval_not_allowed",
                "MCP clients can't change which hosts a secret may be sent to. "
                "Do it with `stelle api hosts set`.",
            )
        check_name(name)
        cleaned = sorted({check_pattern(h) for h in hosts})
        if len(cleaned) > MAX_HOSTS:
            raise StelleError(
                "invalid_host_pattern",
                f"A secret can have up to {MAX_HOSTS} hosts. Use *.example.com for subdomains.",
            )
        with self._lock:
            data = self._read()
            if cleaned:
                data.hosts[name] = cleaned
            else:
                data.hosts.pop(name, None)
            data.hosts = dict(sorted(data.hosts.items()))
            write_private(self._path, json.dumps(data.model_dump(), indent=2).encode("utf-8"))
        return cleaned

    def grant_token(self, name: str, hosts: Iterable[str]) -> list[str]:
        """Add hosts to an OAuth token's list. Only `oauth.py` calls this, for tokens Stelle
        got itself, and only for names it made: a secret you set keeps the list you gave."""
        if not name.startswith("oauth-"):
            raise ValueError(f"{name} isn't an OAuth token Stelle keeps")
        check_name(name)
        added = {check_pattern(h) for h in hosts if h}
        with self._lock:
            data = self._read()
            data.hosts[name] = sorted(set(data.hosts.get(name, [])) | added)
            data.hosts = dict(sorted(data.hosts.items()))
            write_private(self._path, json.dumps(data.model_dump(), indent=2).encode("utf-8"))
            return data.hosts[name]

    def check(self, secrets: Iterable[str], host: str) -> None:
        """Raise `secret_host_not_allowed` unless every secret may go to `host`."""
        for name in sorted(secrets):
            if not self.allows(name, host):
                raise not_allowed(name, host, self.get(name))

    def _read(self) -> _HostsFile:
        try:
            return _HostsFile.model_validate_json(self._path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return _HostsFile()
        except (OSError, ValidationError, ValueError):
            # An unreadable file allows nothing, which is the safe way to fail.
            return _HostsFile()


def not_allowed(name: str, host: str, allowed: list[str]) -> StelleError:
    listed = f"Its hosts are {', '.join(allowed)}." if allowed else "It has no hosts yet."
    fix = f"add it with `stelle api hosts set {name} <host> ...`"
    if name.startswith("oauth-"):
        # A token an MCP client's send got only goes to its token URL until you say more.
        fix += ", listing the hosts it has too. It's an OAuth 2.0 token Stelle keeps"
    return StelleError(
        "secret_host_not_allowed",
        f"secret:{name} may not be sent to {host}. {listed} Nothing was sent. If {host} "
        f"should get it, {fix}.",
    )
