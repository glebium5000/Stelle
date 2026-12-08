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
    "job_not_found",
    "query_not_read_only",
    "query_failed",
    "query_cancelled",
    "result_not_found",
    "database_busy",
    "source_not_found",
    "source_exists",
    "invalid_source_name",
    "invalid_sources_file",
    "path_not_allowed",
    "file_not_found",
    "file_exists",
    "unsupported_file",
    "file_has_bad_rows",
    "plain_text_secret",
    "attach_failed",
    "export_too_large",
    "notebook_not_found",
    "notebook_exists",
    "invalid_notebook_name",
    "notebook_changed",
    "notebook_unsaved",
    "cell_not_found",
    "cell_not_runnable",
    "invalid_cell",
    "python_error",
    "kernel_failed",
    "explain_too_complex",
    "result_too_large",
    "collection_not_found",
    "request_not_found",
    "request_id_conflict",
    "environment_not_found",
    "folder_not_found",
    "item_exists",
    "invalid_name",
    "invalid_move",
    "oauth_redirect_port_mismatch",
    "invalid_collection_file",
    "invalid_request_path",
    "variable_not_found",
    "variable_cycle",
    "secret_host_not_allowed",
    "secret_not_declared",
    "invalid_host_pattern",
    "own_server_refused",
    "invalid_url",
    "invalid_header",
    "invalid_body",
    "request_failed",
    "request_timed_out",
    "too_many_redirects",
    "send_not_found",
    # API client: OAuth 2.0, SigV4 and literal secrets (STL-12)
    "invalid_auth",
    "oauth_token_failed",
    "oauth_login_required",
    "oauth_login_failed",
    "oauth_state_invalid",
    "login_not_found",
    "secret_exists",
    "literal_not_found",
    # API client: import (STL-11)
    "import_failed",
    "import_changed",
    # Chart templates (STL-15)
    "chart_template_not_found",
    "chart_template_exists",
    "invalid_chart_template",
    "chart_template_mismatch",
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
