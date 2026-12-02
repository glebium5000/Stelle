import tomllib
from pathlib import Path

import pytest

from stelle.core.errors import StelleError
from stelle.core.settings import Settings, to_toml


def test_defaults_when_file_missing(tmp_path: Path) -> None:
    settings = Settings.load(tmp_path / "stelle.toml")
    assert settings.secrets.backend == "keyring"
    assert settings.audit.log_ui_and_cli is False
    assert settings.duckdb.memory_limit is None
    assert settings.data.sample_above == 10_000_000
    assert settings.data.sample_rows == 1_000_000


def test_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "stelle.toml"
    settings = Settings()
    settings.secrets.backend = "file"
    settings.secrets.file = 'odd "path"\\with\ttabs\x7f.enc'
    settings.audit.log_ui_and_cli = True
    settings.duckdb.memory_limit = "2GB"
    settings.duckdb.temp_directory = "spill/ünïcode"
    settings.data.sample_above = 2_000_000
    settings.data.sample_rows = 250_000
    settings.save(path)

    assert Settings.load(path) == settings


def test_none_values_are_left_out() -> None:
    text = to_toml(Settings())
    assert "memory_limit" not in text
    assert tomllib.loads(text)["duckdb"] == {}


def test_invalid_toml(tmp_path: Path) -> None:
    path = tmp_path / "stelle.toml"
    path.write_text("[secrets\n", encoding="utf-8")
    with pytest.raises(StelleError) as err:
        Settings.load(path)
    assert err.value.code == "invalid_settings"


def test_unknown_or_wrong_values(tmp_path: Path) -> None:
    path = tmp_path / "stelle.toml"
    path.write_text('[secrets]\nbackend = "vault"\n[audit]\nlog_everything = true\n')
    with pytest.raises(StelleError) as err:
        Settings.load(path)
    assert err.value.code == "invalid_settings"
    assert "secrets.backend" in err.value.message
    assert "audit.log_everything" in err.value.message


def test_sampling_settings_load(tmp_path: Path) -> None:
    path = tmp_path / "stelle.toml"
    path.write_text("[data]\nsample_above = 5000000\nsample_rows = 200000\n", encoding="utf-8")
    settings = Settings.load(path)
    assert settings.data.sample_above == 5_000_000
    assert settings.data.sample_rows == 200_000


@pytest.mark.parametrize(
    ("line", "field"),
    [
        ("sample_above = 0", "data.sample_above"),
        ("sample_rows = 999", "data.sample_rows"),
        ("sample_rows = 50000001", "data.sample_rows"),
        ('sample_rows = "lots"', "data.sample_rows"),
    ],
)
def test_bad_sampling_settings(tmp_path: Path, line: str, field: str) -> None:
    path = tmp_path / "stelle.toml"
    path.write_text(f"[data]\n{line}\n", encoding="utf-8")
    with pytest.raises(StelleError) as err:
        Settings.load(path)
    assert err.value.code == "invalid_settings"
    assert field in err.value.message
