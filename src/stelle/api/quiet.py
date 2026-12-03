"""Keeping Stelle's own sends out of other libraries' logs.

httpx logs each request's full address at INFO, and httpcore each response's headers
at DEBUG. Either can hold a secret: an API key in the query, a token in a cookie or a
token response. The history is the record of a send, with secrets masked, so their
records are dropped while Stelle is sending.
"""

import contextlib
import logging
from collections.abc import Generator
from contextvars import ContextVar

sending: ContextVar[bool] = ContextVar("stelle_api_sending", default=False)

LOGGERS = (
    "httpx",
    "httpcore.connection",
    "httpcore.http11",
    "httpcore.http2",
    "httpcore.proxy",
    "httpcore.socks",
    "authlib",
)


class QuietWhileSending(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        return not sending.get()


QUIET = QuietWhileSending()
for _name in LOGGERS:
    logging.getLogger(_name).addFilter(QUIET)


@contextlib.contextmanager
def quiet() -> Generator[None]:
    """Drop those libraries' records for what runs inside, in this context only."""
    token = sending.set(True)
    try:
        yield
    finally:
        sending.reset(token)
