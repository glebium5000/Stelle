"""Inputs and outputs of the API client's actions."""

import re
from datetime import datetime
from typing import Annotated, Literal, Self

from pydantic import BaseModel, Field, JsonValue, model_validator

from stelle.api.literals import LiteralSecret
from stelle.api.models import (
    ApiKeyAuth,
    BasicAuth,
    BearerAuth,
    DigestAuth,
    RequestDef,
    RequestFile,
)
from stelle.api.results import HeaderOut, HistoryItem, Hop, SentRequest, Timing
from stelle.api.store import CollectionInfo
from stelle.api.variables import SECRET_NAME, references
from stelle.core.errors import ErrorInfo
from stelle.core.redact import SECRET_REF_PREFIX

MCP_MAX_CHARS = 20_000
MCP_MAX_ITEMS = 200
USER_MAX_CHARS = 2_000_000
"""How much body text the UI and the CLI get in one result."""
USER_MAX_BINARY = 2 * 1024**2
"""How much of a binary body the UI and the CLI get, base64-encoded."""

_BRACED = re.compile(r"^\{\{\s*secret:(" + SECRET_NAME + r")\s*\}\}\Z")
_REFERENCE = rf"^secret:{SECRET_NAME}$"

Reference = Annotated[
    str, Field(max_length=300, description="A request as <collection>/<path>, or its id.")
]
Uses = Annotated[
    list[Annotated[str, Field(pattern=_REFERENCE)]],
    Field(
        max_length=50,
        description=(
            "The secrets this request sends, as secret:<name> references. api_read_request "
            "lists them. Naming them here is what asks the user to approve the send."
        ),
    ),
]
Wait = Annotated[
    float,
    Field(ge=0, le=300, description="How long to wait for the response before returning."),
]


def plain_references(request: RequestDef) -> RequestDef:
    """Write an auth field that is only `{{secret:name}}` as `secret:name`.

    They mean the same. The second is how the rest of Stelle refers to secrets, so the
    approval and audit records keep it readable instead of hiding it as a password.
    """
    auth = request.auth
    changes: dict[str, str] = {}
    if isinstance(auth, BearerAuth):
        changes = {"token": auth.token}
    elif isinstance(auth, BasicAuth | DigestAuth):
        changes = {"password": auth.password}
    elif isinstance(auth, ApiKeyAuth):
        changes = {"value": auth.value}
    updated = {
        key: f"{SECRET_REF_PREFIX}{m.group(1)}"
        for key, value in changes.items()
        if (m := _BRACED.match(value))
    }
    if not updated:
        return request
    return request.model_copy(update={"auth": auth.model_copy(update=updated)})


def _strings(value: JsonValue) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [s for item in value.values() for s in _strings(item)]
    if isinstance(value, list):
        return [s for item in value for s in _strings(item)]
    return []


def named_secrets(request: RequestDef) -> set[str]:
    """The secrets a request names in its own fields, as references."""
    found: set[str] = set()
    for text in _strings(request.model_dump(mode="json")):
        found |= {f"{SECRET_REF_PREFIX}{name}" for name in references(text)}
    return found


# Reading


class ListCollectionsIn(BaseModel):
    pass


class ListCollectionsOut(BaseModel):
    collections: list[CollectionInfo]


class ReadRequestIn(BaseModel):
    request: Reference
    environment: str | None = Field(
        default=None, max_length=100, description="The environment to work out `uses` with."
    )


class ReadRequestOut(BaseModel):
    path: str
    request: RequestFile
    """The request as its file has it. `{{variables}}` and `{{secret:name}}` are as
    written. A credential written out in full is `[redacted]` for MCP clients."""
    written_out: list[LiteralSecret] = []
    """Each field that holds a credential written out in full, rather than as a
    `{{secret:name}}` reference. `stelle api secrets move` puts one in the secret store."""
    uses: list[str] = []
    """The secrets sending it would send, as `secret:<name>`, inherited auth and variables
    included. Pass these to api_send_saved."""
    problem: str | None = None
    """Why `uses` couldn't be worked out, for example a variable that isn't defined."""


class ListEnvironmentsIn(BaseModel):
    collection: str = Field(min_length=1, max_length=100)


class EnvironmentOut(BaseModel):
    name: str
    """The file's name, which is what to pass as `environment`."""
    title: str
    variables: dict[str, str] = {}
    """Each variable as its file has it. A secret shows as its reference."""
    error: str | None = None


class ListEnvironmentsOut(BaseModel):
    collection: str
    environments: list[EnvironmentOut]


class HistoryIn(BaseModel):
    url: str | None = Field(default=None, max_length=1000, description="Text the URL contains.")
    method: str | None = Field(default=None, max_length=40)
    status: int | None = Field(default=None, ge=100, le=599, description="The HTTP status.")
    since: datetime | None = None
    until: datetime | None = None
    limit: int = Field(default=50, ge=1, le=200)
    offset: int = Field(default=0, ge=0)


class HistoryOut(BaseModel):
    total: int
    sends: list[HistoryItem]


class GetResponseIn(BaseModel):
    send_id: str = Field(min_length=1, max_length=40)
    offset: int = Field(default=0, ge=0, description="Where in the body's text to start.")
    raw: bool = Field(
        default=False,
        description="Return the body's text as it is, without cutting long JSON arrays.",
    )


class ResponseOut(BaseModel):
    status: int
    reason: str = ""
    http_version: str = ""
    url: str = ""
    headers: list[HeaderOut] = []
    size_bytes: int = 0
    content_type: str | None = None
    body_text: str | None = None
    """The body as text, when it is text."""
    body_base64: str | None = None
    """A binary body, base64-encoded. Never sent to MCP clients."""
    body_path: str | None = None
    """Where the whole body is, relative to the workspace, when it was too big to keep."""
    body_note: str | None = None
    """What was left out of the body here, and how to read it."""


class SendOut(BaseModel):
    status: Literal["done", "running", "cancelled", "failed"]
    send_id: str
    """The send's id in the history, for api_get_response, api_send_status and
    api_cancel_send."""
    elapsed_seconds: float = 0.0
    request: SentRequest | None = None
    response: ResponseOut | None = None
    timing: Timing | None = None
    redirects: list[Hop] = []
    uses: list[str] = []
    warnings: list[str] = []
    error: ErrorInfo | None = None
    note: str | None = None


# Sending


class SendSavedIn(BaseModel):
    request: Reference
    environment: str | None = Field(default=None, max_length=100)
    uses: Uses = []
    wait_seconds: Wait = 30.0


class SendIn(BaseModel):
    request: RequestDef
    collection: str | None = Field(
        default=None,
        max_length=100,
        description="A collection to take the base URL, auth, variables and cookies from.",
    )
    environment: str | None = Field(default=None, max_length=100)
    uses: Uses = []
    wait_seconds: Wait = 30.0

    @model_validator(mode="after")
    def _name_secrets(self) -> Self:
        # A secret the request names goes into `uses`, so the dispatcher sees a
        # secret: reference in the call and asks the user every time.
        self.request = plain_references(self.request)
        self.uses = sorted(set(self.uses) | named_secrets(self.request))
        return self


class SendRefIn(BaseModel):
    send_id: str = Field(min_length=1, max_length=40)


# Saving


class SaveRequestIn(BaseModel):
    request: Reference
    definition: RequestDef


class SaveRequestOut(BaseModel):
    path: str
    id: str
    created: bool
    changed: bool
    diff: str
    """The change to the file as a unified diff. Empty when nothing changed."""
    sha256: str | None = None
    """The saved file's hash. None from api_request_diff, which saves nothing."""
