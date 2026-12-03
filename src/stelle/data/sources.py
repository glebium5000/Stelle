"""`sources.yaml`: every data source in a workspace.

The file is the user's. It lists files (linked or imported), attached
databases and tables saved from queries, so the workspace can be rebuilt on
another machine. Passwords are `secret:<name>` references, never values.
"""

import re
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from stelle.core.errors import StelleError
from stelle.core.redact import is_secret_ref
from stelle.core.settings import Settings
from stelle.core.workspace import STATE_DIR, Workspace

FileKind = Literal["csv", "tsv", "excel", "parquet", "json", "ndjson"]
DatabaseKind = Literal["postgres", "mysql", "sqlite"]
SourceKind = Literal[FileKind, DatabaseKind, "table"]
Mode = Literal["link", "import"]

FILE_KINDS: frozenset[str] = frozenset({"csv", "tsv", "excel", "parquet", "json", "ndjson"})
DATABASE_KINDS: frozenset[str] = frozenset({"postgres", "mysql", "sqlite"})

OptionValue = str | int | float | bool | None

_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,62}\Z")

_HEADER = """\
# Data sources for this workspace.
# Refer to passwords and tokens as secret:<name>, never by value.
"""


def check_source_name(name: str) -> str:
    if not _NAME.match(name):
        raise StelleError(
            "invalid_source_name",
            f"{name!r} can't be used as a source name. Use up to 63 letters, digits or "
            "underscores, starting with a letter or underscore.",
        )
    return name


def name_from(text: str) -> str:
    """Turn a file or sheet name into a usable source name."""
    cleaned = re.sub(r"[^A-Za-z0-9_]+", "_", text).strip("_").lower()
    if not cleaned:
        cleaned = "source"
    if cleaned[0].isdigit():
        cleaned = f"_{cleaned}"
    return cleaned[:63]


class Connection(BaseModel):
    """How to reach a Postgres or MySQL server. `password` is a `secret:<name>` reference."""

    model_config = ConfigDict(extra="forbid")

    host: str = "localhost"
    port: int | None = None
    database: str
    user: str | None = None
    password: str | None = None

    @model_validator(mode="after")
    def _password_is_reference(self) -> "Connection":
        if self.password is not None and not is_secret_ref(self.password):
            raise ValueError("password must be a secret:<name> reference, not the password itself")
        return self


class Source(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    kind: SourceKind
    path: str | None = None
    """For files and SQLite. Relative to the workspace when it's inside it."""

    mode: Mode | None = None
    """For files: `link` queries the file in place, `import` copies it into the workspace."""

    sheet: str | None = None
    """For Excel: the sheet this source reads."""

    connection: Connection | None = None
    """For Postgres and MySQL."""

    read_only: bool = True
    """For databases. Queries from data_query always see them read-only."""

    sql: str | None = None
    """For tables saved from a query: the query that made them."""

    options: dict[str, OptionValue] = Field(default_factory=dict[str, OptionValue])
    """Reader options, such as the CSV delimiter and encoding Stelle detected."""

    @model_validator(mode="after")
    def _fields_match_kind(self) -> "Source":
        if not _NAME.match(self.name):
            raise ValueError("name must be letters, digits or underscores, starting with a letter")
        if self.kind in FILE_KINDS:
            if self.path is None or self.mode is None:
                raise ValueError(f"a {self.kind} source needs a path and a mode")
        elif self.kind == "sqlite":
            if self.path is None:
                raise ValueError("a sqlite source needs a path")
        elif self.kind in DATABASE_KINDS:
            if self.connection is None:
                raise ValueError(f"a {self.kind} source needs a connection")
        elif self.sql is None:
            raise ValueError("a table source needs the sql that made it")
        return self

    @property
    def is_file(self) -> bool:
        return self.kind in FILE_KINDS

    @property
    def is_database(self) -> bool:
        return self.kind in DATABASE_KINDS


class SourcesFile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sources: list[Source] = Field(default_factory=list[Source])

    def get(self, name: str) -> Source:
        for source in self.sources:
            if source.name == name:
                return source
        raise source_not_found(name)

    def names(self) -> set[str]:
        return {s.name for s in self.sources}


def source_not_found(name: str) -> StelleError:
    return StelleError(
        "source_not_found",
        f"There's no source or table called {name!r}. Call data_list_sources to see what's there.",
    )


def load_sources(workspace: Workspace) -> SourcesFile:
    path = workspace.sources_file
    if not path.exists():
        return SourcesFile()
    try:
        data: Any = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise StelleError(
            "invalid_sources_file",
            f"sources.yaml isn't valid YAML ({exc}). Fix the file and open the workspace again.",
        ) from None
    if data is None:
        return SourcesFile()
    try:
        sources = SourcesFile.model_validate(data)
    except ValidationError as exc:
        problems = "; ".join(
            f"{'.'.join(str(p) for p in err['loc'])}: {err['msg']}"
            for err in exc.errors(include_url=False, include_input=False)
        )
        raise StelleError(
            "invalid_sources_file",
            f"sources.yaml has entries Stelle can't use: {problems}. Fix them and try again.",
        ) from None
    seen: set[str] = set()
    for source in sources.sources:
        if source.name.lower() in seen:
            raise StelleError(
                "invalid_sources_file",
                f"sources.yaml lists {source.name!r} twice. Rename or remove one of them.",
            )
        seen.add(source.name.lower())
    return sources


def save_sources(workspace: Workspace, sources: SourcesFile) -> None:
    data = sources.model_dump(mode="json", exclude_defaults=True)
    data.setdefault("sources", [])
    body = yaml.safe_dump(  # pyright: ignore[reportUnknownMemberType]
        data, sort_keys=False, allow_unicode=True, default_flow_style=False
    )
    tmp = workspace.sources_file.with_suffix(".yaml.tmp")
    tmp.write_text(_HEADER + body, encoding="utf-8")
    tmp.replace(workspace.sources_file)


# Paths


def allowed_roots(workspace: Workspace, settings: Settings) -> list[Path]:
    roots = [workspace.root]
    for folder in settings.data.allowed_folders:
        path = Path(folder).expanduser()
        if not path.is_absolute():
            path = workspace.root / path
        roots.append(path.resolve())
    return roots


def resolve_path(workspace: Workspace, settings: Settings, value: str) -> Path:
    """Resolve a path from an action or sources.yaml and check it's somewhere Stelle may go.

    Relative paths are relative to the workspace. The result has to be inside the
    workspace or a folder in `[data] allowed_folders`, and never inside `.stelle/`.

    Network and device paths (`\\\\server\\share`, `//server/share`, `\\\\?\\...`) are refused
    before anything touches them: on Windows, even resolving one can send your
    login to the server it names.
    """
    if _network_or_device(value):
        raise StelleError(
            "path_not_allowed",
            f"{value} is a network or device path. Copy the file into the workspace first.",
        )
    path = Path(value).expanduser()
    if path.drive and not path.root:
        # C:data.csv is relative to whatever folder drive C: was last in, not the workspace.
        raise StelleError(
            "path_not_allowed",
            f"{value} is relative to a drive's current folder. "
            "Give a path inside the workspace, or a full path.",
        )
    if not path.is_absolute():
        path = workspace.root / path
    resolved = path.resolve()
    if _inside_ignoring_case(resolved, workspace.root / STATE_DIR):
        raise StelleError(
            "path_not_allowed",
            f"{value} is inside .stelle/, which holds Stelle's own state. "
            "Use a path elsewhere in the workspace.",
        )
    if not any(resolved.is_relative_to(root) for root in allowed_roots(workspace, settings)):
        raise StelleError(
            "path_not_allowed",
            f"{value} is outside the workspace. Move the file into the workspace, or add its "
            "folder to [data] allowed_folders in stelle.toml.",
        )
    return resolved


def _inside_ignoring_case(path: Path, folder: Path) -> bool:
    """Whether `path` is `folder` or inside it, comparing names without regard to case.

    macOS and Windows disks usually ignore case, and `resolve()` keeps the case
    it was given, so `.STELLE/cli.json` is `.stelle/cli.json` there.
    """
    inner = [p.casefold() for p in path.parts]
    outer = [p.casefold() for p in folder.resolve().parts]
    return inner[: len(outer)] == outer


def _network_or_device(value: str) -> bool:
    """A UNC path or a Windows device path, written with either kind of slash."""
    head = value.strip()[:2]
    return len(head) == 2 and all(c in "\\/" for c in head)


def stored_path(workspace: Workspace, path: Path) -> str:
    """How a path is written to sources.yaml: relative inside the workspace, else absolute."""
    if path.is_relative_to(workspace.root):
        return path.relative_to(workspace.root).as_posix()
    return str(path)
