"""Bruno collections: a folder with `bruno.json`, `.bru` request files and environments.

The `.bru` reader follows Bruno's own grammar (packages/bruno-lang/v2):

- A block is a name and `{` on one line, and ends at a `}` alone at the start of a line.
- Dictionary blocks hold `key: value` lines. The first colon splits key from value,
  `~` before a key turns the entry off, and a value of `'''` starts text that runs to a
  line holding only `'''`, with four spaces of indent taken off each line.
- Text blocks (`body:json`, `script:pre-request`, `docs` and the like) hold raw text
  with two spaces of indent taken off each line.
- `vars:secret [a, b]` in an environment lists variables whose values Bruno keeps
  outside the file.

Mapping:

- Folders become folders, ordered by `seq` in their `folder.bru`, then by name.
  Requests are ordered by `seq` in their `meta`.
- Headers set on the collection or a folder are added to each request inside, since
  Stelle folders don't hold headers.
- `vars:pre-request` become variables of the request, folder or collection. Scripts,
  tests, assertions and `vars:post-response` are reported, not converted.
- `params:path` turn `:name` in the URL into `{{name}}`.
"""

import contextlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from stelle.api.importers.common import path_parameters, templates
from stelle.api.importers.common import variables as checked_variables
from stelle.api.importers.draft import Draft, DraftEnvironment, DraftFolder, DraftRequest
from stelle.api.importers.loading import MAX_BYTES, failed, parse_json
from stelle.api.models import (
    INHERIT,
    NO_BODY,
    ApiKeyAuth,
    Auth,
    BasicAuth,
    BearerAuth,
    BinaryBody,
    Body,
    DigestAuth,
    FormBody,
    GraphQLBody,
    JsonBody,
    MultipartBody,
    NoAuth,
    Part,
    RequestDef,
    RequestSettings,
    Row,
    TextBody,
)

MAX_FILES = 10_000
TEXT_BLOCKS = frozenset(
    {
        "body", "body:json", "body:text", "body:xml", "body:sparql", "body:graphql",
        "body:graphql:vars", "script:pre-request", "script:post-response", "tests", "docs",
        "example",
    }
)  # fmt: skip
METHODS = ("get", "post", "put", "delete", "patch", "options", "head", "connect", "trace")
_OPEN = re.compile(r"^([A-Za-z][A-Za-z0-9:_-]*)\s*\{\s*$")
_LIST = re.compile(r"^([A-Za-z][A-Za-z0-9:_-]*)\s*\[(.*)$")
_ANNOTATION = re.compile(r"^\s*@[A-Za-z]+\(.*\)\s*$")


@dataclass
class Entry:
    name: str
    value: str
    enabled: bool = True


@dataclass
class BruFile:
    dicts: dict[str, list[Entry]] = field(default_factory=dict[str, list[Entry]])
    texts: dict[str, str] = field(default_factory=dict[str, str])
    lists: dict[str, list[str]] = field(default_factory=dict[str, list[str]])

    def get(self, block: str, key: str, default: str = "") -> str:
        for entry in self.dicts.get(block, []):
            if entry.name == key and entry.enabled:
                return entry.value
        return default


def parse_bru(text: str, label: str) -> BruFile:
    out = BruFile()
    lines = text.replace("\r\n", "\n").split("\n")
    i = 0
    while i < len(lines):
        line = lines[i]
        if not line.strip():
            i += 1
            continue
        opened = _OPEN.match(line.rstrip())
        listed = _LIST.match(line.strip())
        if opened:
            name = opened.group(1)
            start = i + 1
            j = start
            while j < len(lines) and lines[j].rstrip() != "}":
                j += 1
            if j >= len(lines):
                raise failed(label, f"line {i + 1}: the block {name} isn't closed with a }}")
            body = lines[start:j]
            if name in TEXT_BLOCKS:
                out.texts[name] = "\n".join(b[2:] if b.startswith("  ") else b for b in body).strip(
                    "\n"
                )
            else:
                out.dicts[name] = _entries(body, label, start)
            i = j + 1
        elif listed:
            name, rest = listed.group(1), listed.group(2)
            collected = rest
            j = i
            while "]" not in collected:
                j += 1
                if j >= len(lines):
                    raise failed(label, f"line {i + 1}: the list {name} isn't closed with a ]")
                collected += "," + lines[j]
            inside = collected.split("]", 1)[0]
            out.lists[name] = [w.strip() for w in inside.split(",") if w.strip()]
            i = j + 1
        elif re.match(r"^[A-Za-z]+\s*:", line):
            # A top-level `color: x` line in an environment file.
            i += 1
        else:
            raise failed(label, f"line {i + 1}: a block should start here, like `get {{`")
    return out


def _entries(lines: list[str], label: str, first_line: int) -> list[Entry]:
    entries: list[Entry] = []
    i = 0
    while i < len(lines):
        raw = lines[i]
        stripped = raw.strip()
        i += 1
        if not stripped or _ANNOTATION.match(stripped):
            continue
        enabled = True
        if stripped.startswith("~"):
            enabled = False
            stripped = stripped[1:]
        if stripped.startswith('"'):
            match = re.match(r'^"((?:[^"\\]|\\.)*)"\s*:(.*)$', stripped)
            if not match:
                raise failed(label, f"line {first_line + i}: a quoted key isn't closed")
            name = match.group(1).replace('\\"', '"')
            value = match.group(2).strip()
        else:
            name, colon, value = stripped.partition(":")
            if not colon:
                raise failed(label, f"line {first_line + i}: an entry needs a colon after its key")
            name = name.strip()
            value = value.strip()
        if value == "'''":
            collected: list[str] = []
            while i < len(lines) and lines[i].strip() != "'''":
                collected.append(lines[i][4:] if lines[i].startswith("    ") else lines[i].strip())
                i += 1
            if i >= len(lines):
                raise failed(label, f"line {first_line + i}: text started with ''' isn't closed")
            i += 1
            value = "\n".join(collected)
        entries.append(Entry(name, value, enabled))
    return entries


# The collection folder


@dataclass
class _Walk:
    root: Path
    label: str
    draft: Draft
    ignore: set[str]
    total: int = 0
    files: int = 0
    has_file_paths: bool = False

    def read(self, path: Path) -> str:
        relative = path.relative_to(self.root).as_posix()
        label = f"{self.label}/{relative}"
        try:
            data = path.read_bytes()
        except OSError as exc:
            raise failed(label, f"it can't be read ({exc.strerror or 'error'})") from None
        self.total += len(data)
        self.files += 1
        if self.total > MAX_BYTES:
            raise failed(self.label, "its files add up to more than 20 MB")
        if self.files > MAX_FILES:
            raise failed(self.label, f"it has more than {MAX_FILES} files")
        try:
            return data.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise failed(label, f"byte {exc.start} isn't UTF-8 text") from None

    def file_label(self, path: Path) -> str:
        return f"{self.label}/{path.relative_to(self.root).as_posix()}"


def import_bruno(folder: Path, label: str) -> Draft:
    config_file = folder / "bruno.json"
    if not config_file.is_file():
        raise failed(
            label,
            "there's no bruno.json in it, so it isn't a Bruno collection. "
            "Point at the folder that holds bruno.json",
        )
    draft = Draft(format="bruno", name=folder.name)
    walk = _Walk(folder, label, draft, set())
    config = parse_json(walk.read(config_file), f"{label}/bruno.json")
    if isinstance(config, dict):
        draft.name = str(config.get("name") or folder.name)
        ignore = config.get("ignore")
        if isinstance(ignore, list):
            walk.ignore = {str(i) for i in ignore}
    walk.ignore |= {"node_modules", ".git", "environments"}

    headers: list[Row] = []
    collection_file = folder / "collection.bru"
    if collection_file.is_file():
        bru = parse_bru(walk.read(collection_file), walk.file_label(collection_file))
        headers = _rows(bru, "headers", draft, "the collection")
        mode = bru.get("auth", "mode", "none")
        auth = _auth(bru, mode, draft, "the collection")
        draft.auth = NoAuth(type="none") if auth == INHERIT else auth
        draft.variables = _vars(bru, draft, "the collection")
        _skip_extras(bru, draft, "the collection")

    draft.children = _folder(walk, folder, headers, [], top=True)
    if walk.has_file_paths:
        draft.skip(
            "the collection",
            "file paths as Bruno wrote them",
            "they're kept as they "
            "are, relative to the Bruno folder. Copy the files into the workspace and fix "
            "the paths before sending",
        )

    env_dir = folder / "environments"
    if env_dir.is_dir():
        for env_file in sorted(env_dir.glob("*.bru")):
            if env_file.is_symlink():
                continue
            bru = parse_bru(walk.read(env_file), walk.file_label(env_file))
            name = env_file.stem
            where = f"environment {name}"
            pairs = [(e.name, e.value) for e in bru.dicts.get("vars", []) if e.enabled]
            for secret in bru.lists.get("vars:secret", []):
                secret = secret.lstrip("~")
                draft.mark(name, secret)
                if all(secret != n for n, _ in pairs):
                    pairs.append((secret, ""))
            for key in bru.dicts:
                if key.startswith("vars:externalsecrets"):
                    draft.skip(where, "external secrets", "Stelle reads secrets from its own store")
            variables = checked_variables(pairs, draft, where)
            draft.environments.append(DraftEnvironment(name=name, variables=variables))
    return draft


def _folder(
    walk: _Walk, folder: Path, headers: list[Row], trail: list[str], *, top: bool
) -> list[DraftFolder | DraftRequest]:
    folders: list[tuple[float, str, DraftFolder]] = []
    requests: list[tuple[float, str, DraftRequest]] = []
    for entry in sorted(folder.iterdir()):
        if entry.name.startswith(".") or entry.is_symlink():
            continue
        if entry.is_dir():
            if entry.name in walk.ignore and (top or entry.name != "environments"):
                continue
            draft_folder = DraftFolder(name=entry.name)
            seq = float("inf")
            child_headers = headers
            folder_file = entry / "folder.bru"
            where = "/".join([*trail, entry.name])
            if folder_file.is_file():
                bru = parse_bru(walk.read(folder_file), walk.file_label(folder_file))
                draft_folder.name = bru.get("meta", "name") or entry.name
                seq = _seq(bru)
                child_headers = headers + _rows(bru, "headers", walk.draft, where)
                draft_folder.auth = _auth(
                    bru, bru.get("auth", "mode", "inherit"), walk.draft, f"folder {where}"
                )
                draft_folder.variables = _vars(bru, walk.draft, f"folder {where}")
                _skip_extras(bru, walk.draft, f"folder {where}")
            draft_folder.children = _folder(
                walk, entry, child_headers, [*trail, draft_folder.name], top=False
            )
            folders.append((seq, entry.name, draft_folder))
        elif entry.suffix == ".bru" and entry.name not in ("collection.bru", "folder.bru"):
            request = _request(walk, entry, headers, trail)
            if request is not None:
                requests.append(request)
    folders.sort(key=lambda item: (item[0], item[1]))
    requests.sort(key=lambda item: (item[0], item[1]))
    return [f for _, _, f in folders] + [r for _, _, r in requests]


def _seq(bru: BruFile) -> float:
    try:
        return float(bru.get("meta", "seq"))
    except ValueError:
        return float("inf")


def _request(
    walk: _Walk, file: Path, headers: list[Row], trail: list[str]
) -> tuple[float, str, DraftRequest] | None:
    draft = walk.draft
    label = walk.file_label(file)
    bru = parse_bru(walk.read(file), label)
    name = bru.get("meta", "name") or file.stem
    where = "/".join([*trail, name])
    kind = bru.get("meta", "type", "http")
    if kind not in ("http", "graphql"):
        draft.skip(where, f"the {kind} request", "Stelle sends HTTP requests only")
        return None
    method_block = next((m for m in (*METHODS, "http") if m in bru.dicts), None)
    if method_block is None:
        raise failed(label, "it has no method block, such as get { url: ... }")
    method = bru.get(method_block, "method", "GET") if method_block == "http" else method_block
    url = _t(bru.get(method_block, "url"), draft, where)
    url, query = _query(url, bru, draft, where)
    url, names = path_parameters(url, ":")
    path_values = {e.name: e.value for e in bru.dicts.get("params:path", []) if e.enabled}
    variables = {n: _t(path_values.get(n, ""), draft, where) for n in names}
    variables |= _vars(bru, draft, where)
    body = _body(bru, bru.get(method_block, "body", "none"), walk, where)
    auth = _auth(bru, bru.get(method_block, "auth", "inherit"), draft, where)
    settings = RequestSettings()
    timeout = bru.get("settings", "timeout")
    if timeout.isdigit() and int(timeout) > 0:
        settings.timeout_seconds = min(3600, int(timeout) / 1000)
    follow = bru.get("settings", "followRedirects")
    if follow in ("true", "false"):
        settings.follow_redirects = follow == "true"
    redirects = bru.get("settings", "maxRedirects")
    if redirects.isdigit():
        settings.max_redirects = min(50, int(redirects))
    _skip_extras(bru, draft, where)
    request = RequestDef(
        method=method.upper(),
        url=url,
        query=query,
        headers=headers + _rows(bru, "headers", draft, where),
        body=body,
        auth=auth,
        variables=variables,
        settings=settings,
    )
    return _seq(bru), file.name, DraftRequest(name=name, request=request)


def _t(value: str, draft: Draft, where: str) -> str:
    if "process.env." in value:
        draft.skip(
            where,
            "{{process.env...}} variables",
            "Stelle doesn't read the shell's environment; define them in an environment",
        )
    return templates(value, draft, where)


def _rows(bru: BruFile, block: str, draft: Draft, where: str) -> list[Row]:
    return [
        Row(name=e.name, value=_t(e.value, draft, where), enabled=e.enabled)
        for e in bru.dicts.get(block, [])
    ]


def _query(url: str, bru: BruFile, draft: Draft, where: str) -> tuple[str, list[Row]]:
    block = "params:query" if "params:query" in bru.dicts else "query"
    if block in bru.dicts:
        # Bruno keeps the query in the URL and in the block. The block also has the
        # rows that are turned off, so it's the one to keep.
        return url.split("?", 1)[0], _rows(bru, block, draft, where)
    from stelle.api.importers.common import split_query

    return split_query(url)


def _vars(bru: BruFile, draft: Draft, where: str) -> dict[str, str]:
    pairs = [
        (e.name.lstrip("@"), e.value) for e in bru.dicts.get("vars:pre-request", []) if e.enabled
    ]
    return checked_variables(pairs, draft, where)


def _skip_extras(bru: BruFile, draft: Draft, where: str) -> None:
    for name, what in (
        ("script:pre-request", "the pre-request script"),
        ("script:post-response", "the post-response script"),
        ("tests", "the tests"),
    ):
        if bru.texts.get(name, "").strip():
            draft.skip(where, what, "Stelle doesn't run Bruno's JavaScript")
    if bru.dicts.get("assert"):
        draft.skip(where, "the assertions", "Stelle doesn't have assertions yet")
    if bru.dicts.get("vars:post-response"):
        draft.skip(
            where,
            "the post-response variables",
            "they're set from a response, which Stelle doesn't do yet",
        )


def _auth(bru: BruFile, mode: str, draft: Draft, where: str) -> Auth:
    def get(key: str) -> str:
        return _t(bru.get(f"auth:{mode}", key), draft, where)

    match mode:
        case "inherit":
            return INHERIT
        case "none":
            return NoAuth(type="none")
        case "bearer":
            return BearerAuth(type="bearer", token=get("token"))
        case "basic":
            return BasicAuth(type="basic", username=get("username"), password=get("password"))
        case "digest":
            return DigestAuth(type="digest", username=get("username"), password=get("password"))
        case "apikey":
            place = "query" if get("placement").lower().startswith("query") else "header"
            return ApiKeyAuth(
                type="api_key", key=get("key") or "X-API-Key", value=get("value"), add_to=place
            )
        case "oauth2" | "awsv4":
            draft.skip(
                where, f"{mode} auth", "Stelle adds it in STL-12; there's no auth until then"
            )
            return NoAuth(type="none")
        case _:
            draft.skip(where, f"{mode} auth", "Stelle doesn't have it; there's no auth")
            return NoAuth(type="none")


_FILE = re.compile(r"^@file\((.*?)\)(?:\s*@contentType\((.*?)\))?\s*$")


def _body(bru: BruFile, mode: str, walk: _Walk, where: str) -> Body:
    draft = walk.draft

    def text_of(block: str) -> str:
        return _t(bru.texts.get(block, ""), draft, where)

    match mode:
        case "none" | "":
            return NO_BODY
        case "json":
            return JsonBody(type="json", content=text_of("body:json") or text_of("body"))
        case "text":
            return TextBody(type="text", content=text_of("body:text"))
        case "xml":
            return TextBody(
                type="text", content=text_of("body:xml"), content_type="application/xml"
            )
        case "sparql":
            return TextBody(
                type="text", content=text_of("body:sparql"), content_type="application/sparql-query"
            )
        case "graphql":
            variables = text_of("body:graphql:vars")
            if variables.strip():
                with contextlib.suppress(ValueError):
                    json.loads(variables)
            return GraphQLBody(type="graphql", query=text_of("body:graphql"), variables=variables)
        case "formUrlEncoded":
            return FormBody(type="form", fields=_rows(bru, "body:form-urlencoded", draft, where))
        case "multipartForm":
            parts: list[Part] = []
            for entry in bru.dicts.get("body:multipart-form", []):
                match_file = _FILE.match(entry.value)
                if match_file:
                    paths = [p for p in match_file.group(1).split("|") if p]
                    if not paths:
                        continue
                    if len(paths) > 1:
                        draft.skip(
                            where,
                            f"{len(paths) - 1} more files in the part {entry.name}",
                            "a Stelle part holds one file",
                        )
                    walk.has_file_paths = True
                    parts.append(
                        Part(
                            name=entry.name,
                            file=paths[0],
                            content_type=match_file.group(2) or None,
                            enabled=entry.enabled,
                        )
                    )
                else:
                    value = re.sub(r"\s*@contentType\((.*?)\)\s*$", "", entry.value)
                    parts.append(
                        Part(name=entry.name, value=_t(value, draft, where), enabled=entry.enabled)
                    )
            return MultipartBody(type="multipart", parts=parts)
        case "file":
            chosen = [e for e in bru.dicts.get("body:file", []) if e.enabled] or bru.dicts.get(
                "body:file", []
            )
            for entry in chosen:
                match_file = _FILE.match(entry.value)
                if match_file and match_file.group(1):
                    walk.has_file_paths = True
                    return BinaryBody(
                        type="binary",
                        file=match_file.group(1).split("|")[0],
                        content_type=match_file.group(2) or "application/octet-stream",
                    )
            draft.skip(where, "the file body", "it names no file")
            return NO_BODY
        case _:
            draft.skip(where, f"the {mode} body", "Stelle doesn't have that body type")
            return NO_BODY
