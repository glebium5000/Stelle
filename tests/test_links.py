"""The symlink helper skips, rather than fails, where links aren't allowed."""

from pathlib import Path

import pytest

from tests.links import SKIP_REASON, symlink


def test_refused_link_skips(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(self: Path, target: Path, target_is_directory: bool = False) -> None:
        raise OSError(1314, "A required privilege is not held by the client")

    monkeypatch.setattr(Path, "symlink_to", refuse)
    with pytest.raises(pytest.skip.Exception) as info:
        symlink(tmp_path / "link", tmp_path)
    assert info.value.msg == SKIP_REASON
