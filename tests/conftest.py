from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def config_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Every test gets its own user config folder, so none reads or writes the real one.

    The function is swapped rather than `STELLE_CONFIG_DIR` set, because tests of the
    Python kernel check exactly which `STELLE_` variables a cell can see.
    """
    folder = tmp_path / "user-config"
    monkeypatch.setattr("stelle.core.workspace.user_config_dir", lambda: folder)
    return folder
