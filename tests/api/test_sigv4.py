"""The SigV4 signer against AWS's test suite, every case in it."""

import hashlib
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import pytest

from stelle.api import sigv4

SUITE = Path(__file__).parent / "fixtures" / "sigv4"
CREDENTIALS = sigv4.Credentials("AKIDEXAMPLE", "wJalrXUtnFEMI/K7MDENG+bPxRfiCYEXAMPLEKEY")
NOW = datetime(2015, 8, 30, 12, 36, 0, tzinfo=UTC)
TOKEN_CASES = {"post-sts-header-before": True, "post-sts-header-after": False}


@dataclass
class RawRequest:
    method: str
    target: str
    headers: list[tuple[str, str]]
    body: bytes


def parse(text: str) -> RawRequest:
    """A request as the suite writes it. The target can hold spaces, and a header can
    go on over several lines."""
    head, _, body = text.replace("\r\n", "\n").partition("\n\n")
    first, *lines = head.split("\n")
    method, _, rest = first.partition(" ")
    target = rest.rsplit(" ", 1)[0]
    headers: list[tuple[str, str]] = []
    for line in lines:
        if not line:
            continue
        if line[:1] in (" ", "\t") and headers:
            name, value = headers[-1]
            headers[-1] = (name, f"{value}\n{line}")
        else:
            name, _, value = line.partition(":")
            headers.append((name, value))
    return RawRequest(method, target, headers, body.encode("utf-8"))


def cases() -> list[Path]:
    return sorted(p.parent for p in SUITE.rglob("*.req"))


def test_the_whole_suite_is_here() -> None:
    assert len(cases()) == 34


@pytest.mark.parametrize("case", cases(), ids=lambda p: p.relative_to(SUITE).as_posix())
def test_vector(case: Path) -> None:
    def read(suffix: str) -> str:
        return (case / f"{case.name}{suffix}").read_text(encoding="utf-8").replace("\r", "")

    raw = parse(read(".req"))
    host = next(v for n, v in raw.headers if n.lower() == "host")
    others = [
        (n, v)
        for n, v in raw.headers
        if n.lower() not in ("host", "x-amz-date", "x-amz-security-token")
    ]
    # The suite gives the session token in the canonical request, or in the readme for
    # the two cases that add it before and after signing.
    token = next(
        (
            line.split(":", 1)[1]
            for line in read(".creq").splitlines()
            if line.startswith("x-amz-security-token:")
        ),
        None,
    )
    if case.name in TOKEN_CASES:
        readme = (SUITE / "post-sts-token" / "readme.txt").read_text(encoding="utf-8")
        token = readme.split("value for X-Amz-Security-Token:")[1].strip()
    credentials = sigv4.Credentials(CREDENTIALS.access_key, CREDENTIALS.secret_key, token)
    path, query = sigv4.split_target(raw.target)
    signed = sigv4.sign(
        method=raw.method,
        host=host,
        path=path,
        query=query,
        headers=others,
        payload_hash=hashlib.sha256(raw.body).hexdigest(),
        credentials=credentials,
        region="us-east-1",
        service="service",
        now=NOW,
        sign_token=TOKEN_CASES.get(case.name, True),
    )
    assert signed.canonical_request == read(".creq")
    assert signed.string_to_sign == read(".sts")
    assert dict(signed.headers)["Authorization"] == read(".authz")
    if case.name == "post-sts-header-after":
        assert "x-amz-security-token" not in signed.signed_headers
        assert dict(signed.headers)["X-Amz-Security-Token"] == token
