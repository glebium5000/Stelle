"""Errors raised by the core.

Every error has a stable `code` that the HTTP API, CLI and MCP tools pass on
unchanged, and a message that says what went wrong and what to do next.
"""

from typing import Literal

from pydantic import BaseModel

ErrorCode = Literal[
    "not_a_workspace",
    "workspace_exists",
    "invalid_settings",
    "invalid_actor",
    "action_not_found",
    "action_already_registered",
    "invalid_arguments",
    "approval_required",
    "approval_not_found",
    "approval_already_decided",
    "approval_not_allowed",
    "approval_expired",
    "allowance_not_permitted",
    "secret_not_found",
    "invalid_secret_name",
    "secret_backend_unavailable",
    "secret_store_read_only",
    "wrong_passphrase",
    "audit_chain_broken",
    "server_already_running",
    "server_not_started",
    "no_free_port",
    "internal_error",
]


class ErrorInfo(BaseModel):
    """An error as it is stored in an approval or returned to a client."""

    code: str
    message: str


class StelleError(Exception):
    """Base class for every error the core raises on purpose."""

    def __init__(self, code: ErrorCode, message: str) -> None:
        super().__init__(message)
        self.code: ErrorCode = code
        self.message = message

    def info(self) -> ErrorInfo:
        return ErrorInfo(code=self.code, message=self.message)

    def __repr__(self) -> str:
        return f"StelleError({self.code!r}, {self.message!r})"
