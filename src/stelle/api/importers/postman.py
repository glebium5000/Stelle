"""Postman collection v2.1 and Postman environment files.

- Folders become folders and requests become request files, in Postman's order.
- Collection variables become the collection's; an environment file becomes an
  environment. Variables Postman marks as secret are replaced by secret references.
- `:name` in a URL's path becomes `{{name}}`, with its value as a request variable.
- `{{$guid}}` and `{{$randomUUID}}` become `{{$uuid}}`.
- Bodies: raw (JSON or text with the language's content type), urlencoded, form-data
  with files, a file, and GraphQL.
- Auth: none, bearer, basic, digest and API key. Others are reported and the request
  is left with no auth.
- Pre-request and test scripts, saved example responses and other auth types are
  reported, not converted.
"""

from stelle.api.importers.common import (
    Path,
    Reader,
    flag,
    path_parameters,
    split_query,
    templates,
    text,
    variables,
)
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

_LANGUAGES = {
    "text": "text/plain",
    "javascript": "application/javascript",
    "html": "text/html",
    "xml": "application/xml",
}


def is_collection(data: Data) -> bool:
    return isinstance(data, dict) and isinstance(data.get("info"), dict) and "item" in data


def is_environment(data: Data) -> bool:
    return isinstance(data, dict) and (
        "_postman_variable_scope" in data
        or (isinstance(data.get("values"), list) and "name" in data and "item" not in data)
    )


class _Importer:
    def __init__(self, label: str, draft: Draft) -> None:
        self.read = Reader(label)
        self.draft = draft

    def t(self, value: Data, where: str) -> str:
        return templates(text(value), self.draft, where)

    # Items

    def items(self, value: Data, path: Path, trail: list[str]) -> list[DraftFolder | DraftRequest]:
        out: list[DraftFolder | DraftRequest] = []
        for item_path, item in self.read.mappings(value, path):
            name = text(item.get("name")) or "Untitled"
            where = "/".join([*trail, name])
            self.events(item.get("event"), [*item_path, "event"], where)
            if "item" in item:
                folder = DraftFolder(name=name)
                if "auth" in item:
                    folder.auth = self.auth(item["auth"], [*item_path, "auth"], where)
                folder.children = self.items(item["item"], [*item_path, "item"], [*trail, name])
                if item.get("variable"):
                    folder.variables = self.variables(
                        item["variable"], [*item_path, "variable"], where, ""
                    )
                out.append(folder)
            elif "request" in item:
                request = self.request(item["request"], [*item_path, "request"], where)
                settings = self.settings(item.get("protocolProfileBehavior"))
                variables_ = dict(request.variables)
                if item.get("variable"):
                    variables_ |= self.variables(
                        item["variable"], [*item_path, "variable"], where, ""
                    )
                request = request.model_copy(update={"settings": settings, "variables": variables_})
                responses = self.read.items(item.get("response"), [*item_path, "response"])
                if responses:
                    self.draft.skip(
                        where,
                        f"{len(responses)} saved example response"
                        f"{'s' if len(responses) > 1 else ''}",
                        "Stelle keeps sent responses in its history, not in the collection",
                    )
                out.append(DraftRequest(name=name, request=request))
            else:
                raise self.read.fail(item_path, "an item needs either request or item")
        return out

    def events(self, value: Data, path: Path, where: str) -> None:
        for _, event in self.read.mappings(value, path):
            script = event.get("script")
            lines = script.get("exec") if isinstance(script, dict) else None
            code = "".join(text(line) for line in lines) if isinstance(lines, list) else text(lines)
            if not code.strip():
                continue
            kind = {"prerequest": "pre-request script", "test": "test script"}.get(
                text(event.get("listen")), f"{text(event.get('listen'))} script"
            )
            self.draft.skip(
                where or "the collection", f"the {kind}", "Stelle doesn't run Postman's JavaScript"
            )

    def settings(self, value: Data) -> RequestSettings:
        if not isinstance(value, dict):
            return RequestSettings()
        out = RequestSettings()
        if isinstance(value.get("followRedirects"), bool):
            out.follow_redirects = bool(value["followRedirects"])
        if isinstance(value.get("strictSSL"), bool):
            out.verify_tls = bool(value["strictSSL"])
        redirects = value.get("maxRedirects")
        if isinstance(redirects, int) and not isinstance(redirects, bool):
            out.max_redirects = max(0, min(50, redirects))
        return out

    # One request

    def request(self, value: Data, path: Path, where: str) -> RequestDef:
        if isinstance(value, str):
            url, query = split_query(self.t(value, where))
            return RequestDef(url=url, query=query)
        request = self.read.mapping(value, path)
        url, query, path_vars = self.url(request.get("url"), [*path, "url"], where)
        headers = [
            Row(
                name=self.t(h.get("key"), where),
                value=self.t(h.get("value"), where),
                enabled=not flag(h.get("disabled")),
            )
            for _, h in self.read.mappings(request.get("header"), [*path, "header"])
        ]
        body = self.body(request.get("body"), [*path, "body"], where, headers)
        auth = self.auth(request["auth"], [*path, "auth"], where) if "auth" in request else INHERIT
        method = text(request.get("method")) or "GET"
        return RequestDef(
            method=method.upper(),
            url=url,
            query=query,
            headers=headers,
            body=body,
            auth=auth,
            variables=path_vars,
        )

    def url(self, value: Data, path: Path, where: str) -> tuple[str, list[Row], dict[str, str]]:
        if value is None:
            return "", [], {}
        if isinstance(value, str):
            raw = value
            listed: list[tuple[Path, dict[str, Data]]] | None = None
            path_variables: list[tuple[Path, dict[str, Data]]] = []
        else:
            url = self.read.mapping(value, path)
            raw = text(url.get("raw"))
            if not raw:
                raw = _join_url(url)
            listed = self.read.mappings(url["query"], [*path, "query"]) if "query" in url else None
            path_variables = self.read.mappings(url.get("variable"), [*path, "variable"])
        raw = self.t(raw, where)
        base, query = split_query(raw)
        if listed is not None:
            query = [
                Row(
                    name=self.t(q.get("key"), where),
                    value=self.t(q.get("value"), where),
                    enabled=not flag(q.get("disabled")),
                )
                for _, q in listed
            ]
        base, names = path_parameters(base, ":")
        values = {text(v.get("key")): self.t(v.get("value"), where) for _, v in path_variables}
        return base, query, {name: values.get(name, "") for name in names}

    def body(self, value: Data, path: Path, where: str, headers: list[Row]) -> Body:
        if not isinstance(value, dict) or flag(value.get("disabled")):
            return NO_BODY
        mode = text(value.get("mode"))
        if mode == "raw":
            content = self.t(value.get("raw"), where)
            options = value.get("options")
            raw_options = options.get("raw") if isinstance(options, dict) else None
            language = text(raw_options.get("language")) if isinstance(raw_options, dict) else ""
            declared = next(
                (h.value for h in headers if h.name.lower() == "content-type" and h.enabled), ""
            )
            if language == "json" or (not language and "json" in declared.lower()):
                return JsonBody(type="json", content=content)
            content_type = declared or _LANGUAGES.get(language, "text/plain")
            return TextBody(type="text", content=content, content_type=content_type)
        if mode == "urlencoded":
            return FormBody(
                type="form",
                fields=[
                    Row(
                        name=self.t(f.get("key"), where),
                        value=self.t(f.get("value"), where),
                        enabled=not flag(f.get("disabled")),
                    )
                    for _, f in self.read.mappings(value.get("urlencoded"), [*path, "urlencoded"])
                ],
            )
        if mode == "formdata":
            parts: list[Part] = []
            for part_path, item in self.read.mappings(value.get("formdata"), [*path, "formdata"]):
                name = self.t(item.get("key"), where)
                enabled = not flag(item.get("disabled"))
                content_type = text(item.get("contentType")) or None
                if text(item.get("type")) == "file":
                    source = item.get("src")
                    files = (
                        [text(s) for s in source]
                        if isinstance(source, list)
                        else ([text(source)] if source else [])
                    )
                    if not files:
                        self.draft.skip(
                            where,
                            f"the file part {name}",
                            "Postman's export has no path for its file",
                        )
                        continue
                    if len(files) > 1:
                        self.draft.skip(
                            where,
                            f"{len(files) - 1} more files in the part {name}",
                            "a Stelle part holds one file",
                        )
                    parts.append(
                        Part(name=name, file=files[0], content_type=content_type, enabled=enabled)
                    )
                else:
                    del part_path
                    parts.append(
                        Part(
                            name=name,
                            value=self.t(item.get("value"), where),
                            content_type=content_type,
                            enabled=enabled,
                        )
                    )
            return MultipartBody(type="multipart", parts=parts)
        if mode == "file":
            file = value.get("file")
            source = text(file.get("src")) if isinstance(file, dict) else ""
            if not source:
                self.draft.skip(where, "the file body", "Postman's export has no path for it")
                return NO_BODY
            declared = next(
                (h for h in headers if h.name.lower() == "content-type" and h.enabled), None
            )
            if declared is not None:
                headers.remove(declared)  # the body's content type is sent as the header
            content_type = declared.value if declared else "application/octet-stream"
            return BinaryBody(type="binary", file=source, content_type=content_type)
        if mode == "graphql":
            graphql = value.get("graphql")
            if not isinstance(graphql, dict):
                return GraphQLBody(type="graphql")
            raw_variables = graphql.get("variables")
            return GraphQLBody(
                type="graphql",
                query=self.t(graphql.get("query"), where),
                variables=self.t(raw_variables, where),
            )
        if mode:
            self.draft.skip(where, f"the {mode} body", "Stelle doesn't have that body type")
        return NO_BODY

    def auth(self, value: Data, path: Path, where: str) -> Auth:
        if value is None:
            return INHERIT
        auth = self.read.mapping(value, path)
        kind = text(auth.get("type"))
        fields = self.auth_fields(auth.get(kind), [*path, kind])

        def get(key: str) -> str:
            return self.t(fields.get(key), where)

        match kind:
            case "noauth":
                return NoAuth(type="none")
            case "inherit" | "":
                return INHERIT
            case "bearer":
                return BearerAuth(type="bearer", token=get("token"))
            case "basic":
                return BasicAuth(type="basic", username=get("username"), password=get("password"))
            case "digest":
                return DigestAuth(type="digest", username=get("username"), password=get("password"))
            case "apikey":
                place = "query" if get("in") == "query" else "header"
                return ApiKeyAuth(
                    type="api_key", key=get("key") or "X-API-Key", value=get("value"), add_to=place
                )
            case "oauth2" | "awsv4":
                task = "STL-12"
                self.draft.skip(
                    where or "the collection",
                    f"{kind} auth",
                    f"Stelle adds it in {task}; the request has no auth until then",
                )
                return NoAuth(type="none")
            case _:
                self.draft.skip(
                    where or "the collection",
                    f"{kind} auth",
                    "Stelle doesn't have it; the request has no auth",
                )
                return NoAuth(type="none")

    def auth_fields(self, value: Data, path: Path) -> dict[str, Data]:
        if isinstance(value, dict):
            return value
        out: dict[str, Data] = {}
        for _, item in self.read.mappings(value, path):
            out[text(item.get("key"))] = item.get("value")
        return out

    def variables(self, value: Data, path: Path, where: str, scope: str) -> dict[str, str]:
        pairs: list[tuple[str, str]] = []
        for _, item in self.read.mappings(value, path):
            name = text(item.get("key"))
            if flag(item.get("disabled")) or item.get("enabled") is False:
                self.draft.skip(where, f"the variable {name}", "it's turned off in Postman")
                continue
            if text(item.get("type")) == "secret":
                self.draft.mark(scope, name)
            pairs.append((name, text(item.get("value"))))
        return variables(pairs, self.draft, where)


def _join_url(url: dict[str, Data]) -> str:
    host = url.get("host")
    host_text = ".".join(text(h) for h in host) if isinstance(host, list) else text(host)
    parts = url.get("path")
    path_text = "/".join(text(p) for p in parts) if isinstance(parts, list) else text(parts)
    out = host_text
    if url.get("protocol"):
        out = f"{text(url['protocol'])}://{out}"
    if url.get("port"):
        out += f":{text(url['port'])}"
    if path_text:
        out += "/" + path_text.lstrip("/")
    return out


def import_collection(data: Data, label: str) -> Draft:
    reader = Reader(label)
    top = reader.mapping(data, [])
    info = reader.mapping(top.get("info"), ["info"])
    schema = text(info.get("schema"))
    if "v2.1" not in schema:
        found = "v2.0" if "v2.0" in schema else "an unknown version"
        raise failed(
            label,
            f"info.schema: it's a Postman collection in {found}. Export it again "
            "from Postman as Collection v2.1",
        )
    draft = Draft(format="postman", name=text(info.get("name")) or "Postman")
    importer = _Importer(label, draft)
    importer.events(top.get("event"), ["event"], "the collection")
    if "auth" in top:
        auth = importer.auth(top["auth"], ["auth"], "the collection")
        draft.auth = NoAuth(type="none") if auth == INHERIT else auth
    if top.get("variable"):
        draft.variables = importer.variables(top["variable"], ["variable"], "the collection", "")
    draft.settings = importer.settings(top.get("protocolProfileBehavior"))
    draft.children = importer.items(top.get("item"), ["item"], [])
    return draft


def environment(data: Data, label: str, draft: Draft) -> DraftEnvironment:
    reader = Reader(label)
    top = reader.mapping(data, [])
    name = text(top.get("name")) or "environment"
    if text(top.get("_postman_variable_scope")) == "globals":
        name = text(top.get("name")) or "globals"
    importer = _Importer(label, draft)
    variables_ = importer.variables(top.get("values"), ["values"], f"environment {name}", name)
    return DraftEnvironment(name=name, variables=variables_)


def import_environment(data: Data, label: str) -> Draft:
    """An environment file on its own, to import into an existing collection."""
    draft = Draft(format="postman", name="")
    draft.environments.append(environment(data, label, draft))
    return draft
