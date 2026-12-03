"""The files of a collection as models: collection.yaml, folder.yaml, environments and requests.

Field order here is the key order new files are written in. A field left at its
default isn't written, so files stay short.
"""

import re
from typing import Annotated, Literal, Self

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    field_serializer,
    model_validator,
)

from stelle.api.yamlio import Plain


def _text(value: object) -> object:
    """Numbers and booleans a caller sends as JSON become the text a file would hold."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float):
        return str(value)
    return value


Text = Annotated[str, BeforeValidator(_text)]
"""Text that may hold `{{variables}}`."""

METHOD = re.compile(r"^[A-Za-z0-9!#$%&'*+.^_`|~-]{1,40}\Z")
VARIABLE_NAME = r"[A-Za-z_][A-Za-z0-9_.-]{0,99}"
_VARIABLE_KEY = re.compile(rf"^{VARIABLE_NAME}\Z")


class FileModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Row(FileModel):
    """One row of a query, header or form table."""

    name: Text
    value: Text = ""
    enabled: bool = True


# Auth


class InheritAuth(FileModel):
    """Use the auth of the folder above, then the collection."""

    type: Literal["inherit"]


class NoAuth(FileModel):
    type: Literal["none"]


class BearerAuth(FileModel):
    type: Literal["bearer"]
    token: Text


class BasicAuth(FileModel):
    type: Literal["basic"]
    username: Text
    password: Text = ""


class ApiKeyAuth(FileModel):
    type: Literal["api_key"]
    key: Text
    """The header or query parameter name."""
    value: Text
    add_to: Literal["header", "query"] = "header"


class DigestAuth(FileModel):
    type: Literal["digest"]
    username: Text
    password: Text = ""


class OAuth2Auth(FileModel):
    """OAuth 2.0. Stelle gets the token, keeps it in the secret store and sends it as a
    bearer token."""

    type: Literal["oauth2"]
    grant: Literal["client_credentials", "authorization_code"] = "client_credentials"
    """`authorization_code` signs you in through your browser, with PKCE."""
    token_url: Text
    authorization_url: Text = ""
    """Where the browser signs in. Needed for `authorization_code`."""
    client_id: Text
    client_secret: Text = ""
    """Best as `{{secret:name}}`. A public client using PKCE has none."""
    scopes: list[Text] = []
    audience: Text = ""
    client_auth: Literal["basic", "body"] = "basic"
    """How the client id and secret reach the token URL: a basic auth header, or the form."""

    @model_validator(mode="after")
    def _needs_authorization_url(self) -> Self:
        if self.grant == "authorization_code" and not self.authorization_url.strip():
            raise ValueError("authorization_code needs an authorization_url")
        return self


class AwsSigV4Auth(FileModel):
    """AWS Signature Version 4. The keys sign the request and aren't sent themselves."""

    type: Literal["aws_sigv4"]
    access_key: Text
    secret_key: Text
    session_token: Text = ""
    region: Text
    service: Text


Auth = Annotated[
    InheritAuth
    | NoAuth
    | BearerAuth
    | BasicAuth
    | ApiKeyAuth
    | DigestAuth
    | OAuth2Auth
    | AwsSigV4Auth,
    Field(discriminator="type"),
]

INHERIT = InheritAuth(type="inherit")


# Bodies


class NoBody(FileModel):
    type: Literal["none"]


class JsonBody(FileModel):
    type: Literal["json"]
    content: Text = ""
    """The JSON as text, so it can hold variables anywhere."""


class FormBody(FileModel):
    """URL-encoded form fields."""

    type: Literal["form"]
    fields: list[Row] = []


class Part(FileModel):
    """One part of a multipart body: a text value, or a file."""

    name: Text
    value: Text = ""
    file: Text | None = None
    """Path of the file to send, inside the workspace or an allowed folder."""
    filename: Text | None = None
    """The file name the server sees. Defaults to the file's own name."""
    content_type: Text | None = None
    enabled: bool = True


class MultipartBody(FileModel):
    type: Literal["multipart"]
    parts: list[Part] = []


class TextBody(FileModel):
    """Raw text with a content type."""

    type: Literal["text"]
    content: Text = ""
    content_type: Text = "text/plain"


class BinaryBody(FileModel):
    """The bytes of a file."""

    type: Literal["binary"]
    file: Text
    """Path of the file to send, inside the workspace or an allowed folder."""
    content_type: Text = "application/octet-stream"


class GraphQLBody(FileModel):
    type: Literal["graphql"]
    query: Text = ""
    variables: Text = ""
    """The variables as JSON text. Empty means none."""
    operation_name: Text | None = None


Body = Annotated[
    NoBody | JsonBody | FormBody | MultipartBody | TextBody | BinaryBody | GraphQLBody,
    Field(discriminator="type"),
]

NO_BODY = NoBody(type="none")


class RequestSettings(FileModel):
    """Settings a request, folder or collection can set. Unset means the level above decides."""

    timeout_seconds: float | None = Field(default=None, gt=0, le=3600)
    follow_redirects: bool | None = None
    max_redirects: int | None = Field(default=None, ge=0, le=50)
    verify_tls: bool | None = None
    http2: bool | None = None

    @field_serializer("timeout_seconds")
    def _whole_seconds(self, value: float | None) -> float | int | None:
        return int(value) if value is not None and value.is_integer() else value


class EffectiveSettings(BaseModel):
    """Settings with every level applied. These are the defaults when no level sets one."""

    timeout_seconds: float = 30.0
    follow_redirects: bool = True
    max_redirects: int = 10
    verify_tls: bool = True
    http2: bool = False

    def over(self, settings: RequestSettings) -> "EffectiveSettings":
        return self.model_copy(update=settings.model_dump(exclude_none=True))


def _variables(value: object) -> object:
    if value is None:
        return {}
    if isinstance(value, dict):
        for key in value:  # pyright: ignore[reportUnknownVariableType]
            if not isinstance(key, str) or not _VARIABLE_KEY.match(key):
                raise ValueError(
                    f"{key!r} can't be a variable name. Use letters, digits, underscores, "
                    "dots or hyphens, starting with a letter or underscore."
                )
    return value  # pyright: ignore[reportUnknownVariableType]


Variables = Annotated[dict[str, Text], BeforeValidator(_variables)]


def _method(value: object) -> object:
    if isinstance(value, str) and not METHOD.match(value):
        raise ValueError("a method is one word, like GET or PURGE")
    return value


Method = Annotated[str, BeforeValidator(_method)]


class RequestDef(FileModel):
    """What a request file says, without its id."""

    name: Text | None = None
    """What the request is called. Defaults to the file's name."""
    method: Method = "GET"
    url: Text = ""
    """A full URL, or a path starting with `/` that is added to the collection's base URL."""
    query: list[Row] = []
    headers: list[Row] = []
    body: Body = NO_BODY
    auth: Auth = INHERIT
    variables: Variables = {}
    settings: RequestSettings = RequestSettings()


REQUEST_ID = re.compile(r"^req_[0-9a-f]{12}\Z")


class RequestFile(RequestDef):
    id: str | None = Field(default=None, pattern=r"^req_[0-9a-f]{12}$")
    """Set when Stelle first saves the request. It stays the same when the file is renamed
    or moved."""

    def definition(self) -> RequestDef:
        return RequestDef.model_validate(self.model_dump(exclude={"id"}))


class FolderFile(FileModel):
    """`folder.yaml`. Optional: a folder without one inherits everything."""

    name: Text | None = None
    auth: Auth = INHERIT
    variables: Variables = {}
    settings: RequestSettings = RequestSettings()
    order: list[Text] = []
    """Names of the requests and folders inside, in the order to show them. Anything not
    listed comes after, by name."""


class CollectionFile(FileModel):
    """`collection.yaml`."""

    name: Text | None = None
    base_url: Text = ""
    auth: Auth = NoAuth(type="none")
    variables: Variables = {}
    settings: RequestSettings = RequestSettings()
    order: list[Text] = []


class EnvironmentFile(FileModel):
    """`environments/<name>.yaml`."""

    name: Text | None = None
    variables: Variables = {}


def to_plain(model: FileModel) -> dict[str, Plain]:
    """The model as it's written to a file: defaults left out, `id` first."""
    data: dict[str, Plain] = model.model_dump(mode="json", exclude_defaults=True)
    if "id" in data:
        data = {"id": data.pop("id"), **data}
    return data
