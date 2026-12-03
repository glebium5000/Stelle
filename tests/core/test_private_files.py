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


def test_windows_access_list_is_one_protected_entry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def run(args: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        out = '"machine\\\\ada","S-1-5-21-1-2-3-1001"\r\n' if args[0] == "whoami" else ""
        return subprocess.CompletedProcess(args, 0, stdout=out, stderr="")

    applied: list[tuple[str, str]] = []

    def set_dacl(path: str, sddl: str) -> int:
        applied.append((path, sddl))
        return 0

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setattr(private_files, "_set_dacl", set_dacl)
    private_files._current_sid.cache_clear()  # pyright: ignore[reportPrivateUsage]
    try:
        private_files.restrict_to_owner(tmp_path / "server.json")
        private_files.restrict_folder_to_owner(tmp_path / ".stelle")
    finally:
        private_files._current_sid.cache_clear()  # pyright: ignore[reportPrivateUsage]
    # D:P: protected, so nothing is inherited and no other entry survives.
    assert applied == [
        (str(tmp_path / "server.json"), "D:P(A;;FA;;;S-1-5-21-1-2-3-1001)"),
        (str(tmp_path / ".stelle"), "D:P(A;OICI;FA;;;S-1-5-21-1-2-3-1001)"),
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
