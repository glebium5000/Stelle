"""Importing requests from Postman, Bruno, Insomnia, OpenAPI and curl.

`plan` reads the source and works out every file an import would write, without
writing. `run` writes them. Both go through the same steps:

1. Find and read the source. From MCP, only files inside the workspace or a folder
   in `[api] allowed_folders`, never `.stelle/`.
2. Turn it into a draft with the format's importer.
3. Replace every credential with a secret reference (see `credentials`).
4. Lay the draft out as files, skipping requests that are already there.
"""

from pathlib import Path
from typing import Literal

from stelle.api.importers import bruno, curl, insomnia, openapi, postman
from stelle.api.importers.credentials import Credentials, scrub, secrets_used
from stelle.api.importers.draft import Draft, DraftEnvironment
from stelle.api.importers.loading import Data, failed, parse, read_text
from stelle.api.importers.writer import ImportReport, Layout, lay_out, write
from stelle.api.request import allowed_roots
from stelle.api.store import CollectionStore
from stelle.core.actions import Actor
from stelle.core.errors import StelleError
from stelle.core.settings import Settings
from stelle.core.workspace import STATE_DIR, Workspace

Format = Literal["auto", "postman", "bruno", "insomnia", "openapi", "curl"]

__all__ = ["Format", "ImportReport", "Layout", "plan", "run", "source_path"]


def source_path(workspace: Workspace, settings: Settings, value: str, actor: Actor) -> Path:
    """The file or folder to import, checked for the caller.

    The user's own calls can import from anywhere. An MCP client only from inside the
    workspace or an allowed folder, and never from `.stelle/`, with links followed.
    """
    path = Path(value).expanduser()
    if actor.kind == "mcp":
        head = value.strip()[:2]
        if len(head) == 2 and all(c in "\\/" for c in head):
            raise StelleError(
                "path_not_allowed",
                f"{value} is a network or device path. Copy it into the workspace first.",
            )
        if path.drive and not path.root:
            raise StelleError(
                "path_not_allowed",
                f"{value} is relative to a drive's current folder. Give a path inside the "
                "workspace.",
            )
    if not path.is_absolute():
        path = workspace.root / path
    resolved = path.resolve()
    if actor.kind == "mcp":
        state = [p.casefold() for p in (workspace.root / STATE_DIR).resolve().parts]
        if [p.casefold() for p in resolved.parts][: len(state)] == state:
            raise StelleError(
                "path_not_allowed",
                f"{value} is inside .stelle/, which holds Stelle's own state.",
            )
        if not any(resolved.is_relative_to(root) for root in allowed_roots(workspace, settings)):
            raise StelleError(
                "path_not_allowed",
                f"{value} is outside the workspace. Move it into the workspace, or ask the user "
                "to add its folder to [api] allowed_folders in stelle.toml.",
            )
    if not resolved.exists():
        raise StelleError("file_not_found", f"There's nothing at {value}. Check the path.")
    return resolved


def _detect(data: Data, label: str) -> str:
    if postman.is_collection(data) or postman.is_environment(data):
        return "postman"
    if insomnia.is_v4(data) or insomnia.is_v5(data):
        return "insomnia"
    if openapi.is_openapi(data):
        return "openapi"
    raise failed(
        label,
        "Stelle can't tell what it is. It reads Postman v2.1 collections and "
        "environments, Insomnia v4 and v5 exports, OpenAPI 3 files, Bruno folders and "
        "curl commands",
    )


def draft_from(
    workspace: Workspace,
    settings: Settings,
    actor: Actor,
    *,
    path: str | None,
    curl_command: str | None,
    format: Format,
    name: str | None,
    environment_files: list[str],
) -> Draft:
    if curl_command is not None:
        draft = curl.import_curl(curl_command, name)
    else:
        assert path is not None
        source = source_path(workspace, settings, path, actor)
        draft = _from_path(source, path, format)
        if name:
            draft.name = name
    for env_path in environment_files:
        env_source = source_path(workspace, settings, env_path, actor)
        if env_source.is_dir():
            raise failed(env_path, "it's a folder, not a Postman environment file")
        data = parse(read_text(env_source, env_path), env_path)
        if not postman.is_environment(data):
            raise failed(env_path, "it isn't a Postman environment file")
        draft.environments.append(postman.environment(data, env_path, draft))
    return draft


def _from_path(source: Path, label: str, format: Format) -> Draft:
    if source.is_dir() or source.name == "bruno.json":
        if format not in ("auto", "bruno"):
            raise failed(label, f"it's a folder, and a {format} export is one file")
        return bruno.import_bruno(source if source.is_dir() else source.parent, label)
    if format == "bruno":
        raise failed(
            label, "a Bruno collection is a folder. Point at the folder that holds bruno.json"
        )
    if source.suffix == ".bru":
        raise failed(
            label,
            "it's one Bruno file. Point at the collection's folder, the one that holds bruno.json",
        )
    text = read_text(source, label)
    stripped = text.lstrip()
    if format == "curl" or (format == "auto" and stripped[:5].lower() in ("curl ", "curl.")):
        return curl.import_curl(text, None)
    data = parse(text, label)
    kind = _detect(data, label) if format == "auto" else format
    match kind:
        case "postman":
            if postman.is_environment(data) and not postman.is_collection(data):
                return postman.import_environment(data, label)
            if not postman.is_collection(data):
                raise failed(label, "it isn't a Postman collection")
            return postman.import_collection(data, label)
        case "insomnia":
            if insomnia.is_v4(data):
                return insomnia.import_v4(data, label)
            if insomnia.is_v5(data):
                return insomnia.import_v5(data, label)
            raise failed(label, "it isn't an Insomnia export")
        case "openapi":
            if not openapi.is_openapi(data):
                raise failed(label, "it isn't an OpenAPI file: there's no openapi key")
            return openapi.import_openapi(data, label)
        case _:
            raise failed(label, f"Stelle can't read {kind} files")


def plan(
    workspace: Workspace,
    settings: Settings,
    store: CollectionStore,
    actor: Actor,
    *,
    path: str | None,
    curl_command: str | None,
    format: Format,
    into: str | None,
    name: str | None,
    environment_files: list[str],
) -> Layout:
    """Everything an import would write, without writing it."""
    draft = draft_from(
        workspace,
        settings,
        actor,
        path=path,
        curl_command=curl_command,
        format=format,
        name=name,
        environment_files=environment_files,
    )
    if not draft.requests() and not draft.environments:
        raise failed(path or "The curl command", "it has no requests or environments in it")
    if not draft.requests() and into is None and not draft.name:
        raise failed(
            path or "", "it only holds an environment. Import it into a collection with into"
        )
    prefix = into or draft.name or "imported"
    scrub(draft, Credentials(prefix))
    return lay_out(draft, store, into, secrets_used(draft))


def run(layout: Layout, store: CollectionStore) -> ImportReport:
    return write(layout, store)


def masked_command(command: str) -> str:
    """A curl command with every credential replaced by a secret reference, in bash quoting.

    An MCP client's arguments are stored in the approval and the audit log, so the
    action's input replaces the command with this before anything keeps it. The
    names are the ones an import with no `into` would give.
    """
    from stelle.api.exporters.curl import render_definition

    draft = curl.import_curl(command, None)
    scrub(draft, Credentials(draft.name))
    request = draft.requests()[0].request
    return render_definition(request)


__all__ += ["DraftEnvironment", "masked_command"]
