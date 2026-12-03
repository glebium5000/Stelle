"""AWS Signature Version 4, written out from AWS's description of it.

`sign()` takes a request as it will go on the wire and returns the headers to add:
`X-Amz-Date`, `Authorization` and, when there is one, `X-Amz-Security-Token`, plus
`X-Amz-Content-SHA256` for S3. The engine calls it for every request it sends,
redirects included, after everything else about the request is settled, so the
signature covers what is sent.

The steps are AWS's: a canonical request, a string to sign, a key derived from the
secret key, the date, region and service, and an HMAC of the string with that key.
`tests/api/fixtures/sigv4/` holds AWS's test suite, which these functions pass.
"""

import hashlib
import hmac
import posixpath
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from urllib.parse import quote, unquote_plus

ALGORITHM = "AWS4-HMAC-SHA256"
EMPTY_SHA256 = hashlib.sha256(b"").hexdigest()
UNSIGNED_HEADERS = frozenset(
    {"authorization", "user-agent", "expect", "x-amzn-trace-id", "connection"}
)
"""Headers left out of the signature. Proxies and the HTTP stack may change them."""

_SPACES = re.compile(r"\s+")


@dataclass(frozen=True)
class Credentials:
    access_key: str
    secret_key: str = field(repr=False)
    session_token: str | None = field(default=None, repr=False)


@dataclass(frozen=True)
class Signed:
    """What signing adds to a request, and the parts the tests check."""

    headers: list[tuple[str, str]]
    canonical_request: str
    string_to_sign: str
    signed_headers: str
    signature: str
    scope: str


def amz_date(now: datetime | None = None) -> str:
    return (now or datetime.now(UTC)).astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")


def normalise_path(path: str) -> str:
    """Remove `.` and `..` segments and repeated slashes, keeping a trailing slash."""
    if not path:
        return "/"
    normal = posixpath.normpath(path)
    if normal.startswith("//"):
        normal = "/" + normal.lstrip("/")
    if normal == ".":
        normal = "/"
    if path.endswith("/") and not normal.endswith("/"):
        normal += "/"
    return normal


def canonical_path(path: str, service: str) -> str:
    """The path as AWS signs it.

    S3 signs the path as it was sent. Every other service normalises it and encodes it
    once more, so a path sent with `%20` is signed with `%2520`.
    """
    if service == "s3":
        return path or "/"
    return quote(normalise_path(path), safe="/~")


def _aws_quote(text: str) -> str:
    return quote(text, safe="-_.~")


def canonical_query(query: str) -> str:
    """Each name and value decoded, encoded AWS's way, then sorted by name and value."""
    pairs: list[tuple[str, str]] = []
    for item in query.split("&"):
        if not item:
            continue
        name, _, value = item.partition("=")
        pairs.append((_aws_quote(unquote_plus(name)), _aws_quote(unquote_plus(value))))
    return "&".join(f"{name}={value}" for name, value in sorted(pairs))


def canonical_headers(headers: Iterable[tuple[str, str]]) -> tuple[str, str]:
    """The canonical header block and the signed header list.

    Names in lower case, values trimmed with runs of spaces made one, and a header
    sent more than once joined with commas in the order sent.
    """
    merged: dict[str, list[str]] = {}
    for name, value in headers:
        merged.setdefault(name.strip().lower(), []).append(_SPACES.sub(" ", value.strip()))
    names = sorted(merged)
    block = "".join(f"{name}:{','.join(merged[name])}\n" for name in names)
    return block, ";".join(names)


def canonical_request(
    method: str,
    path: str,
    query: str,
    headers: Sequence[tuple[str, str]],
    payload_hash: str,
    service: str,
) -> tuple[str, str]:
    """The canonical request and its signed header list."""
    block, signed = canonical_headers(headers)
    text = "\n".join(
        [
            method.upper(),
            canonical_path(path, service),
            canonical_query(query),
            block,
            signed,
            payload_hash,
        ]
    )
    return text, signed


def signing_key(secret_key: str, date: str, region: str, service: str) -> bytes:
    key = _hmac(f"AWS4{secret_key}".encode(), date)
    key = _hmac(key, region)
    key = _hmac(key, service)
    return _hmac(key, "aws4_request")


def _hmac(key: bytes, text: str) -> bytes:
    return hmac.new(key, text.encode("utf-8"), hashlib.sha256).digest()


def sign(
    *,
    method: str,
    host: str,
    path: str,
    query: str,
    headers: Sequence[tuple[str, str]],
    payload_hash: str,
    credentials: Credentials,
    region: str,
    service: str,
    now: datetime | None = None,
    sign_token: bool = True,
) -> Signed:
    """Sign a request.

    `host` is the `Host` header as it is sent, with the port when it isn't the
    default. `path` and `query` are as they go on the wire. `headers` are the other
    headers the request carries; those in `UNSIGNED_HEADERS`, `Host` and any
    `X-Amz-*` ones Stelle sets itself are left out. With `sign_token` false the
    session token is added after signing, which some services want.
    """
    stamp = amz_date(now)
    date = stamp[:8]
    own = {"host", "x-amz-date", "x-amz-security-token", "x-amz-content-sha256"}
    added: list[tuple[str, str]] = [("X-Amz-Date", stamp)]
    if service == "s3":
        added.append(("X-Amz-Content-SHA256", payload_hash))
    if credentials.session_token and sign_token:
        added.append(("X-Amz-Security-Token", credentials.session_token))
    signed_pairs = [
        (name, value)
        for name, value in headers
        if name.lower() not in UNSIGNED_HEADERS and name.lower() not in own
    ]
    signed_pairs += [("Host", host), *added]
    creq, signed_names = canonical_request(method, path, query, signed_pairs, payload_hash, service)
    scope = f"{date}/{region}/{service}/aws4_request"
    string_to_sign = "\n".join(
        [ALGORITHM, stamp, scope, hashlib.sha256(creq.encode("utf-8")).hexdigest()]
    )
    signature = hmac.new(
        signing_key(credentials.secret_key, date, region, service),
        string_to_sign.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    authorization = (
        f"{ALGORITHM} Credential={credentials.access_key}/{scope}, "
        f"SignedHeaders={signed_names}, Signature={signature}"
    )
    out = [*added, ("Authorization", authorization)]
    if credentials.session_token and not sign_token:
        out.append(("X-Amz-Security-Token", credentials.session_token))
    return Signed(
        headers=out,
        canonical_request=creq,
        string_to_sign=string_to_sign,
        signed_headers=signed_names,
        signature=signature,
        scope=scope,
    )


def split_target(target: str) -> tuple[str, str]:
    """A request target split into its path and its query, both as sent."""
    path, _, query = target.partition("?")
    return path, query
