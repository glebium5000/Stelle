"""Cookie jars, one per collection and environment, under `.stelle/api/cookies/`.

A send loads its jar, lets httpx add and drop cookies as responses set them,
and saves it again. The files are private like the rest of `.stelle/`, since a
session cookie is as good as a password.
"""

import json
import threading
import time
from http.cookiejar import Cookie, CookieJar
from pathlib import Path

from pydantic import BaseModel, ValidationError

from stelle.core import fileops
from stelle.core.private_files import write_private


class StoredCookie(BaseModel):
    name: str
    value: str
    domain: str
    path: str = "/"
    secure: bool = False
    expires: int | None = None
    domain_specified: bool = False
    domain_initial_dot: bool = False
    path_specified: bool = True
    http_only: bool = False


class _JarFile(BaseModel):
    version: int = 1
    cookies: list[StoredCookie] = []


class CookieStore:
    def __init__(self, folder: Path) -> None:
        self._folder = folder
        self._lock = threading.Lock()

    def path(self, collection: str, environment: str | None) -> Path:
        name = f"environment-{environment}.json" if environment else "no-environment.json"
        return self._folder / collection / name

    def load(self, collection: str, environment: str | None) -> CookieJar:
        jar = CookieJar()
        now = time.time()
        for item in self.stored(collection, environment):
            if item.expires is not None and item.expires <= now:
                continue
            jar.set_cookie(_to_cookie(item))
        return jar

    def stored(self, collection: str, environment: str | None) -> list[StoredCookie]:
        """The cookies in a jar. Their values are as sensitive as passwords."""
        try:
            text = self.path(collection, environment).read_text(encoding="utf-8")
            return _JarFile.model_validate_json(text).cookies
        except (OSError, ValidationError, ValueError):
            return []

    def save(self, collection: str, environment: str | None, jar: CookieJar) -> None:
        cookies = sorted((_from_cookie(c) for c in jar), key=lambda c: (c.domain, c.path, c.name))
        data = _JarFile(cookies=cookies).model_dump()
        with self._lock:
            write_private(
                self.path(collection, environment), json.dumps(data, indent=2).encode("utf-8")
            )

    def clear(self, collection: str, environment: str | None) -> int:
        """Empty a jar. Returns how many cookies it held."""
        count = len(self.stored(collection, environment))
        with self._lock:
            fileops.unlink_quietly(self.path(collection, environment))
        return count


def _from_cookie(cookie: Cookie) -> StoredCookie:
    return StoredCookie(
        name=cookie.name,
        value=cookie.value or "",
        domain=cookie.domain,
        path=cookie.path,
        secure=cookie.secure,
        expires=cookie.expires,
        domain_specified=cookie.domain_specified,
        domain_initial_dot=cookie.domain_initial_dot,
        path_specified=cookie.path_specified,
        http_only=cookie.has_nonstandard_attr("HttpOnly"),
    )


def _to_cookie(item: StoredCookie) -> Cookie:
    return Cookie(
        version=0,
        name=item.name,
        value=item.value,
        port=None,
        port_specified=False,
        domain=item.domain,
        domain_specified=item.domain_specified,
        domain_initial_dot=item.domain_initial_dot,
        path=item.path,
        path_specified=item.path_specified,
        secure=item.secure,
        expires=item.expires,
        discard=item.expires is None,
        comment=None,
        comment_url=None,
        rest={"HttpOnly": ""} if item.http_only else {},
    )
