"""The HTTP server the API client's tests send to.

It echoes what it receives and misbehaves on request: redirects and a redirect
loop, each auth type, cookies, compressed, chunked, slow and large responses,
images, binary and invalid JSON. `running()` starts it on a free port in a
thread, with TLS when given a certificate.
"""
# brotli ships no type stubs.
# pyright: reportMissingTypeStubs=false, reportUnknownMemberType=false
# pyright: reportUnknownArgumentType=false

import asyncio
import base64
import contextlib
import gzip
import hashlib
import json
import socket
import struct
import threading
import time
import zlib
from collections.abc import AsyncIterator, Callable, Generator
from dataclasses import dataclass
from pathlib import Path
from typing import TypedDict

import brotli
import uvicorn
from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse, RedirectResponse, StreamingResponse
from starlette.datastructures import UploadFile
from starlette.types import ASGIApp, Receive, Scope, Send

HOST = "127.0.0.1"
REALM = "stelle-tests"
NONCE = "dcd98b7102dd2f0e8b11d0f600bfb0c093"
CHUNK = bytes(range(256)) * 256  # 64 KiB


def png() -> bytes:
    """A valid 1x1 red PNG."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    header = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    pixels = zlib.compress(b"\x00\xff\x00\x00")
    return (
        b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", pixels) + chunk(b"IEND", b"")
    )


def _md5(text: str) -> str:
    return hashlib.md5(text.encode("utf-8")).hexdigest()


def _digest_params(header: str) -> dict[str, str]:
    params: dict[str, str] = {}
    for item in header.split(","):
        key, _, value = item.strip().partition("=")
        params[key] = value.strip('"')
    return params


class Hit(TypedDict):
    """One request the server got."""

    method: str
    path: str
    query: str
    host: str
    headers: list[list[str]]


class _Recorder:
    """Notes every request the server gets, so tests can tell what was really sent."""

    def __init__(self, app: ASGIApp, hits: list[Hit]) -> None:
        self._app = app
        self._hits = hits

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            headers = [[k.decode("latin-1"), v.decode("latin-1")] for k, v in scope["headers"]]
            self._hits.append(
                {
                    "method": scope["method"],
                    "path": scope["path"],
                    "query": scope["query_string"].decode("latin-1"),
                    "host": next((v for k, v in headers if k == "host"), ""),
                    "headers": headers,
                }
            )
        await self._app(scope, receive, send)


def create_app() -> FastAPI:
    app = FastAPI()
    app.state.hits = []

    app.add_middleware(_Recorder, hits=app.state.hits)

    async def echo(request: Request) -> JSONResponse:
        raw = await request.body()
        content_type = request.headers.get("content-type", "")
        out: dict[str, object] = {
            "method": request.method,
            "path": request.url.path,
            "url": str(request.url),
            "query": [[k, v] for k, v in request.query_params.multi_items()],
            "headers": [[k, v] for k, v in request.headers.items()],
            "body": raw.decode("utf-8", errors="replace"),
            "body_base64": base64.b64encode(raw).decode("ascii"),
            "size": len(raw),
        }
        if content_type.startswith("multipart/form-data") or content_type.startswith(
            "application/x-www-form-urlencoded"
        ):
            form = await request.form()
            fields: list[dict[str, object]] = []
            for name, value in form.multi_items():
                if isinstance(value, UploadFile):
                    data = await value.read()
                    fields.append(
                        {
                            "name": name,
                            "filename": value.filename,
                            "content_type": value.content_type,
                            "size": len(data),
                            "sha256": hashlib.sha256(data).hexdigest(),
                        }
                    )
                else:
                    fields.append({"name": name, "value": value})
            out["form"] = fields
        if content_type.startswith("application/json"):
            with contextlib.suppress(ValueError):
                out["json"] = json.loads(raw)
        return JSONResponse(out)

    methods = ["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "PURGE", "HEAD"]
    app.add_api_route("/echo", echo, methods=methods)
    app.add_api_route("/echo/{rest:path}", echo, methods=methods)

    @app.get("/hits")
    def hits() -> list[dict[str, object]]:  # pyright: ignore[reportUnusedFunction]
        return app.state.hits  # type: ignore[no-any-return]

    @app.api_route("/status/{code}", methods=methods)
    def status(code: int) -> Response:  # pyright: ignore[reportUnusedFunction]
        return Response(content=f"status {code}", status_code=code, media_type="text/plain")

    # Redirects

    @app.api_route("/redirect/{n}", methods=methods)
    def redirect(n: int, status: int = 302) -> Response:  # pyright: ignore[reportUnusedFunction]
        target = "/echo" if n <= 1 else f"/redirect/{n - 1}?status={status}"
        return RedirectResponse(target, status_code=status)

    @app.api_route("/redirect-to", methods=methods)
    def redirect_to(url: str, status: int = 302) -> Response:  # pyright: ignore[reportUnusedFunction]
        return RedirectResponse(url, status_code=status)

    @app.get("/redirect-loop")
    def redirect_loop() -> Response:  # pyright: ignore[reportUnusedFunction]
        return RedirectResponse("/redirect-loop", status_code=302)

    # Auth

    def denied(challenge: str) -> Response:
        return Response(status_code=401, headers={"WWW-Authenticate": challenge})

    @app.get("/auth/basic/{user}/{password}")
    def basic(user: str, password: str, request: Request) -> Response:  # pyright: ignore[reportUnusedFunction]
        expected = "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode("ascii")
        if request.headers.get("authorization") != expected:
            return denied(f'Basic realm="{REALM}"')
        return JSONResponse({"authenticated": True, "user": user})

    @app.get("/auth/bearer/{token}")
    def bearer(token: str, request: Request) -> Response:  # pyright: ignore[reportUnusedFunction]
        if request.headers.get("authorization") != f"Bearer {token}":
            return denied("Bearer")
        return JSONResponse({"authenticated": True})

    @app.get("/auth/api-key/{place}/{name}/{value}")
    def api_key(place: str, name: str, value: str, request: Request) -> Response:  # pyright: ignore[reportUnusedFunction]
        got = request.headers.get(name) if place == "header" else request.query_params.get(name)
        if got != value:
            return Response(status_code=401)
        return JSONResponse({"authenticated": True})

    @app.api_route("/auth/digest/{user}/{password}", methods=["GET", "POST"])
    async def digest(user: str, password: str, request: Request) -> Response:  # pyright: ignore[reportUnusedFunction]
        challenge = f'Digest realm="{REALM}", nonce="{NONCE}", qop="auth", algorithm=MD5'
        header = request.headers.get("authorization", "")
        if not header.startswith("Digest "):
            return denied(challenge)
        p = _digest_params(header[len("Digest ") :])
        ha1 = _md5(f"{user}:{REALM}:{password}")
        ha2 = _md5(f"{request.method}:{p.get('uri', '')}")
        expected = _md5(
            f"{ha1}:{NONCE}:{p.get('nc', '')}:{p.get('cnonce', '')}:{p.get('qop', '')}:{ha2}"
        )
        if p.get("username") != user or p.get("response") != expected:
            return denied(challenge)
        body = await request.body()
        return JSONResponse({"authenticated": True, "user": user, "size": len(body)})

    # Cookies

    @app.get("/cookies/set")
    def set_cookies(request: Request) -> Response:  # pyright: ignore[reportUnusedFunction]
        response = JSONResponse({"set": dict(request.query_params)})
        for name, value in request.query_params.items():
            response.set_cookie(name, value, path="/")
        return response

    @app.get("/cookies")
    def cookies(request: Request) -> dict[str, str]:  # pyright: ignore[reportUnusedFunction]
        return dict(request.cookies)

    # Encodings and shapes

    payload = json.dumps({"compressed": True, "text": "stelle " * 200}).encode("utf-8")

    @app.get("/gzip")
    def gzipped() -> Response:  # pyright: ignore[reportUnusedFunction]
        return Response(
            gzip.compress(payload),
            media_type="application/json",
            headers={"Content-Encoding": "gzip"},
        )

    @app.get("/brotli")
    def brotlied() -> Response:  # pyright: ignore[reportUnusedFunction]
        return Response(
            brotli.compress(payload),
            media_type="application/json",
            headers={"Content-Encoding": "br"},
        )

    @app.get("/chunked")
    def chunked(n: int = 5) -> StreamingResponse:  # pyright: ignore[reportUnusedFunction]
        async def parts() -> AsyncIterator[bytes]:
            for index in range(n):
                yield f"chunk {index}\n".encode()
                await asyncio.sleep(0)

        return StreamingResponse(parts(), media_type="text/plain")

    @app.get("/slow")
    async def slow(request: Request, seconds: float = 5.0) -> dict[str, float]:  # pyright: ignore[reportUnusedFunction]
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if await request.is_disconnected():
                break
            await asyncio.sleep(0.02)
        return {"slept": seconds}

    @app.get("/drip")
    def drip(chunks: int = 5, delay: float = 0.1) -> StreamingResponse:  # pyright: ignore[reportUnusedFunction]
        async def parts() -> AsyncIterator[bytes]:
            for index in range(chunks):
                await asyncio.sleep(delay)
                yield f"drip {index}\n".encode()

        return StreamingResponse(parts(), media_type="text/plain")

    @app.get("/large")
    def large(kb: int = 1024, content_type: str = "application/octet-stream") -> StreamingResponse:  # pyright: ignore[reportUnusedFunction]
        total = kb * 1024

        async def parts() -> AsyncIterator[bytes]:
            sent = 0
            while sent < total:
                piece = CHUNK[: min(len(CHUNK), total - sent)]
                sent += len(piece)
                yield piece

        return StreamingResponse(
            parts(), media_type=content_type, headers={"Content-Length": str(total)}
        )

    @app.get("/large-text")
    def large_text(kb: int = 1024, word: str = "stelle") -> StreamingResponse:  # pyright: ignore[reportUnusedFunction]
        line = (f"{word} " * 20).encode("utf-8")[:63] + b"\n"
        total = kb * 1024

        async def parts() -> AsyncIterator[bytes]:
            sent = 0
            block = line * 1024
            while sent < total:
                piece = block[: min(len(block), total - sent)]
                sent += len(piece)
                yield piece

        return StreamingResponse(parts(), media_type="text/plain; charset=utf-8")

    @app.get("/image.png")
    def image() -> Response:  # pyright: ignore[reportUnusedFunction]
        return Response(png(), media_type="image/png")

    @app.get("/binary")
    def binary() -> Response:  # pyright: ignore[reportUnusedFunction]
        return Response(bytes(range(256)), media_type="application/octet-stream")

    @app.get("/invalid-json")
    def invalid_json() -> Response:  # pyright: ignore[reportUnusedFunction]
        return Response('{"broken": ', media_type="application/json")

    @app.get("/json-array")
    def json_array(n: int = 500) -> list[dict[str, int]]:  # pyright: ignore[reportUnusedFunction]
        return [{"n": index} for index in range(n)]

    @app.get("/latin1")
    def latin1() -> Response:  # pyright: ignore[reportUnusedFunction]
        return Response("café".encode("latin-1"), media_type="text/plain; charset=iso-8859-1")

    return app


@dataclass
class TestServer:
    __test__ = False  # not a test class, whatever pytest makes of the name

    app: FastAPI
    port: int
    scheme: str = "http"

    @property
    def url(self) -> str:
        return f"{self.scheme}://{HOST}:{self.port}"

    def other_host(self) -> str:
        """The same server under another host name, for cross-host redirects."""
        return f"{self.scheme}://localhost:{self.port}"

    @property
    def hits(self) -> list[Hit]:
        hits: list[Hit] = self.app.state.hits
        return hits

    def sent(self, index: int = -1) -> dict[str, str]:
        """The headers of one request the server got, the last one by default."""
        return dict(self.hits[index]["headers"])

    def clear(self) -> None:
        self.app.state.hits.clear()

    def paths(self) -> list[str]:
        return [hit["path"] for hit in self.hits]


@contextlib.contextmanager
def running(
    certfile: Path | None = None,
    keyfile: Path | None = None,
    make: Callable[[int], FastAPI] | None = None,
) -> Generator[TestServer]:
    """Serve an app on a free port. `make` builds it from the port; the default is
    the echo server above."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind((HOST, 0))
    port: int = sock.getsockname()[1]
    app = make(port) if make else create_app()
    if not hasattr(app.state, "hits"):
        app.state.hits = []
    config = uvicorn.Config(
        app,
        log_level="critical",
        access_log=False,
        lifespan="off",
        ssl_certfile=str(certfile) if certfile else None,
        ssl_keyfile=str(keyfile) if keyfile else None,
        timeout_graceful_shutdown=1,
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started:
        if time.monotonic() > deadline:
            raise RuntimeError("the test server didn't start")
        time.sleep(0.01)
    try:
        yield TestServer(app, port, "https" if certfile else "http")
    finally:
        server.should_exit = True
        thread.join(timeout=5)
        sock.close()
