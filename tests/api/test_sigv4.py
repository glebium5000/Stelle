"""The SigV4 signer against AWS's test suite, every case in it, and signed sends
checked against what the test server received."""

import hashlib
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import pytest

from stelle.api import sigv4
from stelle.api.engine import ApiEngine
from stelle.api.models import RequestDef
from stelle.core.errors import StelleError
from tests.api.conftest import Write, allow, run
from tests.api.server import Hit, TestServer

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


# Sending with SigV4: the signature covers the request as it went out


AWS_KEY = "AKIDSTELLETEST0001"
AWS_SECRET = "aws-secret-9Kq2Lm7Xv4Pz8Rw1"
AWS_TOKEN = "aws-session-token-Zq81Lp0Vm3"
_AUTHZ = re.compile(
    r"AWS4-HMAC-SHA256 Credential=(?P<key>[^/]+)/(?P<date>\d{8})/(?P<region>[^/]+)/"
    r"(?P<service>[^/]+)/aws4_request, SignedHeaders=(?P<signed>[^,]+), "
    r"Signature=(?P<signature>[0-9a-f]{64})\Z"
)


@pytest.fixture
def aws(engine: ApiEngine, write: Write, target: TestServer) -> str:
    """A collection that signs with SigV4, keys in the secret store. Returns its name."""
    for name, value in (("aws_key", AWS_KEY), ("aws_secret", AWS_SECRET), ("aws_token", AWS_TOKEN)):
        engine.secrets.store.set(name, value)
        allow(engine, name, "127.0.0.1")
    write(
        "aws/collection.yaml",
        f"""
        base_url: {target.url}
        variables:
          region: eu-west-2
          greeting: hello
        auth:
          type: aws_sigv4
          access_key: "{{{{secret:aws_key}}}}"
          secret_key: "{{{{secret:aws_secret}}}}"
          region: "{{{{region}}}}"
          service: execute-api
        """,
    )
    return "aws"


def _verify(hit: Hit, payload_hash: str, secret_key: str = AWS_SECRET) -> re.Match[str]:
    """Sign what the server received again and check the signatures match."""
    headers = {k: v for k, v in hit["headers"]}
    match = _AUTHZ.match(headers["authorization"])
    assert match is not None, headers["authorization"]
    signed = match["signed"].split(";")
    pairs = [(k, v) for k, v in hit["headers"] if k in signed and k != "host"]
    when = datetime.strptime(headers["x-amz-date"], "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
    again = sigv4.sign(
        method=hit["method"],
        host=hit["host"],
        path=hit["path"],
        query=hit["query"],
        headers=pairs,
        payload_hash=payload_hash,
        credentials=sigv4.Credentials(
            match["key"], secret_key, headers.get("x-amz-security-token")
        ),
        region=match["region"],
        service=match["service"],
        now=when,
    )
    assert again.signed_headers == match["signed"]
    assert again.signature == match["signature"]
    return match


def test_a_signed_send_matches_what_the_server_received(
    engine: ApiEngine, aws: str, target: TestServer
) -> None:
    request = RequestDef.model_validate(
        {
            "url": "/echo?b=2&a=1&{{greeting}}=x",
            "headers": [{"name": "X-Custom", "value": "{{greeting}}  there"}],
        }
    )
    entry = run(engine, request, collection=aws)
    assert entry.outcome == "done", entry.error
    hit = target.hits[-1]
    match = _verify(hit, sigv4.EMPTY_SHA256)
    assert match["key"] == AWS_KEY and match["region"] == "eu-west-2"
    assert "x-custom" in match["signed"].split(";")
    assert "x-amz-content-sha256" not in dict(hit["headers"])

    # What Stelle keeps shows neither key nor signature.
    kept = entry.model_dump_json()
    assert AWS_SECRET not in kept and AWS_KEY not in kept
    assert match["signature"] not in kept
    authorization = next(h.value for h in entry.request.headers if h.name == "Authorization")
    assert "Signature=[redacted]" in authorization
    assert "Credential=secret:aws_key/" in authorization


def test_s3_signs_the_body_hash_and_sends_it(
    engine: ApiEngine, aws: str, target: TestServer
) -> None:
    body = '{"hello": "world"}'
    request = RequestDef.model_validate(
        {
            "method": "PUT",
            "url": "/echo/bucket/key.json",
            "auth": {
                "type": "aws_sigv4",
                "access_key": "{{secret:aws_key}}",
                "secret_key": "{{secret:aws_secret}}",
                "session_token": "{{secret:aws_token}}",
                "region": "us-east-1",
                "service": "s3",
            },
            "body": {"type": "json", "content": body},
        }
    )
    entry = run(engine, request, collection=aws)
    assert entry.outcome == "done", entry.error
    hit = target.hits[-1]
    digest = hashlib.sha256(body.encode()).hexdigest()
    headers = dict(hit["headers"])
    assert headers["x-amz-content-sha256"] == digest
    assert headers["x-amz-security-token"] == AWS_TOKEN
    match = _verify(hit, digest)
    assert "x-amz-security-token" in match["signed"].split(";")
    assert AWS_TOKEN not in entry.model_dump_json()


def test_each_redirect_is_signed_again_and_another_host_gets_nothing(
    engine: ApiEngine, aws: str, target: TestServer
) -> None:
    same = RequestDef(url="/redirect-to?url=/echo/next")
    assert run(engine, same, collection=aws).outcome == "done"
    first, second = target.hits[-2:]
    _verify(first, sigv4.EMPTY_SHA256)
    _verify(second, sigv4.EMPTY_SHA256)
    assert second["path"] == "/echo/next"

    target.clear()
    away = RequestDef(url=f"/redirect-to?url={target.other_host()}/echo")
    entry = run(engine, away, collection=aws)
    assert entry.outcome == "done", entry.error
    landed = dict(target.hits[-1]["headers"])
    assert target.hits[-1]["host"].startswith("localhost")
    assert "authorization" not in landed
    assert not any(name.startswith("x-amz-") for name in landed)


def test_sigv4_needs_a_region_and_a_service(engine: ApiEngine, aws: str) -> None:
    request = RequestDef.model_validate(
        {
            "url": "/echo",
            "auth": {
                "type": "aws_sigv4",
                "access_key": "{{secret:aws_key}}",
                "secret_key": "{{secret:aws_secret}}",
                "region": "{{nowhere}}",
                "service": "s3",
            },
            "variables": {"nowhere": ""},
        }
    )
    with pytest.raises(StelleError) as caught:
        run(engine, request, collection=aws)
    assert caught.value.code == "invalid_auth"


def test_sigv4_keys_must_be_allowed_to_the_host(engine: ApiEngine, aws: str) -> None:
    allow(engine, "aws_secret", "*.amazonaws.com")
    with pytest.raises(StelleError) as caught:
        run(engine, RequestDef(url="/echo"), collection=aws)
    assert caught.value.code == "secret_host_not_allowed"
    assert "aws_secret" in caught.value.message
