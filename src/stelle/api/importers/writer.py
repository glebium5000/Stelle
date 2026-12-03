"""From a draft to collection files.

`lay_out` works out every file an import would write, and what it leaves out because
something is already there, without writing anything. `write` then writes them. A
request whose file already exists is skipped and reported, never overwritten.
"""

import secrets as random
from dataclasses import dataclass, field
from pathlib import Path

from pydantic import BaseModel

from stelle.api.importers.draft import (
    MAX_REQUESTS,
    Draft,
    DraftFolder,
    DraftRequest,
    Names,
    SecretFound,
    Skipped,
    slug,
)
from stelle.api.importers.loading import failed
from stelle.api.models import (
    INHERIT,
    CollectionFile,
    EnvironmentFile,
    FileModel,
    FolderFile,
    InheritAuth,
    NoAuth,
    RequestDef,
    RequestSettings,
    to_plain,
)
from stelle.api.store import (
    COLLECTION_FILE,
    ENVIRONMENTS,
    FOLDER_FILE,
    MAX_DEPTH,
    SUFFIX,
    CollectionStore,
)
from stelle.api.yamlio import Document
from stelle.core import fileops
from stelle.core.errors import StelleError

MAX_FOLDER_DEPTH = MAX_DEPTH - 2
"""Folders a request can sit in: the collection and the file name take the other two."""


class ImportReport(BaseModel):
    format: str
    """postman, bruno, insomnia, openapi or curl."""
    collection: str
    """The collection's folder name."""
    new_collection: bool
    requests: list[str] = []
    """Each request brought in, as <collection>/<path>."""
    folders: list[str] = []
    environments: list[str] = []
    skipped: list[Skipped] = []
    """What wasn't brought in, and why."""
    credentials: list[SecretFound] = []
    """The secrets the imported requests use. Credentials the source held were replaced by
    these references: put each value in the secret store and set the hosts it may go to."""


@dataclass
class _File:
    path: Path
    model: FileModel


@dataclass
class _Request:
    path: str
    file: Path
    definition: RequestDef


@dataclass
class Layout:
    report: ImportReport
    collection_dir: Path
    files: list[_File] = field(default_factory=list[_File])
    requests: list[_Request] = field(default_factory=list[_Request])


def lay_out(
    draft: Draft,
    store: CollectionStore,
    into: str | None,
    credentials: list[SecretFound],
) -> Layout:
    if len(draft.requests()) > MAX_REQUESTS:
        raise failed(
            "The source", f"it has more than {MAX_REQUESTS} requests. Split it and import the parts"
        )
    if into is not None:
        store.collection(into)  # collection_not_found or invalid_collection_file
        name = into
        new = False
    else:
        root = store.root
        taken: set[str] = {p.name for p in root.iterdir()} if root.is_dir() else set()
        name = Names(taken).take(slug(draft.name, "imported"))
        new = True
    report = ImportReport(
        format=draft.format,
        collection=name,
        new_collection=new,
        skipped=list(draft.skipped),
        credentials=credentials,
    )
    collection_dir = store.root / name
    layout = Layout(report=report, collection_dir=collection_dir)

    top_order = _children(layout, draft.children, collection_dir, (), top=True)
    if new:
        layout.files.insert(
            0,
            _File(
                collection_dir / COLLECTION_FILE,
                CollectionFile(
                    # Always named, so the file is never empty.
                    name=draft.name or name,
                    base_url=draft.base_url,
                    auth=draft.auth,
                    variables=draft.variables,
                    settings=draft.settings,
                    order=top_order if top_order != sorted(top_order) else [],
                ),
            ),
        )
    else:
        _collection_left_out(draft, report)

    env_dir = collection_dir / ENVIRONMENTS
    env_names = Names()
    for env in draft.environments:
        env_name = env_names.take(slug(env.name, "environment"))
        file = env_dir / f"{env_name}{SUFFIX}"
        if file.exists():
            report.skipped.append(
                Skipped(
                    where=f"environment {env.name}",
                    what="the whole environment",
                    reason=f"{name} already has an environment called {env_name}",
                )
            )
            continue
        layout.files.append(
            _File(
                file,
                EnvironmentFile(
                    name=env.name if env.name != env_name else None, variables=env.variables
                ),
            )
        )
        report.environments.append(env_name)
    return layout


def _collection_left_out(draft: Draft, report: ImportReport) -> None:
    where = f"collection {report.collection}"
    if draft.base_url:
        report.skipped.append(
            Skipped(where=where, what="the base URL", reason="the collection keeps its own")
        )
    if not isinstance(draft.auth, NoAuth | InheritAuth):
        report.skipped.append(
            Skipped(
                where=where,
                what=f"{draft.auth.type} auth",
                reason="the collection keeps "
                "its own. Set it on the requests or a folder if they need it",
            )
        )
    if draft.variables:
        report.skipped.append(
            Skipped(
                where=where,
                what="variables " + ", ".join(sorted(draft.variables)),
                reason="the collection keeps its own. Add them to an environment if needed",
            )
        )
    if draft.settings != RequestSettings():
        report.skipped.append(
            Skipped(where=where, what="settings", reason="the collection keeps its own")
        )


def _flatten(nodes: list[DraftFolder | DraftRequest]) -> list[DraftRequest]:
    out: list[DraftRequest] = []
    for node in nodes:
        if isinstance(node, DraftRequest):
            out.append(node)
        else:
            out.extend(_flatten(node.children))
    return out


def _children(
    layout: Layout,
    nodes: list[DraftFolder | DraftRequest],
    folder: Path,
    trail: tuple[str, ...],
    *,
    top: bool,
) -> list[str]:
    report = layout.report
    names = Names({ENVIRONMENTS} if top else set())
    names.taken |= {COLLECTION_FILE.removesuffix(SUFFIX), FOLDER_FILE.removesuffix(SUFFIX)}
    order: list[str] = []
    if len(trail) >= MAX_FOLDER_DEPTH and any(isinstance(n, DraftFolder) for n in nodes):
        report.skipped.append(
            Skipped(
                where="/".join(trail),
                what="folders below this one",
                reason=f"folders go {MAX_FOLDER_DEPTH} deep at most; their requests are here",
            )
        )
        nodes = list(_flatten(nodes))
    for node in nodes:
        if isinstance(node, DraftRequest):
            stem = names.take(slug(node.slug or node.name, "request"))
            path = "/".join((report.collection, *trail, stem))
            file = folder / f"{stem}{SUFFIX}"
            if file.exists():
                report.skipped.append(
                    Skipped(
                        where=path,
                        what=f"the request {node.name}",
                        reason="a request is "
                        "already there. Import into a new collection, or move it first",
                    )
                )
                continue
            definition = node.request.model_copy(
                update={"name": node.name if node.name != stem else None}
            )
            layout.requests.append(_Request(path, file, definition))
            report.requests.append(path)
            order.append(stem)
        else:
            folder_name = names.take(slug(node.name, "folder"))
            child_dir = folder / folder_name
            child_trail = (*trail, folder_name)
            existed = child_dir.exists()
            index = len(layout.files)
            child_order = _children(layout, node.children, child_dir, child_trail, top=False)
            if not existed:
                layout.files.insert(
                    index,
                    _File(
                        child_dir / FOLDER_FILE,
                        FolderFile(
                            name=node.name if node.name != folder_name else None,
                            auth=node.auth,
                            variables=node.variables,
                            settings=node.settings,
                            order=child_order if child_order != sorted(child_order) else [],
                        ),
                    ),
                )
                report.folders.append("/".join((report.collection, *child_trail)))
            elif node.auth != INHERIT or node.variables or node.settings != RequestSettings():
                report.skipped.append(
                    Skipped(
                        where="/".join((report.collection, *child_trail)),
                        what="the folder's auth, variables and settings",
                        reason="the folder is already there and keeps its own",
                    )
                )
            order.append(folder_name)
    return order


def write(layout: Layout, store: CollectionStore) -> ImportReport:
    """Write the files. Requests that appeared since `lay_out` are skipped, not replaced."""
    report = layout.report
    if report.new_collection:
        if layout.collection_dir.exists():
            raise StelleError(
                "import_changed",
                f"collections/{report.collection} appeared while importing. Import again.",
            )
        layout.collection_dir.mkdir(parents=True)
    for item in layout.files:
        if item.path.exists():
            continue
        text = Document.new(to_plain(item.model)).render()
        if text:
            _write_file(item.path, text)
        else:
            item.path.parent.mkdir(parents=True, exist_ok=True)
    written: list[str] = []
    for request in layout.requests:
        if request.file.exists():
            report.skipped.append(
                Skipped(
                    where=request.path,
                    what="the request",
                    reason="a request appeared there while importing",
                )
            )
            continue
        store.save(request.path, request.definition)
        written.append(request.path)
    report.requests = written
    return report


def _write_file(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{random.token_hex(4)}.tmp")
    try:
        tmp.write_bytes(text.encode("utf-8"))
        fileops.replace(tmp, path)
    finally:
        fileops.unlink_quietly(tmp)
