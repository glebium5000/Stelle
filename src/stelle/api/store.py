"""The collections of a workspace, as files under `collections/`.

A collection is a folder with a `collection.yaml`. Requests are the other YAML
files in it, one per request, in folders as deep as you like. `folder.yaml`
sets auth, variables and order for a folder, and `environments/` at the top of
a collection holds one file per environment.

A request is named by its path, `stripe/customers/list-customers`, or by the
id in its file, which stays the same when the file moves.
"""

import difflib
import re
import secrets as random
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

from pydantic import BaseModel, JsonValue, ValidationError

from stelle.api.literals import restore_url
from stelle.api.models import (
    REQUEST_ID,
    CollectionFile,
    EnvironmentFile,
    FileModel,
    FolderFile,
    RequestDef,
    RequestFile,
    to_plain,
)
from stelle.api.yamlio import Document, invalid_file, merge_lines, read
from stelle.core import fileops
from stelle.core.errors import StelleError
from stelle.core.redact import REDACTED, Redactor
from stelle.core.workspace import STATE_DIR, Workspace

SUFFIX = ".yaml"
COLLECTION_FILE = "collection.yaml"
FOLDER_FILE = "folder.yaml"
ENVIRONMENTS = "environments"
MAX_DEPTH = 12
MAX_FILE_BYTES = 5 * 1024**2

_SEGMENT = re.compile(r"^[^\x00-\x1f\x7f/\\<>:\"|?*]{1,100}\Z")
_WINDOWS_DEVICES = frozenset(
    {"con", "prn", "aux", "nul"} | {f"{p}{n}" for p in ("com", "lpt") for n in "0123456789"}
)


class RequestInfo(BaseModel):
    id: str | None
    """The request's stable id. None for a file Stelle hasn't saved yet."""
    name: str
    path: str
    """How to refer to it: `<collection>/<folders>/<file name without .yaml>`."""
    method: str = "GET"
    url: str = ""
    error: str | None = None
    """Why the file can't be read, when it can't."""


class FolderInfo(BaseModel):
    name: str
    path: str
    folders: list["FolderInfo"] = []
    requests: list[RequestInfo] = []
    error: str | None = None


class CollectionInfo(BaseModel):
    name: str
    """The collection's folder name, which is how to refer to it."""
    title: str
    base_url: str = ""
    environments: list[str] = []
    folders: list[FolderInfo] = []
    requests: list[RequestInfo] = []
    error: str | None = None


@dataclass(frozen=True)
class Located:
    """Where a request is, or will be."""

    collection: str
    folders: tuple[str, ...]
    stem: str
    file: Path

    @property
    def path(self) -> str:
        return "/".join((self.collection, *self.folders, self.stem))


@dataclass(frozen=True)
class Loaded:
    """A request with everything it inherits from, outermost first."""

    located: Located
    request: RequestFile
    collection: CollectionFile
    folders: tuple[FolderFile, ...]


class Saved(BaseModel):
    path: str
    id: str
    created: bool
    changed: bool
    diff: str
    """The change as a unified diff. Empty when nothing changed."""


@dataclass
class _Cached:
    stamp: tuple[int, int]
    model: FileModel | None
    error: str | None = None


@dataclass
class CollectionStore:
    workspace: Workspace
    _cache: dict[Path, _Cached] = field(default_factory=dict[Path, _Cached])
    _lock: threading.Lock = field(default_factory=threading.Lock)

    @property
    def root(self) -> Path:
        return self.workspace.collections

    # Reading

    def names(self) -> list[str]:
        if not self.root.is_dir():
            return []
        return sorted(
            p.name
            for p in self.root.iterdir()
            if p.is_dir() and not p.name.startswith(".") and (p / COLLECTION_FILE).is_file()
        )

    def infos(self) -> list[CollectionInfo]:
        return [self.info(name) for name in self.names()]

    def info(self, name: str) -> CollectionInfo:
        folder = self._collection_dir(name)
        try:
            collection = self.collection(name)
        except StelleError as exc:
            return CollectionInfo(name=name, title=name, error=exc.message)
        tree = self._folder_info(folder, name, collection.order, top=True, depth=0)
        return CollectionInfo(
            name=name,
            title=collection.name or name,
            base_url=collection.base_url,
            environments=self.environment_names(name),
            folders=tree.folders,
            requests=tree.requests,
        )

    def collection(self, name: str) -> CollectionFile:
        return self._load(self._collection_dir(name) / COLLECTION_FILE, CollectionFile)

    def environment_names(self, collection: str) -> list[str]:
        folder = self._collection_dir(collection) / ENVIRONMENTS
        if not folder.is_dir():
            return []
        return sorted(p.stem for p in folder.glob(f"*{SUFFIX}") if p.is_file())

    def environment(self, collection: str, name: str) -> EnvironmentFile:
        _check_segment(name, f"{collection} environment {name}")
        path = self._collection_dir(collection) / ENVIRONMENTS / f"{name}{SUFFIX}"
        if not path.is_file():
            known = self.environment_names(collection)
            listed = f"It has {', '.join(known)}." if known else "It has none yet."
            raise StelleError(
                "environment_not_found",
                f"The collection {collection} has no environment called {name!r}. {listed}",
            )
        return self._load(path, EnvironmentFile)

    def locate(self, reference: str) -> Located:
        """Find a request by path or id. The file may not exist yet when it's a path."""
        if REQUEST_ID.match(reference):
            return self._by_id(reference)
        return self._by_path(reference)

    def load(self, reference: str) -> Loaded:
        located = self.locate(reference)
        if not located.file.is_file():
            raise StelleError(
                "request_not_found",
                f"There's no request at {located.path}. List what's there with "
                "api_list_collections.",
            )
        return self._loaded(located)

    def _loaded(self, located: Located) -> Loaded:
        request = self._load(located.file, RequestFile)
        collection = self.collection(located.collection)
        folders: list[FolderFile] = []
        folder = self._collection_dir(located.collection)
        for name in located.folders:
            folder = folder / name
            folder_file = folder / FOLDER_FILE
            folders.append(
                self._load(folder_file, FolderFile) if folder_file.is_file() else FolderFile()
            )
        return Loaded(located, request, collection, tuple(folders))

    # Writing

    def save(self, reference: str, definition: RequestDef) -> Saved:
        """Create or change one request file."""
        located, new_text, saved = self._prepare(reference, definition)
        if saved.changed:
            located.file.parent.mkdir(parents=True, exist_ok=True)
            tmp = located.file.with_name(f".{located.file.name}.{random.token_hex(4)}.tmp")
            try:
                tmp.write_bytes(new_text.encode("utf-8"))
                fileops.replace(tmp, located.file)
            finally:
                fileops.unlink_quietly(tmp)
            with self._lock:
                self._cache.pop(located.file, None)
        return saved

    def preview(self, reference: str, definition: RequestDef) -> Saved:
        """What `save` would do, without writing. A new request's id is made on saving, so
        the one in this diff is a stand-in."""
        return self._prepare(reference, definition)[2]

    def _prepare(self, reference: str, definition: RequestDef) -> tuple[Located, str, Saved]:
        located = self.locate(reference)
        _check_writable(located)
        label = self._label(located.file)
        fields = definition.model_dump()
        old_model: RequestFile | None = None
        if located.file.is_file():
            old_text = self._read_text(located.file)
            old = old_model = _validate(RequestFile, read(old_text, label), label)
            fields = _keep_hidden(fields, old.definition().model_dump(), label)
            new = RequestFile(id=old.id or new_request_id(), **fields)
            if new == old:
                return (
                    located,
                    old_text,
                    Saved(
                        path=located.path, id=new.id or "", created=False, changed=False, diff=""
                    ),
                )
            document = Document.parse(old_text, label)
            tidied = document.render()
            document.update(to_plain(old), to_plain(new))
            edited = document.render()
            # Three ways to write the change, from the one that touches least. The first
            # that reads back as the request is the one saved: an edit in place can go
            # wrong in a file with aliases or unusual indentation, and writing the file
            # afresh always works.
            candidates = (
                merge_lines(old_text, tidied, edited),
                edited,
                Document.new(to_plain(new)).render(),
            )
            new_text = next(
                text for text in candidates if text is not None and _reads_as(text, new, label)
            )
            created = False
        else:
            if not (self._collection_dir(located.collection) / COLLECTION_FILE).is_file():
                raise _no_collection(located.collection, self.names())
            old_text = ""
            new = RequestFile(id=new_request_id(), **_keep_hidden(fields, {}, label))
            new_text = Document.new(to_plain(new)).render()
            created = True
        diff = "".join(
            difflib.unified_diff(
                old_text.splitlines(keepends=True),
                new_text.splitlines(keepends=True),
                fromfile="/dev/null" if created else label,
                tofile=label,
            )
        )
        # The diff quotes the file. Hide what the core hides everywhere else: passwords and
        # tokens written out in full, in the old file or the new one.
        context: list[JsonValue] = [new.model_dump(mode="json")]
        if old_model is not None:
            context.append(old_model.model_dump(mode="json"))
        diff = Redactor().redact_text(diff, context)
        saved = Saved(path=located.path, id=new.id or "", created=created, changed=True, diff=diff)
        return located, new_text, saved

    # For `stelle.api.tree`, which moves, renames and deletes files

    def collection_dir(self, name: str) -> Path:
        """The folder of an existing collection. Raises `collection_not_found`."""
        return self._collection_dir(name)

    def label(self, path: Path) -> str:
        """The path as shown in messages: relative to the workspace."""
        return self._label(path)

    def read_text(self, path: Path) -> str:
        """A collection file's text, with the size and encoding checks every read gets."""
        return self._read_text(path)

    def forget(self) -> None:
        """Drop every parsed file, after files were moved or deleted."""
        with self._lock:
            self._cache.clear()

    # Internals

    def _collection_dir(self, name: str) -> Path:
        _check_segment(name, name)
        folder = self.root / name
        if not (folder / COLLECTION_FILE).is_file():
            raise _no_collection(name, self.names())
        return folder

    def _by_path(self, reference: str) -> Located:
        text = reference.strip().removesuffix(SUFFIX)
        parts = [p for p in text.replace("\\", "/").split("/")]
        if len(parts) < 2 or len(parts) > MAX_DEPTH:
            raise StelleError(
                "invalid_request_path",
                f"{reference!r} isn't a request. Name it as <collection>/<path>, like "
                "stripe/customers/list-customers, or by its id.",
            )
        for part in parts:
            _check_segment(part, reference)
        collection, *folders, stem = parts
        folder = self._collection_dir(collection)
        if (folders and folders[0] == ENVIRONMENTS) or f"{stem}{SUFFIX}" in (
            COLLECTION_FILE,
            FOLDER_FILE,
        ):
            raise StelleError(
                "invalid_request_path",
                f"{reference!r} names one of the collection's own files, not a request.",
            )
        file = folder.joinpath(*folders, f"{stem}{SUFFIX}")
        if not _inside(file, folder):
            raise StelleError(
                "invalid_request_path",
                f"{reference!r} leads outside the collection. Use a path inside it.",
            )
        return Located(collection, tuple(folders), stem, file)

    def _by_id(self, request_id: str) -> Located:
        found: list[Located] = []
        for collection in self.names():
            folder = self.root / collection
            for file in self._request_files(folder):
                cached = self._cached(file, RequestFile)
                if isinstance(cached.model, RequestFile) and cached.model.id == request_id:
                    relative = file.relative_to(folder)
                    found.append(Located(collection, relative.parts[:-1], relative.stem, file))
        if not found:
            raise StelleError(
                "request_not_found",
                f"No request has the id {request_id}. List what's there with api_list_collections.",
            )
        if len(found) > 1:
            paths = ", ".join(f.path for f in found)
            raise StelleError(
                "request_id_conflict",
                f"More than one request has the id {request_id}: {paths}. Refer to the one "
                "you mean by its path, and give the copy a new id or remove its id line.",
            )
        return found[0]

    def _request_files(self, collection_dir: Path) -> list[Path]:
        files: list[Path] = []
        stack = [(collection_dir, 0)]
        while stack:
            folder, depth = stack.pop()
            try:
                entries = sorted(folder.iterdir())
            except OSError:
                continue
            for entry in entries:
                if entry.name.startswith(".") or entry.is_symlink():
                    continue
                if entry.is_dir():
                    if depth == 0 and entry.name == ENVIRONMENTS:
                        continue
                    if depth + 1 < MAX_DEPTH:
                        stack.append((entry, depth + 1))
                elif entry.suffix == SUFFIX and entry.name not in (COLLECTION_FILE, FOLDER_FILE):
                    files.append(entry)
        return files

    def _folder_info(
        self, folder: Path, path: str, order: list[str], *, top: bool, depth: int
    ) -> FolderInfo:
        info = FolderInfo(name=folder.name, path=path)
        folders: dict[str, FolderInfo] = {}
        requests: dict[str, RequestInfo] = {}
        for entry in sorted(folder.iterdir()):
            if entry.name.startswith(".") or entry.is_symlink():
                continue
            if entry.is_dir():
                if (top and entry.name == ENVIRONMENTS) or depth + 1 >= MAX_DEPTH:
                    continue
                child_order: list[str] = []
                error: str | None = None
                title = entry.name
                if (entry / FOLDER_FILE).is_file():
                    cached = self._cached(entry / FOLDER_FILE, FolderFile)
                    if isinstance(cached.model, FolderFile):
                        child_order = cached.model.order
                        title = cached.model.name or entry.name
                    error = cached.error
                child = self._folder_info(
                    entry, f"{path}/{entry.name}", child_order, top=False, depth=depth + 1
                )
                child.name = title
                child.error = error
                folders[entry.name] = child
            elif entry.suffix == SUFFIX and entry.name not in (COLLECTION_FILE, FOLDER_FILE):
                cached = self._cached(entry, RequestFile)
                request_path = f"{path}/{entry.stem}"
                if isinstance(cached.model, RequestFile):
                    requests[entry.stem] = RequestInfo(
                        id=cached.model.id,
                        name=cached.model.name or entry.stem,
                        path=request_path,
                        method=cached.model.method,
                        url=cached.model.url,
                    )
                else:
                    requests[entry.stem] = RequestInfo(
                        id=None, name=entry.stem, path=request_path, error=cached.error
                    )
        rank = {name: index for index, name in enumerate(order)}
        info.folders = [folders[k] for k in sorted(folders, key=lambda k: (rank.get(k, 10**9), k))]
        info.requests = [
            requests[k] for k in sorted(requests, key=lambda k: (rank.get(k, 10**9), k))
        ]
        return info

    def _load[M: FileModel](self, path: Path, model: type[M]) -> M:
        cached = self._cached(path, model)
        if cached.model is None:
            raise StelleError("invalid_collection_file", cached.error or "")
        assert isinstance(cached.model, model)
        return cached.model.model_copy(deep=True)

    def _cached(self, path: Path, model: type[FileModel]) -> _Cached:
        """The parsed file, read again only when its size or modified time changes."""
        try:
            stat = path.stat()
        except OSError:
            return _Cached((0, 0), None, f"{self._label(path)} can't be read: it isn't there.")
        stamp = (stat.st_mtime_ns, stat.st_size)
        with self._lock:
            hit = self._cache.get(path)
        if (
            hit is not None
            and hit.stamp == stamp
            and (hit.model is None or type(hit.model) is model)
        ):
            return hit
        label = self._label(path)
        try:
            entry = _Cached(stamp, _validate(model, read(self._read_text(path), label), label))
        except StelleError as exc:
            entry = _Cached(stamp, None, exc.message)
        with self._lock:
            self._cache[path] = entry
        return entry

    def _read_text(self, path: Path) -> str:
        label = self._label(path)
        try:
            if path.stat().st_size > MAX_FILE_BYTES:
                raise invalid_file(label, f"it's over {MAX_FILE_BYTES // 1024**2} MB")
            return path.read_bytes().decode("utf-8")
        except UnicodeDecodeError:
            raise invalid_file(label, "it isn't UTF-8 text") from None
        except OSError as exc:
            raise invalid_file(label, exc.strerror or type(exc).__name__) from None

    def _label(self, path: Path) -> str:
        try:
            return path.relative_to(self.workspace.root).as_posix()
        except ValueError:
            return path.name


def new_request_id() -> str:
    return "req_" + random.token_hex(6)


def parse_model[M: FileModel](model: type[M], text: str, label: str) -> M:
    """A collection file's text read as `model`. Raises `invalid_collection_file`."""
    return _validate(model, read(text, label), label)


def check_segment(segment: str, reference: str) -> None:
    """Refuse a name that can't be a file or folder in a collection."""
    _check_segment(segment, reference)
    if segment.split(".")[0].casefold() in _WINDOWS_DEVICES:
        raise StelleError(
            "invalid_request_path", f"{segment!r} is a reserved name on Windows. Pick another name."
        )


def _validate[M: FileModel](model: type[M], data: object, label: str) -> M:
    try:
        return model.model_validate(data)
    except ValidationError as exc:
        # Locations and messages only, as the dispatcher does for arguments.
        problems = "; ".join(
            f"{'.'.join(str(p) for p in err['loc']) or 'the file'}: {err['msg']}"
            for err in exc.errors(include_url=False, include_input=False)[:5]
        )
        raise invalid_file(label, problems) from None


def _keep_hidden(new: dict[str, Any], old: dict[str, Any], label: str) -> dict[str, Any]:
    """`new` with every `[redacted]` replaced by the value the file has there.

    Action results hide passwords and tokens that aren't `secret:` references. A caller
    that reads a request, changes something else and saves it sends `[redacted]` back,
    and that must not overwrite the real value.
    """
    out: dict[str, Any] = {}
    for key, value in new.items():
        before = old.get(key)
        if isinstance(value, dict):
            nested = cast(dict[str, Any], before) if isinstance(before, dict) else {}
            out[key] = _keep_hidden(cast(dict[str, Any], value), nested, label)
        elif isinstance(value, list):
            rows = cast(list[Any], before) if isinstance(before, list) else []
            out[key] = _keep_hidden_rows(cast(list[Any], value), rows, label)
        elif key == "url" and isinstance(value, str) and f"={REDACTED}" in value:
            out[key] = restore_url(value, before if isinstance(before, str) else "")
            if f"={REDACTED}" in out[key]:
                raise StelleError(
                    "invalid_arguments",
                    f"{label}: the URL has a parameter set to {REDACTED}, and the file has "
                    "no value there to keep. Write it as {{secret:<name>}}.",
                )
        elif value == REDACTED:
            if not isinstance(before, str) or before == REDACTED:
                raise StelleError(
                    "invalid_arguments",
                    f"{label}: {key} is {REDACTED}, which is how Stelle shows a value it "
                    "hides, and the file has no value there to keep. Write it as "
                    "{{secret:<name>}}.",
                )
            out[key] = before
        else:
            out[key] = value
    return out


def _keep_hidden_rows(new: list[Any], old: list[Any], label: str) -> list[Any]:
    """Rows such as headers and query parameters, each `[redacted]` value taken from the
    file's row of the same name: the one at the same position if it has that name, else
    the first with it."""
    out: list[Any] = []
    for index, row in enumerate(new):
        if not isinstance(row, dict):
            out.append(row)
            continue
        row = cast(dict[str, Any], row)
        olds = [cast(dict[str, Any], r) for r in old if isinstance(r, dict)]
        named = [r for r in olds if r.get("name") == row.get("name")]
        at = (
            cast(dict[str, Any], old[index])
            if index < len(old) and isinstance(old[index], dict)
            else {}
        )
        before = at if at and at.get("name") == row.get("name") else (named[0] if named else {})
        out.append(_keep_hidden(row, before, label))
    return out


def _reads_as(text: str, expected: RequestFile, label: str) -> bool:
    try:
        return _validate(RequestFile, read(text, label), label) == expected
    except StelleError:
        return False


def _check_segment(segment: str, reference: str) -> None:
    bad = (
        not _SEGMENT.match(segment)
        or segment in (".", "..")
        or segment.startswith(".")
        or segment != segment.strip()
        or segment.endswith(".")
        or segment.casefold() == STATE_DIR
    )
    if bad:
        raise StelleError(
            "invalid_request_path",
            f"{reference!r} has a part that can't be a file or folder name. Use plain names "
            "separated by /, without leading dots.",
        )


def _check_writable(located: Located) -> None:
    for part in (*located.folders, located.stem):
        if part.split(".")[0].casefold() in _WINDOWS_DEVICES:
            raise StelleError(
                "invalid_request_path",
                f"{part!r} is a reserved name on Windows. Pick another name.",
            )
    folder = located.file.parent
    while not folder.exists():
        folder = folder.parent
    if folder.is_symlink() or located.file.is_symlink():
        raise StelleError(
            "invalid_request_path",
            f"{located.path} goes through a link. Save to a real folder in the collection.",
        )


def _inside(path: Path, folder: Path) -> bool:
    """Whether `path`, with links followed, is still inside `folder`."""
    return path.resolve().is_relative_to(folder.resolve())


def _no_collection(name: str, known: list[str]) -> StelleError:
    listed = f"This workspace has {', '.join(known)}." if known else "This workspace has none yet."
    return StelleError(
        "collection_not_found",
        f"There's no collection called {name!r}: no collections/{name}/collection.yaml. {listed}",
    )
