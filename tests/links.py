"""Making symlinks in tests, skipping where the account isn't allowed to."""

from pathlib import Path

import pytest

SKIP_REASON = (
    "This account can't make symlinks. On Windows, turn on Developer Mode "
    "(Settings, System, For developers) or run as administrator."
)


def symlink(link: Path, target: Path, *, directory: bool = False) -> None:
    """`link.symlink_to(target)`, or skip the test if the OS refuses."""
    try:
        link.symlink_to(target, target_is_directory=directory)
    except OSError:
        pytest.skip(SKIP_REASON)
