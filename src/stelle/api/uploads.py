"""Files the UI uploads to import: a Postman, Insomnia or OpenAPI export from wherever the
browser can reach, saved under `imports/` in the workspace so the importer can read it.

The importer reads only files inside the workspace or an allowed folder, and a browser
can't hand over a path. So the file is copied in first, kept where the user can see and
delete it, and imported from there.
"""

import re
import secrets as random
from pathlib import Path

from stelle.core import fileops
from stelle.core.errors import StelleError
from stelle.core.workspace import Workspace

IMPORTS = "imports"
MAX_UPLOAD_BYTES = 20 * 1024**2
SUFFIXES = frozenset({".json", ".yaml", ".yml", ".txt", ".sh", ".curl"})

_UNSAFE = re.compile(r"[^\w.-]+")


def clean_name(filename: str) -> str:
    """A safe file name from what the browser sent: its last part, plain characters only."""
    base = filename.replace("\\", "/").split("/")[-1].strip()
    stem, dot, suffix = base.rpartition(".")
    if not dot:
        stem, suffix = base, ""
    stem = _UNSAFE.sub("-", stem).strip("-.")[:80] or "upload"
    suffix = f".{suffix.lower()}" if suffix else ""
    if suffix not in SUFFIXES:
        raise StelleError(
            "invalid_name",
            f"{base!r} isn't a file Stelle can import. Use a .json, .yaml or .yml export, or "
            "a .txt file holding a curl command. For a Bruno collection, give its folder's path.",
        )
    return f"{stem}{suffix}"


def save_upload(workspace: Workspace, filename: str, data: bytes) -> str:
    """Save an uploaded file under `imports/`, next to any earlier one rather than over it.
    Returns its path relative to the workspace, for `api_import`."""
    if len(data) > MAX_UPLOAD_BYTES:
        raise StelleError(
            "invalid_arguments",
            f"The file is over {MAX_UPLOAD_BYTES // 1024**2} MB. Put it in the workspace "
            "and import it by its path.",
        )
    if not data:
        raise StelleError("invalid_arguments", "The file is empty.")
    name = clean_name(filename)
    folder = workspace.root / IMPORTS
    if folder.is_symlink():
        raise StelleError("path_not_allowed", f"{IMPORTS}/ is a link. Make it a real folder.")
    folder.mkdir(exist_ok=True)
    target = folder / name
    stem, suffix = Path(name).stem, Path(name).suffix
    n = 2
    while target.exists():
        target = folder / f"{stem}-{n}{suffix}"
        n += 1
    tmp = folder / f".{target.name}.{random.token_hex(4)}.tmp"
    try:
        tmp.write_bytes(data)
        fileops.replace(tmp, target)
    finally:
        fileops.unlink_quietly(tmp)
    return f"{IMPORTS}/{target.name}"
