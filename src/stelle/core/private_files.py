"""Files only the current user can read: token files and the encrypted secrets file.

On Linux and macOS the file is created with mode 0600. On Windows the mode
bits only control the read-only flag, so the file's access list is replaced
with one protected entry that gives the current user full control.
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
    _owner_only(path, inherit=False)


def restrict_folder_to_owner(path: Path) -> None:
    """The same for a folder and everything made in it later: chmod 700, or one ACL entry."""
    if sys.platform != "win32":
        try:
            path.chmod(0o700)
        except OSError as exc:
            log.warning("Couldn't make %s private: %s", path, exc)
        return
    # Files and folders created inside inherit the same single entry.
    _owner_only(path, inherit=True)


def _owner_only(path: Path, *, inherit: bool) -> None:
    """Replace the access list of `path` with one entry: full control for the current user.

    The list is marked protected, so nothing is inherited from the parent folder.
    `icacls /inheritance:r` isn't enough: a file made in a folder with no inheritable
    entries gets the login's default list (SYSTEM, Administrators, OWNER RIGHTS) as
    entries of its own, and those stay.
    """
    sid = _current_sid()
    if sid is None:
        log.warning("Couldn't find the current user's SID, so %s keeps its default access", path)
        return
    # D:P is a protected DACL; A is allow, FA is full access, OICI is inherited by
    # files and folders made inside.
    sddl = f"D:P(A;{'OICI' if inherit else ''};FA;;;{sid})"
    error = _set_dacl(str(path), sddl)
    if error:
        log.warning("Couldn't restrict %s to the current user (Windows error %s)", path, error)


if sys.platform == "win32":

    def _set_dacl(path: str, sddl: str) -> int:
        """Apply the DACL in `sddl` to `path`. Returns 0, or the Windows error code."""
        import ctypes
        from ctypes import wintypes

        advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        convert = advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW
        convert.argtypes = [
            wintypes.LPCWSTR,
            wintypes.DWORD,
            ctypes.POINTER(ctypes.c_void_p),
            ctypes.c_void_p,
        ]
        convert.restype = wintypes.BOOL
        get_dacl = advapi32.GetSecurityDescriptorDacl
        get_dacl.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(wintypes.BOOL),
            ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(wintypes.BOOL),
        ]
        get_dacl.restype = wintypes.BOOL
        set_info = advapi32.SetNamedSecurityInfoW
        set_info.argtypes = [
            wintypes.LPWSTR,
            ctypes.c_int,
            wintypes.DWORD,
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_void_p,
        ]
        set_info.restype = wintypes.DWORD
        kernel32.LocalFree.argtypes = [ctypes.c_void_p]
        kernel32.LocalFree.restype = ctypes.c_void_p

        sddl_revision_1 = 1
        se_file_object = 1
        dacl_security_information = 0x00000004
        protected_dacl_security_information = 0x80000000

        descriptor = ctypes.c_void_p()
        if not convert(sddl, sddl_revision_1, ctypes.byref(descriptor), None):
            return ctypes.get_last_error()
        try:
            present, defaulted = wintypes.BOOL(), wintypes.BOOL()
            dacl = ctypes.c_void_p()
            if not get_dacl(
                descriptor, ctypes.byref(present), ctypes.byref(dacl), ctypes.byref(defaulted)
            ):
                return ctypes.get_last_error()
            return int(
                set_info(
                    path,
                    se_file_object,
                    dacl_security_information | protected_dacl_security_information,
                    None,
                    None,
                    dacl,
                    None,
                )
            )
        finally:
            kernel32.LocalFree(descriptor)

else:

    def _set_dacl(path: str, sddl: str) -> int:
        raise NotImplementedError("access lists are set on Windows only")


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
