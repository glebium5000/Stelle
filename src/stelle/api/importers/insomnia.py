"""Insomnia exports: v4 JSON (`__export_format: 4`) and v5 YAML
(`type: collection.insomnia.rest/5.0`).

- Request groups become folders. Requests keep Insomnia's order (`metaSortKey`, or
  `meta.sortKey` in v5).
- The base environment becomes the collection's variables. Each sub-environment
  becomes an environment. A folder's own environment becomes its variables. Nested
  values are flattened with dots, so `{{ _.api.url }}` becomes `{{api.url}}`.
- `{{ _.name }}` becomes `{{name}}`. Template tags such as `{% response %}` come from
  Insomnia and its plugins; they're reported and left as text.
- Headers on folders are added to each request inside, since Stelle folders don't hold
  headers.
- gRPC, WebSocket and Socket.IO requests, tests, scripts and OAuth 2.0 and AWS IAM auth
  are reported, not converted.
"""

import json
import re
from typing import cast

from stelle.api.importers.common import Path, Reader, flag, split_query, text
from stelle.api.importers.common import templates as postman_templates
from stelle.api.importers.common import variables as checked_variables
from stelle.api.importers.draft import Draft, DraftEnvironment, DraftFolder, DraftRequest
from stelle.api.importers.loading import Data, failed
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

_UNDERSCORE = re.compile(r"\{\{\s*_\.([A-Za-z_][A-Za-z0-9_.-]*)\s*\}\}")
_BRACKET = re.compile(r"\{\{\s*_\[\s*['\"]([^'\"]+)['\"]\s*\]\s*\}\}")
_TAG = re.compile(r"\{%.*?%\}", re.DOTALL)
_SKIPPED_TYPES = {
    "grpc_request": "gRPC requests",
    "websocket_request": "WebSocket requests",
    "websocket_payload": "WebSocket messages",
    "socketio_request": "Socket.IO requests",
    "socketio_payload": "Socket.IO messages",
    "mcp_request": "MCP requests",
    "unit_test_suite": "test suites",
    "unit_test": "tests",
    "api_spec": "the API spec",
    "proto_file": "proto files",
    "proto_directory": "proto folders",
    "mock": "mock servers",
    "mock_route": "mock routes",
    "cookie_jar": "the cookie jar",
}


def is_v4(data: Data) -> bool:
    return isinstance(data, dict) and ("__export_format" in data or data.get("_type") == "export")


def is_v5(data: Data) -> bool:
    return (
        isinstance(data, dict) and text(data.get("type")).split("/")[0].endswith("insomnia.rest")
    ) or (isinstance(data, dict) and text(data.get("type")).startswith("mcpClient.insomnia"))


class _Importer:
    def __init__(self, label: str, draft: Draft) -> None:
        self.read = Reader(label)
        self.draft = draft

    def t(self, value: Data, where: str) -> str:
        out = _BRACKET.sub(lambda m: "{{" + m.group(1) + "}}", text(value))
        out = _UNDERSCORE.sub(lambda m: "{{" + m.group(1) + "}}", out)
        if _TAG.search(out):
            for item in self.draft.skipped:
                if item.what.startswith("template tags"):
                    break
            else:
                self.draft.skip(
                    where,
                    "Insomnia template tags, written {% ... %}",
                    "they come from Insomnia and its plugins; they're left as text",
                )
        return postman_templates(out, self.draft, where)

    def request(
        self, item: dict[str, Data], path: Path, where: str, headers: list[Row]
    ) -> RequestDef:
        url, query = split_query(self.t(item.get("url"), where))
        for _, parameter in self.read.mappings(item.get("parameters"), [*path, "parameters"]):
            query.append(
                Row(
                    name=self.t(parameter.get("name"), where),
                    value=self.t(parameter.get("value"), where),
                    enabled=not flag(parameter.get("disabled")),
                )
            )
        own_headers = [
            Row(
                name=self.t(h.get("name"), where),
                value=self.t(h.get("value"), where),
                enabled=not flag(h.get("disabled")),
            )
            for _, h in self.read.mappings(item.get("headers"), [*path, "headers"])
        ]
        body = self.body(item.get("body"), [*path, "body"], where)
        auth, extra = self.auth(item.get("authentication"), [*path, "authentication"], where)
        settings = RequestSettings()
        follow = text(item.get("settingFollowRedirects"))
        raw_settings = item.get("settings")
        if isinstance(raw_settings, dict):
            follow = text(raw_settings.get("followRedirects")) or follow
        if follow in ("on", "off"):
            settings.follow_redirects = follow == "on"
        scripts = item.get("scripts")
        script_texts = [text(item.get("preRequestScript")), text(item.get("afterResponseScript"))]
        if isinstance(scripts, dict):
            script_texts += [text(scripts.get("preRequest")), text(scripts.get("afterResponse"))]
        if any(s.strip() for s in script_texts):
            self.draft.skip(where, "the scripts", "Stelle doesn't run Insomnia's JavaScript")
        return RequestDef(
            method=(text(item.get("method")) or "GET").upper(),
            url=url,
            query=query,
            headers=headers + own_headers + extra,
            body=body,
            auth=auth,
            settings=settings,
        )

    def body(self, value: Data, path: Path, where: str) -> Body:
        if not isinstance(value, dict):
            return NO_BODY
        mime = text(value.get("mimeType")).split(";")[0].strip().lower()
        content = self.t(value.get("text"), where)
        if mime == "application/x-www-form-urlencoded":
            return FormBody(
                type="form",
                fields=[
                    Row(
                        name=self.t(p.get("name"), where),
                        value=self.t(p.get("value"), where),
                        enabled=not flag(p.get("disabled")),
                    )
                    for _, p in self.read.mappings(value.get("params"), [*path, "params"])
                ],
            )
        if mime == "multipart/form-data":
            parts: list[Part] = []
            for _, p in self.read.mappings(value.get("params"), [*path, "params"]):
                name = self.t(p.get("name"), where)
                enabled = not flag(p.get("disabled"))
                if text(p.get("type")) == "file":
                    file = text(p.get("fileName"))
                    if not file:
                        self.draft.skip(where, f"the file part {name}", "it names no file")
                        continue
                    parts.append(Part(name=name, file=file, enabled=enabled))
                else:
                    parts.append(
                        Part(name=name, value=self.t(p.get("value"), where), enabled=enabled)
                    )
            return MultipartBody(type="multipart", parts=parts)
        if mime == "application/graphql":
            try:
                loaded: object = json.loads(content) if content.strip() else {}
            except ValueError:
                loaded = {"query": content}
            parsed = (
                cast(dict[str, Data], loaded) if isinstance(loaded, dict) else {"query": content}
            )
            variables = parsed.get("variables")
            return GraphQLBody(
                type="graphql",
                query=text(parsed.get("query")),
                variables=""
                if variables in (None, {}, "")
                else (
                    variables
                    if isinstance(variables, str)
                    else json.dumps(variables, indent=2, ensure_ascii=False)
                ),
                operation_name=text(parsed.get("operationName")) or None,
            )
        file_name = text(value.get("fileName"))
        if file_name:
            return BinaryBody(
                type="binary", file=file_name, content_type=mime or "application/octet-stream"
            )
        if not mime and not content:
            return NO_BODY
        if mime == "application/json" or mime.endswith("+json"):
            return JsonBody(type="json", content=content)
        return TextBody(type="text", content=content, content_type=mime or "text/plain")

    def auth(self, value: Data, path: Path, where: str) -> tuple[Auth, list[Row]]:
        if not isinstance(value, dict) or not value.get("type"):
            return INHERIT, []
        if flag(value.get("disabled")):
            return NoAuth(type="none"), []
        kind = text(value.get("type"))

        def get(key: str) -> str:
            return self.t(value.get(key), where)

        match kind:
            case "none":
                return NoAuth(type="none"), []
            case "bearer":
                prefix = get("prefix").strip()
                if prefix and prefix.lower() != "bearer":
                    # A prefix other than Bearer: the header says it all.
                    return NoAuth(type="none"), [
                        Row(name="Authorization", value=f"{prefix} {get('token')}")
                    ]
                return BearerAuth(type="bearer", token=get("token")), []
            case "basic":
                return BasicAuth(
                    type="basic", username=get("username"), password=get("password")
                ), []
            case "digest":
                return DigestAuth(
                    type="digest", username=get("username"), password=get("password")
                ), []
            case "apikey":
                place = get("addTo").lower()
                if place == "cookie":
                    self.draft.skip(
                        where,
                        "the API key sent as a cookie",
                        "Stelle sends API keys as a header or a query parameter",
                    )
                    return NoAuth(type="none"), []
                return ApiKeyAuth(
                    type="api_key",
                    key=get("key") or "X-API-Key",
                    value=get("value"),
                    add_to="query" if place.startswith("query") else "header",
                ), []
            case "oauth2" | "iam":
                name = "OAuth 2.0" if kind == "oauth2" else "AWS IAM"
                self.draft.skip(
                    where, f"{name} auth", "Stelle adds it in STL-12; there's no auth until then"
                )
                return NoAuth(type="none"), []
            case _:
                self.draft.skip(where, f"{kind} auth", "Stelle doesn't have it; there's no auth")
                return NoAuth(type="none"), []

    def environment_data(self, value: Data, where: str) -> dict[str, str]:
        pairs: list[tuple[str, str]] = []

        def flatten(prefix: str, data: Data) -> None:
            if isinstance(data, dict):
                for key, item in data.items():
                    flatten(f"{prefix}.{key}" if prefix else key, item)
            else:
                pairs.append(
                    (
                        prefix,
                        self.t(
                            data
                            if not isinstance(data, list)
                            else json.dumps(data, ensure_ascii=False),
                            where,
                        ),
                    )
                )

        if isinstance(value, dict):
            flatten("", value)
        return checked_variables(pairs, self.draft, where)


def _sort_key(item: dict[str, Data]) -> tuple[float, str]:
    meta = item.get("meta")
    key = item.get("metaSortKey")
    if isinstance(meta, dict) and key is None:
        key = meta.get("sortKey")
    number = float(key) if isinstance(key, int | float) and not isinstance(key, bool) else 0.0
    return number, text(item.get("name"))


# v4


def _counted(kind: str, count: int) -> str:
    if kind not in _SKIPPED_TYPES:
        return f"{count} resource{'s' if count != 1 else ''} of type {kind}"
    label = _SKIPPED_TYPES[kind]
    if label.startswith("the "):
        return label
    return f"{count} {label.removesuffix('s') if count == 1 else label}"


def import_v4(data: Data, label: str) -> Draft:
    read = Reader(label)
    top = read.mapping(data, [])
    version = top.get("__export_format")
    if version != 4:
        raise failed(
            label,
            f"__export_format: it's Insomnia export format {text(version) or 'unknown'}"
            ". Export it again from Insomnia as v4 JSON or v5 YAML",
        )
    resources = read.mappings(top.get("resources"), ["resources"])
    draft = Draft(format="insomnia", name="Insomnia")
    importer = _Importer(label, draft)
    by_parent: dict[str, list[tuple[Path, dict[str, Data]]]] = {}
    workspaces: list[tuple[Path, dict[str, Data]]] = []
    skipped: dict[str, int] = {}
    for path, resource in resources:
        kind = text(resource.get("_type"))
        if kind == "workspace":
            workspaces.append((path, resource))
        elif kind in ("request", "request_group", "environment"):
            by_parent.setdefault(text(resource.get("parentId")), []).append((path, resource))
        elif kind == "cookie_jar":
            if resource.get("cookies"):
                draft.skip(
                    "the export",
                    "the cookie jar",
                    "Stelle keeps the cookies it receives itself; send the requests to get them",
                )
        elif kind:
            skipped[kind] = skipped.get(kind, 0) + 1
    for kind, count in skipped.items():
        draft.skip("the export", _counted(kind, count), "Stelle sends HTTP requests only")
    if not workspaces:
        raise failed(label, "resources: there's no workspace in the export")
    if len(workspaces) == 1:
        draft.name = text(workspaces[0][1].get("name")) or "Insomnia"

    def children(
        parent: str, trail: list[str], headers: list[Row]
    ) -> list[DraftFolder | DraftRequest]:
        items = sorted(
            (r for r in by_parent.get(parent, []) if text(r[1].get("_type")) != "environment"),
            key=lambda r: _sort_key(r[1]),
        )
        out: list[DraftFolder | DraftRequest] = []
        for path, item in items:
            name = text(item.get("name")) or "Untitled"
            where = "/".join([*trail, name])
            if text(item.get("_type")) == "request_group":
                folder = DraftFolder(name=name)
                folder.variables = importer.environment_data(
                    item.get("environment"), f"folder {where}"
                )
                folder.auth, extra = importer.auth(
                    item.get("authentication"), [*path, "authentication"], where
                )
                own = [
                    Row(
                        name=importer.t(h.get("name"), where),
                        value=importer.t(h.get("value"), where),
                        enabled=not flag(h.get("disabled")),
                    )
                    for _, h in importer.read.mappings(item.get("headers"), [*path, "headers"])
                ]
                folder.children = children(
                    text(item.get("_id")), [*trail, name], headers + own + extra
                )
                out.append(folder)
            else:
                out.append(
                    DraftRequest(name=name, request=importer.request(item, path, where, headers))
                )
        return out

    for _, workspace in workspaces:
        workspace_id = text(workspace.get("_id"))
        nodes = children(workspace_id, [], [])
        if len(workspaces) > 1:
            draft.children.append(
                DraftFolder(name=text(workspace.get("name")) or "Workspace", children=nodes)
            )
        else:
            draft.children = nodes
        for _, base in by_parent.get(workspace_id, []):
            if text(base.get("_type")) != "environment":
                continue
            draft.variables |= importer.environment_data(base.get("data"), "the collection")
            subs = sorted(
                (
                    r
                    for _, r in by_parent.get(text(base.get("_id")), [])
                    if text(r.get("_type")) == "environment"
                ),
                key=_sort_key,
            )
            for sub in subs:
                name = text(sub.get("name")) or "environment"
                draft.environments.append(
                    DraftEnvironment(
                        name=name,
                        variables=importer.environment_data(sub.get("data"), f"environment {name}"),
                    )
                )
    return draft


# v5


def import_v5(data: Data, label: str) -> Draft:
    read = Reader(label)
    top = read.mapping(data, [])
    kind = text(top.get("type"))
    if not kind.endswith("/5.0"):
        raise failed(
            label,
            f"type: it's {kind or 'an unknown type'}, and Stelle reads Insomnia "
            "5.0 exports. Export it again from Insomnia",
        )
    scope = kind.split("/")[0]
    if scope not in ("collection.insomnia.rest", "spec.insomnia.rest", "environment.insomnia.rest"):
        raise failed(label, f"type: Stelle imports Insomnia collections, not {scope}")
    draft = Draft(format="insomnia", name=text(top.get("name")) or "Insomnia")
    importer = _Importer(label, draft)
    if scope == "spec.insomnia.rest" and top.get("spec"):
        draft.skip(
            "the export",
            "the API spec",
            "import the OpenAPI file itself to get one request per operation",
        )
    for key, what in (
        ("testSuites", "test suites"),
        ("cookieJar", "the cookie jar"),
        ("certificates", "client certificates"),
    ):
        if top.get(key) and key != "cookieJar":
            draft.skip("the export", what, "Stelle doesn't import them")
    scripts = top.get("scripts")
    if isinstance(scripts, dict) and any(text(v).strip() for v in scripts.values()):
        draft.skip("the collection", "the scripts", "Stelle doesn't run Insomnia's JavaScript")
    if top.get("authentication"):
        auth, _ = importer.auth(top.get("authentication"), ["authentication"], "the collection")
        draft.auth = NoAuth(type="none") if auth == INHERIT else auth
    headers = [
        Row(
            name=importer.t(h.get("name"), ""),
            value=importer.t(h.get("value"), ""),
            enabled=not flag(h.get("disabled")),
        )
        for _, h in read.mappings(top.get("headers"), ["headers"])
    ]

    def children(
        value: Data, path: Path, trail: list[str], inherited: list[Row]
    ) -> list[DraftFolder | DraftRequest]:
        items = sorted(read.mappings(value, path), key=lambda r: _sort_key(r[1]))
        out: list[DraftFolder | DraftRequest] = []
        for item_path, item in items:
            name = text(item.get("name")) or "Untitled"
            where = "/".join([*trail, name])
            meta = item.get("meta")
            meta_id = text(meta.get("id")) if isinstance(meta, dict) else ""
            is_request = "method" in item or "url" in item or "reflectionApi" in item
            if "reflectionApi" in item or meta_id.startswith(("ws-req", "socketio-req")):
                draft.skip(where, "the request", "it isn't HTTP, and Stelle sends HTTP only")
                continue
            if is_request:
                out.append(
                    DraftRequest(
                        name=name, request=importer.request(item, item_path, where, inherited)
                    )
                )
                continue
            folder = DraftFolder(name=name)
            folder.variables = importer.environment_data(item.get("environment"), f"folder {where}")
            folder.auth, extra = importer.auth(
                item.get("authentication"), [*item_path, "authentication"], where
            )
            own = [
                Row(
                    name=importer.t(h.get("name"), where),
                    value=importer.t(h.get("value"), where),
                    enabled=not flag(h.get("disabled")),
                )
                for _, h in read.mappings(item.get("headers"), [*item_path, "headers"])
            ]
            folder_scripts = item.get("scripts")
            if isinstance(folder_scripts, dict) and any(
                text(v).strip() for v in folder_scripts.values()
            ):
                draft.skip(
                    where, "the folder's scripts", "Stelle doesn't run Insomnia's JavaScript"
                )
            folder.children = children(
                item.get("children"),
                [*item_path, "children"],
                [*trail, name],
                inherited + own + extra,
            )
            out.append(folder)
        return out

    draft.children = children(top.get("collection"), ["collection"], [], headers)
    environments = top.get("environments")
    if environments is not None:
        base = read.mapping(environments, ["environments"])
        draft.variables = importer.environment_data(base.get("data"), "the collection")
        subs = read.mappings(base.get("subEnvironments"), ["environments", "subEnvironments"])
        for _, sub in sorted(subs, key=lambda r: _sort_key(r[1])):
            name = text(sub.get("name")) or "environment"
            draft.environments.append(
                DraftEnvironment(
                    name=name,
                    variables=importer.environment_data(sub.get("data"), f"environment {name}"),
                )
            )
    return draft
