"""What an importer produces before anything is written: a tree of folders and requests.

Each importer turns its format into a `Draft`. The writer then picks file names,
checks what's already there and writes the files. Credentials are taken out by the
importer, through `Credentials`, so a draft never holds one.
"""

import re
import unicodedata
from dataclasses import dataclass, field

from pydantic import BaseModel

from stelle.api.models import INHERIT, Auth, NoAuth, RequestDef, RequestSettings

MAX_REQUESTS = 5000
"""More requests than this in one import is refused."""


class Skipped(BaseModel):
    """Something in the source that wasn't brought in."""

    where: str
    """The request, folder or part of the file it was in."""
    what: str
    reason: str


class SecretFound(BaseModel):
    """A credential the source held. The value was left out and replaced by a reference."""

    name: str
    """The suggested secret name, used in the reference `{{secret:<name>}}`."""
    where: list[str]
    """Where the source had it, such as `Users/Create user: bearer token`."""
    hosts: list[str] = []
    """The hosts the requests that use it go to, when the source names them. These are the
    hosts to allow for the secret."""


@dataclass
class DraftRequest:
    name: str
    request: RequestDef
    slug: str | None = None
    """A file name the source suggests, such as an OpenAPI operation id."""


@dataclass
class DraftFolder:
    name: str
    auth: Auth = field(default_factory=lambda: INHERIT)
    variables: dict[str, str] = field(default_factory=dict[str, str])
    settings: RequestSettings = field(default_factory=RequestSettings)
    children: list["DraftFolder | DraftRequest"] = field(
        default_factory=list["DraftFolder | DraftRequest"]
    )


@dataclass
class DraftEnvironment:
    name: str
    variables: dict[str, str] = field(default_factory=dict[str, str])


@dataclass
class Draft:
    format: str
    name: str
    """The collection's title, from the source."""
    base_url: str = ""
    auth: Auth = field(default_factory=lambda: NoAuth(type="none"))
    variables: dict[str, str] = field(default_factory=dict[str, str])
    settings: RequestSettings = field(default_factory=RequestSettings)
    children: list[DraftFolder | DraftRequest] = field(
        default_factory=list[DraftFolder | DraftRequest]
    )
    environments: list[DraftEnvironment] = field(default_factory=list[DraftEnvironment])
    skipped: list[Skipped] = field(default_factory=list[Skipped])
    marked: dict[str, set[str]] = field(default_factory=dict[str, set[str]])
    """Variables the source marks as secret, by scope: `""` for the collection and an
    environment's name for that environment."""

    def mark(self, scope: str, name: str) -> None:
        self.marked.setdefault(scope, set()).add(name)

    def skip(self, where: str, what: str, reason: str) -> None:
        self.skipped.append(Skipped(where=where or "the file", what=what, reason=reason))

    def requests(self) -> list[DraftRequest]:
        out: list[DraftRequest] = []
        stack: list[DraftFolder | DraftRequest] = list(reversed(self.children))
        while stack:
            node = stack.pop()
            if isinstance(node, DraftRequest):
                out.append(node)
            else:
                stack.extend(reversed(node.children))
        return out


# Names


_WINDOWS_DEVICES = frozenset(
    {"con", "prn", "aux", "nul"} | {f"{p}{n}" for p in ("com", "lpt") for n in "0123456789"}
)
_NOT_SLUG = re.compile(r"[^a-z0-9]+")
_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
MAX_SLUG = 60


def slug(text: str, fallback: str = "request") -> str:
    """A file or folder name: lower case letters, digits and hyphens."""
    text = _CAMEL.sub("-", text)
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    out = _NOT_SLUG.sub("-", ascii_text.lower()).strip("-")[:MAX_SLUG].strip("-")
    if not out:
        out = fallback
    if out in _WINDOWS_DEVICES:
        out = f"{out}-1"
    return out


class Names:
    """Hands out names that aren't taken yet: `list-users`, `list-users-2` and so on."""

    def __init__(self, taken: set[str] | None = None) -> None:
        self.taken = {t.casefold() for t in taken or set()}

    def take(self, wanted: str) -> str:
        name = wanted
        n = 2
        while name.casefold() in self.taken:
            name = f"{wanted}-{n}"
            n += 1
        self.taken.add(name.casefold())
        return name


VARIABLE_KEY = re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]{0,99}\Z")


def usable_variable(name: str) -> bool:
    return bool(VARIABLE_KEY.match(name))
