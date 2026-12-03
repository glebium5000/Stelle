"""What a send leaves behind: the request as sent, the response and the timing.

These are the models history stores and the actions return. Nothing in them
holds a secret's value: the request is the masked one, and response headers
and bodies have known secrets replaced before they get here.
"""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel

from stelle.core.errors import ErrorInfo

Outcome = Literal["done", "failed", "cancelled"]


class HeaderOut(BaseModel):
    name: str
    value: str


class SentRequest(BaseModel):
    """The request as it went out, with each secret as `secret:<name>`."""

    method: str
    url: str
    headers: list[HeaderOut] = []
    body: str | None = None
    """The body as text, up to 100,000 characters. Files are named, not included."""


class Timing(BaseModel):
    total_ms: float
    """From starting to send until the last byte of the body, redirects included."""
    ttfb_ms: float | None = None
    """From sending the final request until its response headers arrived."""
    download_ms: float | None = None
    """Reading the final response's body."""
    connect_ms: float | None = None
    """Opening the connection, which includes looking the host up. None when a connection
    was reused."""
    tls_ms: float | None = None
    """The TLS handshake. None over plain HTTP."""


class Hop(BaseModel):
    """One redirect that was followed."""

    status: int
    method: str
    url: str
    location: str
    elapsed_ms: float


class BodyInfo(BaseModel):
    size_bytes: int = 0
    """The body's size after decompression."""
    wire_bytes: int = 0
    """Bytes read from the network for the body."""
    content_type: str | None = None
    is_text: bool = False
    charset: str | None = None
    stored_bytes: int = 0
    """How much of the body history holds."""
    truncated: bool = False
    """The body was bigger than history keeps. `path` has all of it."""
    path: str | None = None
    """Where the whole body is, relative to the workspace, when it was too big to keep."""


class ResponseInfo(BaseModel):
    status: int
    reason: str = ""
    http_version: str = ""
    url: str = ""
    """The address that answered, after redirects."""
    headers: list[HeaderOut] = []
    body: BodyInfo = BodyInfo()


class HistoryEntry(BaseModel):
    id: str
    started_at: datetime
    actor: str
    outcome: Outcome
    error: ErrorInfo | None = None
    collection: str | None = None
    request_path: str | None = None
    request_id: str | None = None
    environment: str | None = None
    request: SentRequest
    response: ResponseInfo | None = None
    timing: Timing | None = None
    redirects: list[Hop] = []
    uses: list[str] = []
    """The secrets the request sent, as `secret:<name>` references."""
    warnings: list[str] = []


class HistoryItem(BaseModel):
    """One row of a history search."""

    id: str
    started_at: datetime
    actor: str
    outcome: Outcome
    method: str
    url: str
    status: int | None = None
    duration_ms: float | None = None
    size_bytes: int | None = None
    error_code: str | None = None
    collection: str | None = None
    request_path: str | None = None
    environment: str | None = None
