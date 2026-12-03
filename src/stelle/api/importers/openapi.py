"""OpenAPI 3.0 and 3.1, in JSON or YAML.

- One request per operation, in folders by its first tag. Operations without a tag sit
  at the top. The file name comes from the `operationId`, else the summary.
- Path parameters become `{{name}}` and query and header parameters become rows whose
  value is `{{name}}`. Each gets a request variable holding its example, else its
  schema's example or default, else nothing. Optional query and header parameters
  start turned off.
- The body is the first example of the preferred media type (JSON, then form, then
  multipart, then anything else). With no example, one is built from the schema.
- Each entry in `servers` becomes an environment that sets `base_url`, and the first
  is the collection's base URL. Server variables are filled in with their defaults.
- Security schemes become auth: HTTP bearer, basic and digest, and API keys in a header
  or the query. The credential is a secret reference for you to fill in. OAuth 2.0,
  OpenID Connect and cookie API keys are reported.
- `$ref`s inside the file are followed. A chain of `$ref`s that comes back to itself
  is an error. `$ref`s to other files or URLs aren't fetched; they're reported.
"""

import json
import re
from typing import cast

from stelle.api.importers.common import Reader, text
from stelle.api.importers.draft import Draft, DraftEnvironment, DraftFolder, DraftRequest, slug
from stelle.api.importers.loading import Data, failed, where
from stelle.api.models import (
    INHERIT,
    NO_BODY,
    ApiKeyAuth,
    Auth,
    BasicAuth,
    BearerAuth,
    Body,
    DigestAuth,
    FormBody,
    JsonBody,
    MultipartBody,
    NoAuth,
    Part,
    RequestDef,
    Row,
    TextBody,
)

METHODS = ("get", "put", "post", "delete", "options", "head", "patch", "trace")
MAX_EXAMPLE_DEPTH = 8
_MEDIA_ORDER = (
    "application/json",
    "+json",
    "application/x-www-form-urlencoded",
    "multipart/form-data",
    "text/plain",
)


def is_openapi(data: Data) -> bool:
    return isinstance(data, dict) and ("openapi" in data or "swagger" in data)


class _Refs:
    def __init__(self, root: dict[str, Data], label: str, draft: Draft) -> None:
        self.root = root
        self.label = label
        self.draft = draft
        self.remote: set[str] = set()

    def resolve(self, value: Data, path: list[str | int]) -> tuple[Data, list[str | int]]:
        """`value` with its `$ref` chain followed. Returns the target and where it is."""
        seen: list[str] = []
        while isinstance(value, dict) and isinstance(value.get("$ref"), str):
            ref = cast(str, value["$ref"])
            if not ref.startswith("#"):
                if ref not in self.remote:
                    self.remote.add(ref)
                    self.draft.skip(
                        where(path),
                        f"the $ref to {ref[:200]}",
                        "Stelle doesn't fetch other files or URLs",
                    )
                return {}, path
            if ref in seen:
                chain = " -> ".join([*seen, ref])
                raise failed(
                    self.label, f"{where(path)}: the $ref chain {chain} comes back to itself"
                )
            seen.append(ref)
            value, path = self.lookup(ref, path)
        return value, path

    def lookup(self, ref: str, at: list[str | int]) -> tuple[Data, list[str | int]]:
        node: Data = self.root
        path: list[str | int] = []
        for raw in ref[1:].split("/")[1:] if ref.startswith("#/") else []:
            key = raw.replace("~1", "/").replace("~0", "~")
            from urllib.parse import unquote

            key = unquote(key)
            if isinstance(node, dict) and key in node:
                node = node[key]
                path.append(key)
            elif isinstance(node, list) and key.isdigit() and int(key) < len(node):
                node = node[int(key)]
                path.append(int(key))
            else:
                raise failed(
                    self.label, f"{where(at)}: the $ref {ref[:200]} points at nothing in the file"
                )
        if ref not in ("#", "#/") and not ref.startswith("#/"):
            raise failed(self.label, f"{where(at)}: the $ref {ref[:200]} isn't a JSON pointer")
        return node, path


class _Importer:
    def __init__(self, root: dict[str, Data], label: str, draft: Draft) -> None:
        self.root = root
        self.read = Reader(label)
        self.refs = _Refs(root, label, draft)
        self.draft = draft
        self.schemes: dict[str, Auth | None] = {}

    def get(self, value: Data, path: list[str | int]) -> tuple[Data, list[str | int]]:
        return self.refs.resolve(value, path)

    # Examples

    def example(
        self, schema: Data, path: list[str | int], depth: int = 0, stack: tuple[int, ...] = ()
    ) -> Data:
        schema, path = self.get(schema, path)
        if not isinstance(schema, dict):
            return None
        if id(schema) in stack or depth > MAX_EXAMPLE_DEPTH:
            return None  # a schema that contains itself: stop here
        stack = (*stack, id(schema))
        for key in ("example", "default", "const"):
            if key in schema:
                return schema[key]
        examples = schema.get("examples")
        if isinstance(examples, list) and examples:
            return examples[0]
        enum = schema.get("enum")
        if isinstance(enum, list) and enum:
            return enum[0]
        for key in ("allOf",):
            parts = schema.get(key)
            if isinstance(parts, list) and parts:
                merged: dict[str, Data] = {}
                for index, part in enumerate(parts):
                    value = self.example(part, [*path, key, index], depth + 1, stack)
                    if isinstance(value, dict):
                        merged.update(value)
                    elif value is not None and not merged:
                        return value
                return merged
        for key in ("oneOf", "anyOf"):
            parts = schema.get(key)
            if isinstance(parts, list) and parts:
                return self.example(parts[0], [*path, key, 0], depth + 1, stack)
        kind = schema.get("type")
        if isinstance(kind, list):
            kind = next((k for k in kind if k != "null"), "null")
        if kind is None and isinstance(schema.get("properties"), dict):
            kind = "object"
        match kind:
            case "object":
                out: dict[str, Data] = {}
                properties = schema.get("properties")
                if isinstance(properties, dict):
                    for name, prop in properties.items():
                        out[name] = self.example(
                            prop, [*path, "properties", name], depth + 1, stack
                        )
                return out
            case "array":
                item = self.example(schema.get("items"), [*path, "items"], depth + 1, stack)
                return [] if item is None else [item]
            case "integer":
                return 0
            case "number":
                return 0.0
            case "boolean":
                return False
            case "string":
                return _string_example(text(schema.get("format")))
            case "null":
                return None
            case _:
                return None

    def parameter_example(self, parameter: dict[str, Data], path: list[str | int]) -> str:
        if "example" in parameter:
            return _as_text(parameter["example"])
        examples = parameter.get("examples")
        if isinstance(examples, dict) and examples:
            first_key = next(iter(examples))
            first, _ = self.get(examples[first_key], [*path, "examples", first_key])
            if isinstance(first, dict) and "value" in first:
                return _as_text(first["value"])
        schema, schema_path = self.get(parameter.get("schema"), [*path, "schema"])
        if isinstance(schema, dict):
            for key in ("example", "default"):
                if key in schema:
                    return _as_text(schema[key])
            examples = schema.get("examples")
            if isinstance(examples, list) and examples:
                return _as_text(examples[0])
            enum = schema.get("enum")
            if isinstance(enum, list) and enum:
                return _as_text(enum[0])
        del schema_path
        return ""

    # Operations

    def operation(
        self,
        route: str,
        method: str,
        operation: dict[str, Data],
        shared: list[Data],
        path: list[str | int],
    ) -> DraftRequest:
        name = (
            text(operation.get("summary"))
            or text(operation.get("operationId"))
            or (f"{method.upper()} {route}")
        )
        place = f"{method.upper()} {route}"
        url = "/" + route.lstrip("/") if route else "/"
        url = re.sub(r"\{([^{}/]+)\}", lambda m: "{{" + _variable_name(m.group(1)) + "}}", url)
        variables: dict[str, str] = {}
        query: list[Row] = []
        headers: list[Row] = []
        parameters: dict[tuple[str, str], tuple[dict[str, Data], list[str | int]]] = {}
        for source, base in (
            (shared, [*path[:-1], "parameters"]),
            (operation.get("parameters"), [*path, "parameters"]),
        ):
            for index, raw in enumerate(self.read.items(cast(Data, source), base)):
                parameter, parameter_path = self.get(raw, [*base, index])
                if not isinstance(parameter, dict):
                    continue
                key = (text(parameter.get("name")), text(parameter.get("in")))
                parameters[key] = (parameter, parameter_path)
        for (parameter_name, place_in), (parameter, parameter_path) in parameters.items():
            variable = _variable_name(parameter_name)
            value = self.parameter_example(parameter, parameter_path)
            required = parameter.get("required") is True
            match place_in:
                case "path":
                    variables[variable] = value
                case "query":
                    query.append(
                        Row(name=parameter_name, value="{{" + variable + "}}", enabled=required)
                    )
                    variables[variable] = value
                case "header":
                    if parameter_name.lower() in ("accept", "content-type", "authorization"):
                        continue
                    headers.append(
                        Row(name=parameter_name, value="{{" + variable + "}}", enabled=required)
                    )
                    variables[variable] = value
                case "cookie":
                    self.draft.skip(
                        place,
                        f"the cookie parameter {parameter_name}",
                        "Stelle sends cookies "
                        "from its cookie jar; add a Cookie header if you need it",
                    )
                case _:
                    pass
        body, _ = self.body(operation.get("requestBody"), [*path, "requestBody"], place)
        auth = self.security(operation, place)
        if operation.get("callbacks"):
            self.draft.skip(place, "the callbacks", "Stelle doesn't import them")
        request = RequestDef(
            method=method.upper(),
            url=url,
            query=query,
            headers=headers,
            body=body,
            auth=auth,
            variables=variables,
        )
        return DraftRequest(
            name=name, request=request, slug=text(operation.get("operationId")) or None
        )

    def body(self, value: Data, path: list[str | int], place: str) -> tuple[Body, str]:
        body, path = self.get(value, path)
        if not isinstance(body, dict):
            return NO_BODY, ""
        content = body.get("content")
        if not isinstance(content, dict) or not content:
            return NO_BODY, ""
        media_type = _pick(list(content))
        media, media_path = self.get(content[media_type], [*path, "content", media_type])
        if not isinstance(media, dict):
            return NO_BODY, ""
        example = self.media_example(media, media_path, place)
        lowered = media_type.lower()
        if lowered == "application/json" or lowered.endswith("+json") or "json" in lowered:
            text_value = (
                example
                if isinstance(example, str) and lowered != "application/json"
                else json.dumps(example, indent=2, ensure_ascii=False)
            )
            if lowered == "application/json":
                return JsonBody(type="json", content=text_value), media_type
            return TextBody(type="text", content=text_value, content_type=media_type), media_type
        if lowered == "application/x-www-form-urlencoded":
            fields = [Row(name=k, value=_as_text(v)) for k, v in _items(example)]
            return FormBody(type="form", fields=fields), media_type
        if lowered.startswith("multipart/"):
            schema, schema_path = self.get(media.get("schema"), [*media_path, "schema"])
            properties = schema.get("properties") if isinstance(schema, dict) else None
            parts: list[Part] = []
            for k, v in _items(example):
                prop, _ = self.get(
                    properties.get(k) if isinstance(properties, dict) else None,
                    [*schema_path, "properties", k],
                )
                is_file = isinstance(prop, dict) and (
                    prop.get("format") in ("binary", "base64") or "contentMediaType" in prop
                )
                if is_file:
                    parts.append(Part(name=k, file=f"files/{slug(k, 'file')}"))
                else:
                    parts.append(Part(name=k, value=_as_text(v)))
            if any(p.file for p in parts):
                self.draft.skip(
                    place,
                    "the file to upload",
                    "the request points at a placeholder under files/; put the real file there",
                )
            return MultipartBody(type="multipart", parts=parts), media_type
        if lowered in ("application/octet-stream",) or lowered.startswith(
            ("image/", "audio/", "video/")
        ):
            self.draft.skip(
                place, f"the {media_type} body", "it's a file; set it on the request once imported"
            )
            return NO_BODY, media_type
        return TextBody(type="text", content=_as_text(example), content_type=media_type), (
            media_type
        )

    def media_example(self, media: dict[str, Data], path: list[str | int], place: str) -> Data:
        if "example" in media:
            return media["example"]
        examples = media.get("examples")
        if isinstance(examples, dict) and examples:
            first_key = next(iter(examples))
            first, _ = self.get(examples[first_key], [*path, "examples", first_key])
            if isinstance(first, dict):
                if "value" in first:
                    return first["value"]
                if "externalValue" in first:
                    self.draft.skip(
                        place,
                        "the example in another file",
                        "Stelle doesn't fetch it; the body is built from the schema",
                    )
        return self.example(media.get("schema"), [*path, "schema"])

    # Security

    def security(self, operation: dict[str, Data], place: str) -> Auth:
        if "security" not in operation:
            return INHERIT
        return self.requirement(operation.get("security"), place)

    def requirement(self, value: Data, place: str) -> Auth:
        if not isinstance(value, list) or not value:
            return NoAuth(type="none")
        for requirement in value:
            if isinstance(requirement, dict) and not requirement:
                return NoAuth(type="none")  # {} means no auth is fine
            if isinstance(requirement, dict):
                for name in requirement:
                    auth = self.scheme(name, place)
                    if auth is not None:
                        if len(requirement) > 1:
                            self.draft.skip(
                                place,
                                "the other security schemes it needs",
                                "a request has one auth",
                            )
                        return auth
        return NoAuth(type="none")

    def scheme(self, name: str, place: str) -> Auth | None:
        if name in self.schemes:
            return self.schemes[name]
        components = self.root.get("components")
        schemes = components.get("securitySchemes") if isinstance(components, dict) else None
        raw = schemes.get(name) if isinstance(schemes, dict) else None
        scheme, _ = self.get(raw, ["components", "securitySchemes", name])
        auth: Auth | None = None
        secret = "{{secret:" + _secret_name(self.draft.name, name) + "}}"
        if isinstance(scheme, dict):
            kind = text(scheme.get("type"))
            http = text(scheme.get("scheme")).lower()
            location = text(scheme.get("in"))
            if kind == "http" and http == "bearer":
                auth = BearerAuth(type="bearer", token=secret)
            elif kind == "http" and http in ("basic", "digest"):
                user = _snake(f"{name}_username")
                self.draft.variables.setdefault(user, "")
                username = "{{" + user + "}}"
                auth = (
                    BasicAuth(type="basic", username=username, password=secret)
                    if http == "basic"
                    else DigestAuth(type="digest", username=username, password=secret)
                )
            elif kind == "apiKey" and location in ("header", "query"):
                auth = ApiKeyAuth(
                    type="api_key",
                    key=text(scheme.get("name")) or "X-API-Key",
                    value=secret,
                    add_to="query" if location == "query" else "header",
                )
            else:
                what = {"oauth2": "OAuth 2.0", "openIdConnect": "OpenID Connect"}.get(
                    kind, f"{kind} {http or location}".strip()
                )
                reason = (
                    "Stelle adds OAuth 2.0 in STL-12"
                    if kind == "oauth2"
                    else "Stelle doesn't have it"
                )
                self.draft.skip(place, f"the security scheme {name} ({what})", reason)
        else:
            self.draft.skip(
                place, f"the security scheme {name}", "it isn't in components.securitySchemes"
            )
        self.schemes[name] = auth
        return auth


def _string_example(fmt: str) -> str:
    return {
        "date-time": "2026-01-01T00:00:00Z",
        "date": "2026-01-01",
        "time": "00:00:00",
        "email": "user@example.com",
        "uuid": "00000000-0000-0000-0000-000000000000",
        "uri": "https://example.com",
        "url": "https://example.com",
        "hostname": "example.com",
        "ipv4": "192.0.2.1",
        "ipv6": "2001:db8::1",
    }.get(fmt, "string")


def _as_text(value: Data) -> str:
    if isinstance(value, str):
        return value
    if value is None:
        return ""
    return json.dumps(value, ensure_ascii=False)


def _items(value: Data) -> list[tuple[str, Data]]:
    return list(value.items()) if isinstance(value, dict) else []


def _pick(media_types: list[str]) -> str:
    lowered = [m.lower() for m in media_types]
    for wanted in _MEDIA_ORDER:
        for index, media_type in enumerate(lowered):
            if media_type == wanted or (wanted.startswith("+") and media_type.endswith(wanted)):
                return media_types[index]
    return media_types[0]


def _variable_name(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_.-]", "_", name)
    if not re.match(r"^[A-Za-z_]", cleaned):
        cleaned = f"_{cleaned}"
    return cleaned[:100]


def _snake(text: str) -> str:
    """`basicAuth` as `basic_auth`."""
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", text)
    return _variable_name(re.sub(r"[^A-Za-z0-9]+", "_", spaced).strip("_").lower())


def _secret_name(collection: str, scheme: str) -> str:
    base = _snake(f"{collection}_{scheme}")
    return (base or "api_key")[:64]


def _server_url(server: dict[str, Data]) -> str:
    url = text(server.get("url"))
    variables = server.get("variables")
    if isinstance(variables, dict):
        for name, spec in variables.items():
            default = text(spec.get("default")) if isinstance(spec, dict) else ""
            url = url.replace("{" + name + "}", default)
    return url.rstrip("/")


def import_openapi(data: Data, label: str) -> Draft:
    read = Reader(label)
    top = read.mapping(data, [])
    if "swagger" in top:
        raise failed(
            label,
            f"swagger: it's Swagger {text(top['swagger'])}. Stelle imports "
            "OpenAPI 3.0 and 3.1; convert it to OpenAPI 3 first",
        )
    version = text(top.get("openapi"))
    if not re.match(r"^3\.[01](\.\d+)?$", version):
        raise failed(
            label,
            f"openapi: it's version {version or 'unknown'}. Stelle imports OpenAPI 3.0 and 3.1",
        )
    info = top.get("info")
    title = text(info.get("title")) if isinstance(info, dict) else ""
    draft = Draft(format="openapi", name=title or "OpenAPI")
    importer = _Importer(top, label, draft)

    servers = [s for _, s in read.mappings(top.get("servers"), ["servers"])]
    names: list[str] = []
    for index, server in enumerate(servers):
        url = _server_url(server)
        if index == 0:
            draft.base_url = url
        description = text(server.get("description"))
        name = description or (f"server {index + 1}" if len(servers) > 1 else "default")
        while name in names:
            name = f"{name} {index + 1}"
        names.append(name)
        draft.environments.append(DraftEnvironment(name=name, variables={"base_url": url}))

    if "security" in top:
        auth = importer.requirement(top.get("security"), "the API")
        draft.auth = auth if auth != INHERIT else NoAuth(type="none")

    folders: dict[str, DraftFolder] = {}
    tag_order: list[str] = []
    tags = top.get("tags")
    if isinstance(tags, list):
        for tag in tags:
            if isinstance(tag, dict) and tag.get("name"):
                tag_order.append(text(tag["name"]))
    paths = read.mapping(top.get("paths") or {}, ["paths"])
    loose: list[DraftFolder | DraftRequest] = []
    for route, raw_item in paths.items():
        item, item_path = importer.get(raw_item, ["paths", route])
        if not isinstance(item, dict):
            raise read.fail(["paths", route], "this should be a mapping of methods")
        shared = read.items(item.get("parameters"), [*item_path, "parameters"])
        for method in METHODS:
            if method not in item:
                continue
            operation = read.mapping(item[method], [*item_path, method])
            request = importer.operation(route, method, operation, shared, [*item_path, method])
            operation_tags = operation.get("tags")
            if isinstance(operation_tags, list) and operation_tags:
                tag = text(operation_tags[0])
                if tag not in folders:
                    folders[tag] = DraftFolder(name=tag)
                    if tag not in tag_order:
                        tag_order.append(tag)
                folders[tag].children.append(request)
            else:
                loose.append(request)
    draft.children = [folders[t] for t in tag_order if t in folders] + loose
    if top.get("webhooks"):
        draft.skip("the API", "webhooks", "they're calls the API makes, not ones you send")
    return draft
