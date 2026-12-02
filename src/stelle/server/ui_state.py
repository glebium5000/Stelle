"""What the web UI keeps per workspace, in `.stelle/ui/`: the editor tabs.

Stored with the workspace rather than in the browser, because the browser keeps
storage per port and the port can change between launches.
"""

import contextlib
import os
from pathlib import Path

from pydantic import BaseModel, Field, ValidationError

from stelle.core.workspace import Workspace

MAX_TABS = 50


class EditorTab(BaseModel):
    id: str = Field(min_length=1, max_length=64)
    title: str = Field(max_length=200)
    sql: str = Field(max_length=200_000)


class EditorTabs(BaseModel):
    tabs: list[EditorTab] = Field(default_factory=list[EditorTab], max_length=MAX_TABS)
    active: str | None = Field(default=None, max_length=64)


def _file(workspace: Workspace) -> Path:
    return workspace.state / "ui" / "editor-tabs.json"


def load_editor_tabs(workspace: Workspace) -> EditorTabs:
    """The saved tabs, or none if the file is missing or unreadable."""
    try:
        return EditorTabs.model_validate_json(_file(workspace).read_text(encoding="utf-8"))
    except (OSError, ValidationError):
        return EditorTabs()


def save_editor_tabs(workspace: Workspace, tabs: EditorTabs) -> None:
    path = _file(workspace)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with contextlib.suppress(FileNotFoundError):
        tmp.unlink()
    tmp.write_text(tabs.model_dump_json(), encoding="utf-8")
    os.replace(tmp, path)
