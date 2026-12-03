"""Files only the current user can read: token files and the encrypted secrets file.

On Linux and macOS the file is created with mode 0600. On Windows the mode
bits only control the read-only flag, so the file's access list is replaced
with one entry that gives the current user full control, with `icacls`.
"""

import contextlib
import functools
import logging
import os
import secrets
import subprocess
import sys
from pathlib import Path

log = logging.getLogger(__name__)


def write_private(path: Path, data: bytes) -> None:
    """Replace `path` with `data` in one step, readable and writable by the current user only.

    The bytes go to a new file with a random name that is restricted before
    anything is written to it, then moved over `path`.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(6)}.tmp")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    fd = os.open(tmp, flags, 0o600)
    try:
        with os.fdopen(fd, "wb") as fh:
            if sys.platform == "win32":
                restrict_to_owner(tmp)
            fh.write(data)
        os.replace(tmp, path)
    finally:
        with contextlib.suppress(FileNotFoundError):
            tmp.unlink()


def restrict_to_owner(path: Path) -> None:
    """On Windows, drop inherited access and grant only the current user. Elsewhere, chmod 600."""
    if sys.platform != "win32":
        path.chmod(0o600)
        return
    _icacls(path, "(F)")


def restrict_folder_to_owner(path: Path) -> None:
    """The same for a folder and everything made in it later: chmod 700, or one ACL entry."""
    if sys.platform != "win32":
        try:
            path.chmod(0o700)
        except OSError as exc:
            log.warning("Couldn't make %s private: %s", path, exc)
        return
    # (OI)(CI): files and folders created inside inherit the same single entry.
    _icacls(path, "(OI)(CI)(F)")


def _icacls(path: Path, rights: str) -> None:
    sid = _current_sid()
    if sid is None:
        log.warning("Couldn't find the current user's SID, so %s keeps its default access", path)
        return
    result = subprocess.run(
        ["icacls", str(path), "/inheritance:r", "/grant:r", f"*{sid}:{rights}"],
        capture_output=True,
        text=True,
        check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if result.returncode != 0:
        log.warning("icacls couldn't restrict %s: %s", path, result.stdout.strip())


@functools.cache
def _current_sid() -> str | None:
    """The current user's SID, like S-1-5-21-..., from `whoami /user`."""
    try:
        result = subprocess.run(
            ["whoami", "/user", "/fo", "csv", "/nh"],
            capture_output=True,
            text=True,
            check=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.CalledProcessError):
        return None
    # "machine\user","S-1-5-21-..."
    fields = [f.strip().strip('"') for f in result.stdout.strip().split(",")]
    sid = fields[-1] if fields else ""
    return sid if sid.startswith("S-1-") else None
