"""Data files inside a workspace, for the "Add source" dialog.

Lists files by extension only. It never opens them.
"""

import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from stelle.core.workspace import STATE_DIR, Workspace

DataFileKind = Literal["csv", "tsv", "excel", "parquet", "json", "ndjson", "sqlite"]

SUFFIXES: dict[str, DataFileKind] = {
    ".csv": "csv",
    ".tsv": "tsv",
    ".tab": "tsv",
    ".xlsx": "excel",
    ".xlsm": "excel",
    ".xlsb": "excel",
    ".xls": "excel",
    ".ods": "excel",
    ".parquet": "parquet",
    ".pq": "parquet",
    ".json": "json",
    ".ndjson": "ndjson",
    ".jsonl": "ndjson",
    ".sqlite": "sqlite",
    ".sqlite3": "sqlite",
    ".db": "sqlite",
}

MAX_FILES = 2000
SKIPPED_DIRS = frozenset({STATE_DIR, "node_modules", "__pycache__", ".git", ".venv"})


class DataFile(BaseModel):
    path: str
    """Relative to the workspace, with forward slashes."""

    kind: DataFileKind
    size: int
    modified: datetime


class DataFiles(BaseModel):
    files: list[DataFile]
    truncated: bool = False
    """True when the workspace holds more than `MAX_FILES` data files."""


def list_data_files(workspace: Workspace, limit: int = MAX_FILES) -> DataFiles:
    """Data files in the workspace, sorted by path. Skips `.stelle/` and hidden folders,
    and doesn't follow symlinked folders."""
    root = workspace.root
    found: list[DataFile] = []
    truncated = False
    for folder, dirs, names in os.walk(root, followlinks=False):
        dirs[:] = sorted(d for d in dirs if d not in SKIPPED_DIRS and not d.startswith("."))
        for name in sorted(names):
            kind = SUFFIXES.get(Path(name).suffix.lower())
            if kind is None or name.startswith("."):
                continue
            path = Path(folder) / name
            try:
                stat = path.stat()
            except OSError:
                continue
            if not path.is_file():
                continue
            if len(found) >= limit:
                truncated = True
                break
            found.append(
                DataFile(
                    path=path.relative_to(root).as_posix(),
                    kind=kind,
                    size=stat.st_size,
                    modified=datetime.fromtimestamp(stat.st_mtime, UTC),
                )
            )
        if truncated:
            break
    found.sort(key=lambda f: f.path)
    return DataFiles(files=found, truncated=truncated)
