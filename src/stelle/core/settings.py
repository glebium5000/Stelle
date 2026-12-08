"""Workspace settings stored in `stelle.toml`."""

import json
import tomllib
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from stelle.core.errors import StelleError

SecretBackend = Literal["keyring", "env", "file"]


class _Section(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)


class SecretsSettings(_Section):
    backend: SecretBackend = "keyring"
    """Where secrets live: the OS keychain, environment variables or an encrypted file."""

    file: str | None = None
    """Path of the encrypted secrets file, relative to the workspace.

    Only used by the `file` backend. Unset means `.stelle/secrets.enc`.
    """


class AuditSettings(_Section):
    log_ui_and_cli: bool = False
    """Also log actions taken from the web UI and the CLI. MCP calls are always logged."""


class DuckDBSettings(_Section):
    memory_limit: str | None = None
    """DuckDB `memory_limit`, for example `2GB`. Unset leaves DuckDB's own default."""

    temp_directory: str | None = None
    """Where DuckDB spills to disk, relative to the workspace.

    Unset means `.stelle/cache/duckdb`.
    """


class DataSettings(_Section):
    allowed_folders: list[str] = []
    """Folders outside the workspace that data actions may read from and write to.

    Absolute, or relative to the workspace.
    """

    max_results: int = Field(default=50, ge=1)
    """How many finished query results to keep in `.stelle/cache/results`."""

    max_result_age_hours: float = Field(default=24.0, gt=0)
    """Results older than this are dropped."""

    max_result_mb: int = Field(default=8192, ge=1)
    """Largest result file on disk, in MB. A query that writes more stops: `result_too_large`."""

    sample_above: int = Field(default=10_000_000, ge=1)
    """Tables with more rows than this are profiled on a sample. A call can pass its own."""

    sample_rows: int = Field(default=1_000_000, ge=1_000, le=50_000_000)
    """How many rows that sample has. A call can pass its own."""

    explain_max_chars: int = Field(default=100_000, ge=1_000, le=200_000)
    """Longest SQL that explain takes, in characters."""

    explain_max_depth: int = Field(default=500, ge=10, le=800)
    """Deepest syntax tree that explain takes. A chain of 600 `OR`s is 600 deep."""

    explain_max_items: int = Field(default=10_000, ge=100, le=100_000)
    """Most nodes in the syntax tree that explain takes. Each name, value and operator is one."""

    explain_timeout_seconds: float = Field(default=10.0, gt=0, le=300)
    """How long explain may take before it gives up with `explain_too_complex`."""


class ApiSettings(_Section):
    allowed_folders: list[str] = []
    """Folders outside the workspace that multipart and binary bodies may read files from.

    Absolute, or relative to the workspace.
    """

    max_body_mb: int = Field(default=10, ge=1, le=4096)
    """Response bodies up to this size are kept whole with the history entry. A bigger one
    streams to `.stelle/cache/api/` and the entry keeps its first part and the path."""

    history_max_entries: int = Field(default=1000, ge=1)
    """How many sends the history keeps. The oldest go first."""

    history_max_mb: int = Field(default=500, ge=1)
    """Most disk space the stored response bodies may take, in MB. The oldest go first."""

    oauth_redirect_port: int | None = Field(default=None, ge=1024, le=65535)
    """For OAuth 2.0 providers that need an exact registered redirect address. When set,
    `stelle serve` runs on this port and fails if it's taken, so the redirect address is
    always http://127.0.0.1:<port>/oauth/callback. Unset, any port works, which most
    providers allow for loopback addresses."""


class Settings(_Section):
    secrets: SecretsSettings = SecretsSettings()
    audit: AuditSettings = AuditSettings()
    duckdb: DuckDBSettings = DuckDBSettings()
    data: DataSettings = DataSettings()
    api: ApiSettings = ApiSettings()

    @classmethod
    def load(cls, path: Path) -> "Settings":
        """Read settings from a TOML file. A missing file gives the defaults."""
        if not path.exists():
            return cls()
        try:
            data = tomllib.loads(path.read_text(encoding="utf-8"))
        except tomllib.TOMLDecodeError as exc:
            raise StelleError(
                "invalid_settings",
                f"{path.name} isn't valid TOML ({exc}). Fix the file or delete it to use defaults.",
            ) from exc
        try:
            return cls.model_validate(data)
        except ValidationError as exc:
            problems = "; ".join(
                f"{'.'.join(str(p) for p in err['loc'])}: {err['msg']}" for err in exc.errors()
            )
            raise StelleError(
                "invalid_settings",
                f"{path.name} has settings Stelle can't use: {problems}. Fix them and try again.",
            ) from exc

    def save(self, path: Path) -> None:
        path.write_text(to_toml(self), encoding="utf-8")


def to_toml(settings: Settings) -> str:
    """Write settings as TOML. Handles the value types settings use, nothing more.

    Unset (`None`) values are left out, since TOML has no null.
    """
    lines: list[str] = []
    data = settings.model_dump(mode="json")
    for section, values in data.items():
        if not isinstance(values, dict):
            raise TypeError(f"settings field {section} must be a section")
        if lines:
            lines.append("")
        lines.append(f"[{section}]")
        section_values: dict[str, object] = values  # pyright: ignore[reportUnknownVariableType]
        for key, value in section_values.items():
            if value is None:
                continue
            lines.append(f"{key} = {_toml_value(value)}")
    return "\n".join(lines) + "\n"


def _toml_value(value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float):
        return repr(value)
    if isinstance(value, str):
        # JSON string escapes are valid TOML basic-string escapes. TOML also
        # needs DEL escaped, which JSON leaves alone.
        return json.dumps(value).replace("\x7f", "\\u007f")
    if isinstance(value, list):
        items: list[object] = value  # pyright: ignore[reportUnknownVariableType]
        return "[" + ", ".join(_toml_value(v) for v in items) + "]"
    raise TypeError(f"can't write {type(value).__name__} to TOML")
