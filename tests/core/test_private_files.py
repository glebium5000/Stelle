"""Token files and the secrets file are readable by the current user only."""

import stat
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from stelle.core import private_files
from stelle.core.private_files import write_private


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX modes")
def test_replaces_a_readable_file_with_a_private_one(tmp_path: Path) -> None:
    path = tmp_path / "cli.json"
    path.write_text("old", encoding="utf-8")
    path.chmod(0o644)
    write_private(path, b"new")
    assert path.read_bytes() == b"new"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert [p.name for p in tmp_path.iterdir()] == ["cli.json"]


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX modes")
def test_a_planted_temp_file_is_not_reused(tmp_path: Path) -> None:
    # The old fixed temp name could be created first by someone else with wider access.
    planted = tmp_path / "secrets.enc.tmp"
    planted.write_text("", encoding="utf-8")
    planted.chmod(0o666)
    write_private(tmp_path / "secrets.enc", b"data")
    assert stat.S_IMODE((tmp_path / "secrets.enc").stat().st_mode) == 0o600
    assert planted.read_text(encoding="utf-8") == ""


def test_windows_access_list_is_set_with_icacls(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[list[str]] = []

    def run(args: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        calls.append(args)
        out = '"machine\\\\ada","S-1-5-21-1-2-3-1001"\r\n' if args[0] == "whoami" else ""
        return subprocess.CompletedProcess(args, 0, stdout=out, stderr="")

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(subprocess, "run", run)
    private_files._current_sid.cache_clear()  # pyright: ignore[reportPrivateUsage]
    try:
        private_files.restrict_to_owner(tmp_path / "server.json")
    finally:
        private_files._current_sid.cache_clear()  # pyright: ignore[reportPrivateUsage]
    assert calls[-1] == [
        "icacls",
        str(tmp_path / "server.json"),
        "/inheritance:r",
        "/grant:r",
        "*S-1-5-21-1-2-3-1001:(F)",
    ]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows access lists")
def test_windows_file_has_one_entry_for_the_owner(tmp_path: Path) -> None:
    path = tmp_path / "server.json"
    write_private(path, b"{}")
    listed = subprocess.run(["icacls", str(path)], capture_output=True, text=True, check=True)
    text = listed.stdout
    for group in ("Everyone", "BUILTIN\\Users", "Authenticated Users"):
        assert group not in text
    entries = [line for line in text.splitlines()[:-2] if ":(" in line]
    assert len(entries) == 1, text
