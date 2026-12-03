"""The workspace folder and every path inside it.

Nothing else in the codebase builds these paths by hand.
"""

import os
import sys
from dataclasses import dataclass
from pathlib import Path

from stelle.core.errors import StelleError
from stelle.core.private_files import restrict_folder_to_owner
from stelle.core.settings import Settings

SETTINGS_FILE = "stelle.toml"
SOURCES_FILE = "sources.yaml"
STATE_DIR = ".stelle"

_SOURCES_TEMPLATE = """\
# Data sources for this workspace.
# Refer to passwords and tokens as secret:<name>, never by value.
sources: []
"""

CONFIG_DIR_ENV = "STELLE_CONFIG_DIR"


def user_config_dir() -> Path:
    """The folder for things every workspace of this user shares, such as chart templates.

    `STELLE_CONFIG_DIR` if it's set. Otherwise `%APPDATA%\\Stelle` on Windows,
    `~/Library/Application Support/Stelle` on macOS, and `$XDG_CONFIG_HOME/stelle`
    or `~/.config/stelle` elsewhere. It isn't created until something is saved there.
    """
    override = os.environ.get(CONFIG_DIR_ENV)
    if override:
        return Path(override).expanduser()
    if sys.platform == "win32":
        base = os.environ.get("APPDATA")
        return (Path(base) if base else Path.home() / "AppData" / "Roaming") / "Stelle"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Stelle"
    base = os.environ.get("XDG_CONFIG_HOME")
    return (Path(base) if base else Path.home() / ".config") / "stelle"


@dataclass(frozen=True)
class Workspace:
    root: Path

    @classmethod
    def init(cls, path: Path) -> "Workspace":
        """Create a workspace in `path`. The folder may exist but can't be a workspace already."""
        root = path.resolve()
        if (root / SETTINGS_FILE).exists():
            raise StelleError(
                "workspace_exists",
                f"{root} is already a Stelle workspace. Open it instead of creating it again.",
            )
        root.mkdir(parents=True, exist_ok=True)
        workspace = cls(root)
        Settings().save(workspace.settings_file)
        if not workspace.sources_file.exists():
            workspace.sources_file.write_text(_SOURCES_TEMPLATE, encoding="utf-8")
        for folder in (workspace.notebooks, workspace.collections, workspace.recipes):
            folder.mkdir(exist_ok=True)
        workspace._ensure_state()
        workspace._ensure_gitignore()
        return workspace

    @classmethod
    def open(cls, path: Path) -> "Workspace":
        """Open an existing workspace and recreate any missing machine-state folders."""
        root = path.resolve()
        if not root.is_dir() or not (root / SETTINGS_FILE).is_file():
            raise StelleError(
                "not_a_workspace",
                f"{root} isn't a Stelle workspace: there's no {SETTINGS_FILE} in it. "
                "Run `stelle init` there first, or open a different folder.",
            )
        workspace = cls(root)
        # .stelle/ is gitignored, so a fresh clone won't have it.
        workspace._ensure_state()
        return workspace

    def load_settings(self) -> Settings:
        return Settings.load(self.settings_file)

    # Files the user owns

    @property
    def settings_file(self) -> Path:
        return self.root / SETTINGS_FILE

    @property
    def sources_file(self) -> Path:
        return self.root / SOURCES_FILE

    @property
    def notebooks(self) -> Path:
        return self.root / "notebooks"

    @property
    def collections(self) -> Path:
        return self.root / "collections"

    @property
    def recipes(self) -> Path:
        return self.root / "recipes"

    @property
    def chart_templates(self) -> Path:
        """Chart templates saved to this workspace. Made when the first one is saved."""
        return self.root / "charts" / "templates"

    # Machine state, gitignored

    @property
    def state(self) -> Path:
        return self.root / STATE_DIR

    @property
    def database(self) -> Path:
        return self.state / "workspace.duckdb"

    @property
    def cache_dir(self) -> Path:
        return self.state / "cache"

    @property
    def audit_dir(self) -> Path:
        return self.state / "audit"

    @property
    def audit_file(self) -> Path:
        return self.audit_dir / "audit.jsonl"

    @property
    def approvals_dir(self) -> Path:
        return self.state / "approvals"

    @property
    def notes_file(self) -> Path:
        """Lines written by the `stelle_note` demo action."""
        return self.state / "notes.txt"

    @property
    def server_file(self) -> Path:
        """Port, PID and MCP token of the running server. Read by the MCP bridge."""
        return self.state / "server.json"

    @property
    def cli_file(self) -> Path:
        """Port, PID and CLI token of the running server. Read by `stelle approvals`."""
        return self.state / "cli.json"

    @property
    def server_log(self) -> Path:
        """Output of a server started in the background by `stelle mcp`."""
        return self.state / "server.log"

    def secrets_file(self, settings: Settings) -> Path:
        """The encrypted secrets file used by the `file` backend."""
        if settings.secrets.file:
            return self.root / settings.secrets.file
        return self.state / "secrets.enc"

    def duckdb_temp_dir(self, settings: Settings) -> Path:
        if settings.duckdb.temp_directory:
            return self.root / settings.duckdb.temp_directory
        return self.cache_dir / "duckdb"

    def _ensure_state(self) -> None:
        # Approvals, the audit log and cached results are yours alone, like the token
        # files. On Linux and macOS this runs on every open, which also fixes
        # workspaces made before it; on Windows only when .stelle/ is created.
        new = not self.state.is_dir()
        self.state.mkdir(exist_ok=True)
        if new or sys.platform != "win32":
            restrict_folder_to_owner(self.state)
        for folder in (self.cache_dir, self.audit_dir, self.approvals_dir):
            folder.mkdir(exist_ok=True)

    def _ensure_gitignore(self) -> None:
        gitignore = self.root / ".gitignore"
        entry = f"{STATE_DIR}/"
        if gitignore.exists():
            text = gitignore.read_text(encoding="utf-8")
            if entry in text.splitlines():
                return
            if text and not text.endswith("\n"):
                text += "\n"
            gitignore.write_text(text + entry + "\n", encoding="utf-8")
        else:
            gitignore.write_text(entry + "\n", encoding="utf-8")
