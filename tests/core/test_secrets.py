import json
import os
import stat
from pathlib import Path

import pytest
from keyring.backends import fail

from stelle.core.errors import StelleError
from stelle.core.secrets import EnvStore, FileStore, KeyringStore, Secrets, open_store
from stelle.core.settings import Settings
from stelle.core.workspace import Workspace
from tests.core.helpers import SECRET_VALUE, InMemoryKeyring

# keyring


def test_keyring_round_trip(keyring_backend: InMemoryKeyring) -> None:
    store = KeyringStore(keyring_backend)
    store.set("github", "ghp_abc")
    store.set("db", "pw")
    assert store.get("github") == "ghp_abc"
    assert store.list() == ["db", "github"]
    assert keyring_backend.passwords[("stelle", "github")] == "ghp_abc"

    store.delete("github")
    assert store.list() == ["db"]
    with pytest.raises(StelleError) as err:
        store.get("github")
    assert err.value.code == "secret_not_found"
    with pytest.raises(StelleError) as err:
        store.delete("github")
    assert err.value.code == "secret_not_found"


def test_keyring_index_holds_names_only(keyring_backend: InMemoryKeyring) -> None:
    KeyringStore(keyring_backend).set("api", SECRET_VALUE)
    index = keyring_backend.passwords[("stelle", ".index")]
    assert SECRET_VALUE not in index


def test_keyring_unavailable() -> None:
    store = KeyringStore(fail.Keyring())
    for call in (lambda: store.get("x"), lambda: store.set("x", "y"), store.list):
        with pytest.raises(StelleError) as err:
            call()
        assert err.value.code == "secret_backend_unavailable"
        assert "env" in err.value.message
        assert "file" in err.value.message


@pytest.mark.parametrize("name", ["", ".index", "a b", "../x", "x" * 65, "é"])
def test_invalid_names(keyring_backend: InMemoryKeyring, name: str) -> None:
    with pytest.raises(StelleError) as err:
        KeyringStore(keyring_backend).set(name, "v")
    assert err.value.code == "invalid_secret_name"


# env


def test_env_store() -> None:
    store = EnvStore({"STELLE_SECRET_GITHUB_TOKEN": "t", "OTHER": "x", "STELLE_SECRET_DB": "d"})
    assert store.get("github_token") == "t"
    assert store.get("github-token") == "t"
    assert store.get("GITHUB_TOKEN") == "t"
    assert store.list() == ["db", "github_token"]
    with pytest.raises(StelleError) as err:
        store.get("missing")
    assert err.value.code == "secret_not_found"
    assert "STELLE_SECRET_MISSING" in err.value.message


def test_env_store_is_read_only() -> None:
    store = EnvStore({})
    with pytest.raises(StelleError) as err:
        store.set("a", "b")
    assert err.value.code == "secret_store_read_only"
    with pytest.raises(StelleError) as err:
        store.delete("a")
    assert err.value.code == "secret_store_read_only"


def test_env_store_reads_os_environ(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STELLE_SECRET_FROM_OS", "yes")
    assert EnvStore().get("from_os") == "yes"


# file


def test_file_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "secrets.enc"
    store = FileStore(path, "correct passphrase")
    assert store.list() == []
    store.set("db", SECRET_VALUE)
    store.set("api", "key-123456")

    reopened = FileStore(path, "correct passphrase")
    assert reopened.get("db") == SECRET_VALUE
    assert reopened.list() == ["api", "db"]
    reopened.delete("api")
    assert FileStore(path, "correct passphrase").list() == ["db"]


def test_file_wrong_passphrase(tmp_path: Path) -> None:
    path = tmp_path / "secrets.enc"
    FileStore(path, "right").set("db", SECRET_VALUE)
    with pytest.raises(StelleError) as err:
        FileStore(path, "wrong")
    assert err.value.code == "wrong_passphrase"


def test_file_has_no_plain_text(tmp_path: Path) -> None:
    path = tmp_path / "secrets.enc"
    passphrase = "my long passphrase"
    FileStore(path, passphrase).set("db_password_name", SECRET_VALUE)
    raw = path.read_bytes()
    assert SECRET_VALUE.encode() not in raw
    assert b"db_password_name" not in raw
    assert passphrase.encode() not in raw
    assert [p.name for p in tmp_path.iterdir() if not p.name.endswith(".lock")] == ["secrets.enc"]


@pytest.mark.skipif(os.name != "posix", reason="POSIX permissions")
def test_file_is_private(tmp_path: Path) -> None:
    path = tmp_path / "secrets.enc"
    FileStore(path, "p").set("a", "b")
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_file_reads_scrypt_parameters_from_header(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "secrets.enc"
    # Written with other parameters than today's defaults.
    monkeypatch.setattr(FileStore, "SCRYPT_N", 2**14)
    monkeypatch.setattr(FileStore, "SCRYPT_R", 4)
    monkeypatch.setattr(FileStore, "SCRYPT_P", 2)
    FileStore(path, "pass").set("db", SECRET_VALUE)
    kdf = json.loads(path.read_text(encoding="utf-8"))["kdf"]
    assert (kdf["n"], kdf["r"], kdf["p"]) == (2**14, 4, 2)

    # The defaults change. The old file still opens, and keeps its parameters.
    monkeypatch.setattr(FileStore, "SCRYPT_N", 2**15)
    monkeypatch.setattr(FileStore, "SCRYPT_R", 8)
    monkeypatch.setattr(FileStore, "SCRYPT_P", 1)
    store = FileStore(path, "pass")
    assert store.get("db") == SECRET_VALUE
    store.set("other", "x")
    kdf = json.loads(path.read_text(encoding="utf-8"))["kdf"]
    assert (kdf["n"], kdf["r"], kdf["p"]) == (2**14, 4, 2)


def test_file_not_a_secrets_file(tmp_path: Path) -> None:
    path = tmp_path / "secrets.enc"
    path.write_text('{"hello": 1}', encoding="utf-8")
    with pytest.raises(StelleError) as err:
        FileStore(path, "p")
    assert err.value.code == "secret_backend_unavailable"


# open_store and resolve


def test_open_store_by_setting(workspace: Workspace, keyring_backend: InMemoryKeyring) -> None:
    settings = Settings()
    assert isinstance(
        open_store(workspace, settings, keyring_backend=keyring_backend), KeyringStore
    )
    settings.secrets.backend = "env"
    assert isinstance(open_store(workspace, settings), EnvStore)
    settings.secrets.backend = "file"
    with pytest.raises(StelleError) as err:
        open_store(workspace, settings)
    assert err.value.code == "secret_backend_unavailable"
    store = open_store(workspace, settings, passphrase="p")
    assert isinstance(store, FileStore)
    store.set("a", "b")
    assert workspace.secrets_file(settings).exists()


def test_resolve(keyring_backend: InMemoryKeyring) -> None:
    store = KeyringStore(keyring_backend)
    store.set("db", SECRET_VALUE)
    secrets = Secrets(store)

    assert secrets.resolve("plain value") == "plain value"
    assert secrets.resolve("Secret:db") == "Secret:db"
    assert secrets.resolved() == {}
    assert secrets.resolve("secret:db") == SECRET_VALUE
    assert secrets.resolved() == {SECRET_VALUE: "secret:db"}
    assert SECRET_VALUE not in repr(secrets)

    with pytest.raises(StelleError) as err:
        secrets.resolve("secret:missing")
    assert err.value.code == "secret_not_found"
    with pytest.raises(StelleError) as err:
        secrets.resolve("secret:../etc")
    assert err.value.code == "invalid_secret_name"
