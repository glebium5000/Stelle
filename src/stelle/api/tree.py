"""Changing the shape of a collection: new collections and folders, renaming, moving,
reordering, duplicating and deleting requests and folders, and saving environments.

Order inside a folder lives in its `folder.yaml` (or the collection's `collection.yaml`
for the top level), so reordering touches one file. When a folder has no order, its
contents show by name and nothing is written. Files are edited the way request saves
edit them: untouched lines and comments stay as they were.
"""

import re
import secrets as random
import shutil
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from stelle.api.models import (
    CollectionFile,
    EnvironmentFile,
    FileModel,
    FolderFile,
    RequestFile,
    Variables,
    to_plain,
)
from stelle.api.store import (
    COLLECTION_FILE,
    ENVIRONMENTS,
    FOLDER_FILE,
    MAX_DEPTH,
    SUFFIX,
    CollectionStore,
    check_segment,
    parse_model,
)
from stelle.api.yamlio import Document, merge_lines
from stelle.core import fileops
from stelle.core.errors import StelleError

ItemKind = Literal["request", "folder"]


class TreeChange(BaseModel):
    """What a change to a collection did."""

    path: str
    """Where the item is now. For a delete, where it was."""
    kind: ItemKind | Literal["collection", "environment"]
    files_changed: list[str] = []
    """Files written, moved or removed, relative to the workspace."""
    requests_removed: int = 0


# Writing a file and keeping its layout


def write_model[M: FileModel](store: CollectionStore, path: Path, model: type[M], new: M) -> bool:
    """Write `new` to `path`, changing only the lines that differ. Returns False when the
    file already says the same."""
    label = store.label(path)
    if path.is_file():
        old_text = store.read_text(path)
        old = parse_model(model, old_text, label)
        if old == new:
            return False
        document = Document.parse(old_text, label)
        tidied = document.render()
        document.update(to_plain(old), to_plain(new))
        edited = document.render()
        candidates = (
            merge_lines(old_text, tidied, edited),
            edited,
            Document.new(to_plain(new)).render(),
        )
        text = next(t for t in candidates if t is not None and _reads_as(model, t, new, label))
    else:
        text = Document.new(to_plain(new)).render()
    _write_text(path, text)
    store.forget()
    return True


def _reads_as[M: FileModel](model: type[M], text: str, expected: M, label: str) -> bool:
    try:
        return parse_model(model, text, label) == expected
    except StelleError:
        return False


def _write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{random.token_hex(4)}.tmp")
    try:
        tmp.write_bytes(text.encode("utf-8"))
        fileops.replace(tmp, path)
    finally:
        fileops.unlink_quietly(tmp)


# Finding items


class _Item:
    """A request file or a folder inside a collection."""

    def __init__(self, store: CollectionStore, kind: ItemKind, path: str) -> None:
        parts = [p for p in path.strip().strip("/").replace("\\", "/").split("/")]
        if len(parts) < 2 or len(parts) > MAX_DEPTH:
            raise StelleError(
                "invalid_request_path",
                f"{path!r} isn't a {kind} in a collection. Name it as <collection>/<path>.",
            )
        for part in parts:
            check_segment(part, path)
        self.store = store
        self.kind: ItemKind = kind
        self.collection = parts[0]
        self.root = store.collection_dir(self.collection)
        self.parents = tuple(parts[1:-1])
        self.name = parts[-1]
        if not self.parents and self.name == ENVIRONMENTS:
            raise StelleError(
                "invalid_request_path", "environments holds the environments, not requests."
            )
        if kind == "request":
            if f"{self.name}{SUFFIX}" in (COLLECTION_FILE, FOLDER_FILE):
                raise StelleError(
                    "invalid_request_path",
                    f"{path!r} names one of the collection's own files, not a request.",
                )
            self.file = self.folder.joinpath(f"{self.name}{SUFFIX}")
        else:
            self.file = self.folder.joinpath(self.name)
        if not self.file.resolve().is_relative_to(self.root.resolve()):
            raise StelleError("invalid_request_path", f"{path!r} leads outside the collection.")

    @property
    def folder(self) -> Path:
        """The folder this item is in."""
        return self.root.joinpath(*self.parents)

    @property
    def path(self) -> str:
        return "/".join((self.collection, *self.parents, self.name))

    def exists(self) -> bool:
        if self.file.is_symlink():
            return False
        return self.file.is_file() if self.kind == "request" else self.file.is_dir()

    def must_exist(self) -> None:
        if not self.exists():
            code = "request_not_found" if self.kind == "request" else "folder_not_found"
            raise StelleError(code, f"There's no {self.kind} at {self.path}.")


def _folder_path(store: CollectionStore, path: str) -> tuple[str, tuple[str, ...], Path]:
    """A collection, or a folder in one, given as `<collection>` or `<collection>/<folders>`."""
    parts = [p for p in path.strip().strip("/").replace("\\", "/").split("/")]
    if not parts or not parts[0] or len(parts) > MAX_DEPTH:
        raise StelleError("invalid_request_path", f"{path!r} isn't a collection or folder.")
    for part in parts:
        check_segment(part, path)
    collection, *folders = parts
    root = store.collection_dir(collection)
    if folders and folders[0] == ENVIRONMENTS:
        raise StelleError(
            "invalid_request_path", "environments holds the environments, not requests."
        )
    folder = root.joinpath(*folders)
    if not folder.is_dir() or folder.is_symlink():
        raise StelleError("folder_not_found", f"There's no folder at {path}.")
    return collection, tuple(folders), folder


# Order


def _order_file(store: CollectionStore, collection: str, folders: tuple[str, ...]) -> Path:
    root = store.collection_dir(collection)
    return root / COLLECTION_FILE if not folders else root.joinpath(*folders, FOLDER_FILE)


def _read_order(store: CollectionStore, collection: str, folders: tuple[str, ...]) -> list[str]:
    file = _order_file(store, collection, folders)
    if not file.is_file():
        return []
    model = CollectionFile if not folders else FolderFile
    return list(parse_model(model, store.read_text(file), store.label(file)).order)


def _write_order(
    store: CollectionStore, collection: str, folders: tuple[str, ...], order: list[str]
) -> str | None:
    """Save a folder's order. Returns the file written, or None if nothing changed."""
    file = _order_file(store, collection, folders)
    if not folders:
        old_c = parse_model(CollectionFile, store.read_text(file), store.label(file))
        changed = write_model(
            store, file, CollectionFile, old_c.model_copy(update={"order": order})
        )
    else:
        old_f = (
            parse_model(FolderFile, store.read_text(file), store.label(file))
            if file.is_file()
            else FolderFile()
        )
        changed = write_model(store, file, FolderFile, old_f.model_copy(update={"order": order}))
    return store.label(file) if changed else None


def _shown_order(folder: Path, order: list[str]) -> tuple[list[str], list[str]]:
    """The folders and requests in a folder, in the order the tree shows them."""
    folders: list[str] = []
    requests: list[str] = []
    for entry in folder.iterdir():
        if entry.name.startswith(".") or entry.is_symlink():
            continue
        if entry.is_dir():
            folders.append(entry.name)
        elif entry.suffix == SUFFIX and entry.name not in (COLLECTION_FILE, FOLDER_FILE):
            requests.append(entry.stem)
    rank = {name: index for index, name in enumerate(order)}

    def key(name: str) -> tuple[int, str]:
        return (rank.get(name, 10**9), name)

    return sorted(folders, key=key), sorted(requests, key=key)


def _without(order: list[str], name: str) -> list[str]:
    return [n for n in order if n != name]


# Changes


def create_collection(
    store: CollectionStore, name: str, title: str | None, base_url: str
) -> TreeChange:
    check_segment(name, name)
    folder = store.root / name
    if folder.exists():
        raise StelleError("item_exists", f"collections/{name} already exists. Pick another name.")
    file = folder / COLLECTION_FILE
    write_model(store, file, CollectionFile, CollectionFile(name=title or name, base_url=base_url))
    return TreeChange(path=name, kind="collection", files_changed=[store.label(file)])


def create_folder(store: CollectionStore, parent: str, name: str, title: str | None) -> TreeChange:
    collection, folders, where = _folder_path(store, parent)
    check_segment(name, name)
    if not folders and name == ENVIRONMENTS:
        raise StelleError("invalid_request_path", "environments is kept for environments.")
    target = where / name
    if target.exists() or (where / f"{name}{SUFFIX}").exists():
        raise StelleError("item_exists", f"{parent}/{name} already exists. Pick another name.")
    target.mkdir()
    file = target / FOLDER_FILE
    write_model(store, file, FolderFile, FolderFile(name=title or name))
    changed = [store.label(file)]
    order = _read_order(store, collection, folders)
    if order:
        written = _write_order(store, collection, folders, [*order, name])
        changed += [written] if written else []
    return TreeChange(path=f"{parent}/{name}", kind="folder", files_changed=changed)


def slug(name: str) -> str:
    """A file name for a display name: lower case, words joined by hyphens."""
    text = re.sub(r"[^\w.-]+", "-", name.strip().lower()).strip("-.")
    return text[:100]


def rename(store: CollectionStore, kind: ItemKind, path: str, new_name: str) -> TreeChange:
    """Give an item a new display name, and its file a matching name when that's free."""
    title = new_name.strip()
    if not title:
        raise StelleError("invalid_name", "A name can't be empty.")
    item = _Item(store, kind, path)
    item.must_exist()
    changed: list[str] = []
    if kind == "request":
        old = parse_model(RequestFile, store.read_text(item.file), store.label(item.file))
        if write_model(store, item.file, RequestFile, old.model_copy(update={"name": title})):
            changed.append(store.label(item.file))
    else:
        meta = item.file / FOLDER_FILE
        old_f = (
            parse_model(FolderFile, store.read_text(meta), store.label(meta))
            if meta.is_file()
            else FolderFile()
        )
        if write_model(store, meta, FolderFile, old_f.model_copy(update={"name": title})):
            changed.append(store.label(meta))
    stem = slug(title)
    if stem and stem != item.name:
        try:
            check_segment(stem, stem)
        except StelleError:
            stem = ""
    if stem and stem != item.name and not _taken(item.folder, stem):
        target = item.folder / (f"{stem}{SUFFIX}" if kind == "request" else stem)
        item.file.rename(target)
        store.forget()
        changed.append(store.label(target))
        order = _read_order(store, item.collection, item.parents)
        if item.name in order:
            new_order = [stem if n == item.name else n for n in order]
            written = _write_order(store, item.collection, item.parents, new_order)
            changed += [written] if written else []
        new_path = "/".join((item.collection, *item.parents, stem))
    else:
        new_path = item.path
    return TreeChange(path=new_path, kind=kind, files_changed=changed)


def _taken(folder: Path, stem: str) -> bool:
    return (folder / stem).exists() or (folder / f"{stem}{SUFFIX}").exists()


def move(
    store: CollectionStore, kind: ItemKind, path: str, to: str, position: int | None
) -> TreeChange:
    """Move an item into another folder of the same collection, or to `position` among its
    kind in that folder. Moving within one folder reorders it."""
    item = _Item(store, kind, path)
    item.must_exist()
    collection, folders, target_dir = _folder_path(store, to)
    if collection != item.collection:
        raise StelleError(
            "invalid_move",
            "Requests and folders move only within their collection. To copy one to another "
            "collection, read it and save it there.",
        )
    if kind == "folder" and (folders[: len(item.parents) + 1] == (*item.parents, item.name)):
        raise StelleError("invalid_move", f"{item.path} can't go inside itself.")
    same_folder = folders == item.parents
    changed: list[str] = []
    if not same_folder:
        if _taken(target_dir, item.name):
            raise StelleError(
                "item_exists",
                f"{to}/{item.name} already exists. Rename one of them first.",
            )
        destination = target_dir / item.file.name
        item.file.rename(destination)
        store.forget()
        changed.append(store.label(destination))
        old_order = _read_order(store, item.collection, item.parents)
        if item.name in old_order:
            written = _write_order(
                store, item.collection, item.parents, _without(old_order, item.name)
            )
            changed += [written] if written else []
    order = _read_order(store, collection, folders)
    if position is not None or order:
        shown_folders, shown_requests = _shown_order(target_dir, order)
        siblings = shown_folders if kind == "folder" else shown_requests
        siblings = _without(siblings, item.name)
        at = len(siblings) if position is None else max(0, min(position, len(siblings)))
        siblings.insert(at, item.name)
        if kind == "folder":
            shown_folders = siblings
        else:
            shown_requests = siblings
        written = _write_order(store, collection, folders, [*shown_folders, *shown_requests])
        changed += [written] if written else []
    new_path = "/".join((collection, *folders, item.name))
    return TreeChange(path=new_path, kind=kind, files_changed=changed)


def duplicate(store: CollectionStore, path: str) -> TreeChange:
    """Copy a request next to the original, with a new id and "copy" in its name."""
    item = _Item(store, "request", path)
    item.must_exist()
    original = parse_model(RequestFile, store.read_text(item.file), store.label(item.file))
    stem = f"{item.name}-copy"
    n = 2
    while _taken(item.folder, stem):
        stem = f"{item.name}-copy-{n}"
        n += 1
    definition = original.definition()
    definition.name = f"{original.name or item.name} copy"
    new_path = "/".join((item.collection, *item.parents, stem))
    store.save(new_path, definition)
    changed = [store.label(item.folder / f"{stem}{SUFFIX}")]
    order = _read_order(store, item.collection, item.parents)
    if order:
        folders_shown, shown = _shown_order(item.folder, order)
        shown = _without(shown, stem)
        shown.insert(shown.index(item.name) + 1 if item.name in shown else len(shown), stem)
        written = _write_order(store, item.collection, item.parents, [*folders_shown, *shown])
        changed += [written] if written else []
    return TreeChange(path=new_path, kind="request", files_changed=changed)


def delete(store: CollectionStore, kind: ItemKind, path: str) -> TreeChange:
    item = _Item(store, kind, path)
    item.must_exist()
    changed = [store.label(item.file)]
    if kind == "request":
        removed = 1
        item.file.unlink()
    else:
        removed = sum(
            1
            for f in item.file.rglob(f"*{SUFFIX}")
            if f.name != FOLDER_FILE and not f.name.startswith(".")
        )
        shutil.rmtree(item.file)
    store.forget()
    order = _read_order(store, item.collection, item.parents)
    if item.name in order:
        written = _write_order(store, item.collection, item.parents, _without(order, item.name))
        changed += [written] if written else []
    return TreeChange(path=item.path, kind=kind, files_changed=changed, requests_removed=removed)


# Environments


def _environment_file(store: CollectionStore, collection: str, name: str) -> Path:
    check_segment(name, name)
    return store.collection_dir(collection) / ENVIRONMENTS / f"{name}{SUFFIX}"


def save_environment(
    store: CollectionStore,
    collection: str,
    name: str,
    title: str | None,
    variables: dict[str, str],
    rename_to: str | None = None,
) -> TreeChange:
    """Create or change an environment. Values are written as given, so a secret is
    stored as its {{secret:name}} reference."""
    file = _environment_file(store, collection, name)
    changed: list[str] = []
    final = name
    if rename_to and rename_to != name:
        target = _environment_file(store, collection, rename_to)
        if target.exists():
            raise StelleError(
                "item_exists", f"{collection} already has an environment called {rename_to}."
            )
        if file.is_file():
            file.rename(target)
            store.forget()
            changed.append(store.label(target))
        file = target
        final = rename_to
    old = (
        parse_model(EnvironmentFile, store.read_text(file), store.label(file))
        if file.is_file()
        else EnvironmentFile()
    )
    new = old.model_copy(update={"name": title or None, "variables": variables})
    new = EnvironmentFile.model_validate(new.model_dump())
    if write_model(store, file, EnvironmentFile, new) and store.label(file) not in changed:
        changed.append(store.label(file))
    return TreeChange(path=f"{collection}/{final}", kind="environment", files_changed=changed)


def delete_environment(store: CollectionStore, collection: str, name: str) -> TreeChange:
    file = _environment_file(store, collection, name)
    if not file.is_file():
        raise StelleError(
            "environment_not_found", f"{collection} has no environment called {name}."
        )
    file.unlink()
    store.forget()
    return TreeChange(
        path=f"{collection}/{name}", kind="environment", files_changed=[store.label(file)]
    )


class EnvironmentDef(BaseModel):
    """An environment as the editor sends it."""

    title: str | None = Field(default=None, max_length=200)
    variables: Variables = {}
