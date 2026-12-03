"""File moves and deletes that cope with Windows holding files open.

On Windows a file that another handle has open, or that is memory-mapped,
can't be replaced or deleted until that handle closes: the call fails with
`PermissionError`. Readers in Stelle hold files for milliseconds, so a move is
retried for up to a second. A delete that fails is left for the next cleanup.
"""

import contextlib
import os
import sys
import time
from pathlib import Path

RETRY_SECONDS = 1.0


def replace(source: Path, target: Path) -> None:
    """`os.replace`, retried on Windows while the target is in use."""
    deadline = time.monotonic() + RETRY_SECONDS
    while True:
        try:
            os.replace(source, target)
            return
        except PermissionError:
            if sys.platform != "win32" or time.monotonic() > deadline:
                raise
            time.sleep(0.05)


def unlink_quietly(path: Path) -> bool:
    """Delete `path` if it's there. False when it's in use and stays for now."""
    try:
        path.unlink(missing_ok=True)
    except PermissionError:
        return False
    except OSError:
        with contextlib.suppress(OSError):
            path.unlink(missing_ok=True)
        return not path.exists()
    return True
