"""Secret storage and resolution.

Config files and action arguments refer to secrets as `secret:<name>`.
`Secrets.resolve()` is the only way core code reads a secret value, and it
remembers what it resolved so the redactor can scrub those values from
anything written to disk.
"""

import base64
import builtins
import json
import os
import re
from abc import ABC, abstractmethod
from collections.abc import Mapping, MutableMapping
from pathlib import Path
from typing import ClassVar, Literal

import keyring
import keyring.errors
from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
from filelock import FileLock
from keyring.backend import KeyringBackend
from keyring.backends import fail, null
from pydantic import BaseModel, ValidationError

from stelle.core.errors import StelleError
from stelle.core.private_files import write_private
from stelle.core.redact import SECRET_REF_PREFIX
from stelle.core.settings import Settings
from stelle.core.workspace import Workspace

_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}\Z")

ENV_PREFIX = "STELLE_SECRET_"
KEYRING_SERVICE = "stelle"


def check_name(name: str) -> str:
    if not _NAME.match(name):
        raise StelleError(
            "invalid_secret_name",
            f"{name!r} can't be used as a secret name. Use up to 64 letters, digits, "
            "hyphens or underscores, starting with a letter or digit.",
        )
    return name


def _not_found(name: str, where: str) -> StelleError:
    return StelleError(
        "secret_not_found",
        f"There's no secret called {name!r} in {where}. Add it with `stelle secrets set {name}`.",
    )


class SecretStore(ABC):
    """Where secret values are kept. Values never leave through this interface's errors."""

    backend: ClassVar[str]
    read_only: ClassVar[bool] = False

    @abstractmethod
    def get(self, name: str) -> str: ...

    @abstractmethod
    def set(self, name: str, value: str) -> None: ...

    @abstractmethod
    def delete(self, name: str) -> None: ...

    @abstractmethod
    def list(self) -> list[str]: ...


class KeyringStore(SecretStore):
    """The OS keychain, under the service name `stelle`.

    Keychains can't list entries, so the store keeps an index of names in one
    extra keychain entry. It holds names only, never values.
    """

    backend = "keyring"
    _INDEX = ".index"

    def __init__(self, keyring_backend: KeyringBackend | None = None) -> None:
        self._backend = keyring_backend

    def _keyring(self) -> KeyringBackend:
        backend = self._backend or keyring.get_keyring()
        if isinstance(backend, fail.Keyring | null.Keyring):
            raise _keyring_unavailable()
        return backend

    def get(self, name: str) -> str:
        check_name(name)
        try:
            value = self._keyring().get_password(KEYRING_SERVICE, name)
        except keyring.errors.KeyringError as exc:
            raise _keyring_unavailable() from exc
        if value is None:
            raise _not_found(name, "the OS keychain")
        return value

    def set(self, name: str, value: str) -> None:
        check_name(name)
        kr = self._keyring()
        try:
            _keyring_set(kr, name, value)
            names = set(self._read_index(kr))
            names.add(name)
            _keyring_set(kr, self._INDEX, json.dumps(sorted(names)))
        except keyring.errors.KeyringError as exc:
            raise _keyring_unavailable() from exc

    def delete(self, name: str) -> None:
        check_name(name)
        kr = self._keyring()
        try:
            if kr.get_password(KEYRING_SERVICE, name) is None:
                raise _not_found(name, "the OS keychain")
            kr.delete_password(KEYRING_SERVICE, name)
            names = set(self._read_index(kr))
            names.discard(name)
            _keyring_set(kr, self._INDEX, json.dumps(sorted(names)))
        except keyring.errors.KeyringError as exc:
            raise _keyring_unavailable() from exc

    def list(self) -> list[str]:
        try:
            return self._read_index(self._keyring())
        except keyring.errors.KeyringError as exc:
            raise _keyring_unavailable() from exc

    def _read_index(self, kr: KeyringBackend) -> builtins.list[str]:
        raw = kr.get_password(KEYRING_SERVICE, self._INDEX)
        if not raw:
            return []
        loaded: object = json.loads(raw)
        if not isinstance(loaded, list):
            return []
        items: list[object] = loaded  # pyright: ignore[reportUnknownVariableType]
        return sorted(str(n) for n in items)


def _keyring_unavailable() -> StelleError:
    return StelleError(
        "secret_backend_unavailable",
        'No OS keychain is available here. Set `backend = "env"` or `backend = "file"` '
        "under [secrets] in stelle.toml.",
    )


class EnvStore(SecretStore):
    """Reads `STELLE_SECRET_<NAME>` environment variables. Read-only.

    Names are matched case-insensitively, with hyphens read as underscores,
    because environment variable names are usually upper case.
    """

    backend = "env"
    read_only = True

    def __init__(self, environ: Mapping[str, str] | None = None) -> None:
        self._environ = os.environ if environ is None else environ

    @staticmethod
    def variable(name: str) -> str:
        return ENV_PREFIX + check_name(name).upper().replace("-", "_")

    def get(self, name: str) -> str:
        value = self._environ.get(self.variable(name))
        if value is None:
            raise StelleError(
                "secret_not_found",
                f"There's no secret called {name!r}. Set the {self.variable(name)} "
                "environment variable.",
            )
        return value

    def set(self, name: str, value: str) -> None:
        raise self._read_only()

    def delete(self, name: str) -> None:
        raise self._read_only()

    def list(self) -> list[str]:
        return sorted(
            k[len(ENV_PREFIX) :].lower() for k in self._environ if k.startswith(ENV_PREFIX)
        )

    @staticmethod
    def _read_only() -> StelleError:
        return StelleError(
            "secret_store_read_only",
            "The env backend is read-only. Set or remove the STELLE_SECRET_<NAME> "
            "environment variable instead.",
        )


class FileStore(SecretStore):
    """An encrypted JSON file unlocked by a passphrase.

    The key is derived with scrypt from the passphrase and a random salt stored
    in the file, then used with Fernet. Neither the passphrase nor the key is
    ever written to disk.
    """

    backend = "file"
    SCRYPT_N = 2**15
    SCRYPT_R = 8
    SCRYPT_P = 1

    def __init__(self, path: Path, passphrase: str) -> None:
        self._path = path
        self._lock = FileLock(str(path) + ".lock")
        if path.exists():
            # The scrypt parameters come from the file, so changing the defaults
            # later still opens files written with the old ones.
            self._kdf = self._read_file().kdf
            self._fernet = _fernet(passphrase, self._kdf)
            self._load()  # fails here on a wrong passphrase
        else:
            self._kdf = _Kdf(
                n=self.SCRYPT_N,
                r=self.SCRYPT_R,
                p=self.SCRYPT_P,
                salt=base64.b64encode(os.urandom(16)).decode("ascii"),
            )
            self._fernet = _fernet(passphrase, self._kdf)

    def get(self, name: str) -> str:
        check_name(name)
        data = self._load()
        if name not in data:
            raise _not_found(name, "the secrets file")
        return data[name]

    def set(self, name: str, value: str) -> None:
        check_name(name)
        with self._lock:
            data = self._load()
            data[name] = value
            self._save(data)

    def delete(self, name: str) -> None:
        check_name(name)
        with self._lock:
            data = self._load()
            if name not in data:
                raise _not_found(name, "the secrets file")
            del data[name]
            self._save(data)

    def list(self) -> list[str]:
        return sorted(self._load())

    def _read_file(self) -> "_SecretsFile":
        try:
            parsed = _SecretsFile.model_validate_json(self._path.read_text(encoding="utf-8"))
        except ValidationError as exc:
            raise StelleError(
                "secret_backend_unavailable",
                f"{self._path} isn't a Stelle secrets file. Move it away or point "
                "[secrets] file in stelle.toml somewhere else.",
            ) from exc
        return parsed

    def _load(self) -> MutableMapping[str, str]:
        if not self._path.exists():
            return {}
        token = self._read_file().data
        try:
            plain = self._fernet.decrypt(token.encode("ascii"))
        except InvalidToken as exc:
            raise StelleError(
                "wrong_passphrase",
                "The passphrase doesn't unlock the secrets file. Check it and try again.",
            ) from exc
        loaded: dict[str, str] = json.loads(plain)
        return loaded

    def _save(self, data: Mapping[str, str]) -> None:
        token = self._fernet.encrypt(json.dumps(dict(data)).encode("utf-8"))
        payload = _SecretsFile(kdf=self._kdf, data=token.decode("ascii"))
        write_private(self._path, payload.model_dump_json(indent=2).encode("utf-8"))


class _Kdf(BaseModel):
    name: Literal["scrypt"] = "scrypt"
    n: int
    r: int = FileStore.SCRYPT_R
    p: int = FileStore.SCRYPT_P
    salt: str


class _SecretsFile(BaseModel):
    format: Literal["stelle-secrets"] = "stelle-secrets"
    version: Literal[1] = 1
    kdf: _Kdf
    data: str
    """Fernet token holding the JSON object of names to values."""


def _fernet(passphrase: str, params: _Kdf) -> Fernet:
    salt = base64.b64decode(params.salt)
    kdf = Scrypt(salt=salt, length=32, n=params.n, r=params.r, p=params.p)
    key = kdf.derive(passphrase.encode("utf-8"))
    return Fernet(base64.urlsafe_b64encode(key))


def open_store(
    workspace: Workspace,
    settings: Settings,
    *,
    passphrase: str | None = None,
    keyring_backend: KeyringBackend | None = None,
) -> SecretStore:
    """Open the secret store the workspace settings ask for."""
    match settings.secrets.backend:
        case "keyring":
            return KeyringStore(keyring_backend)
        case "env":
            return EnvStore()
        case "file":
            if passphrase is None:
                raise StelleError(
                    "secret_backend_unavailable",
                    "The file backend needs a passphrase to unlock the secrets file. "
                    "Enter it when asked, or switch to the keyring or env backend.",
                )
            return FileStore(workspace.secrets_file(settings), passphrase)


class Secrets:
    """Resolves `secret:<name>` references and remembers what it handed out."""

    def __init__(self, store: SecretStore) -> None:
        self.store = store
        self._resolved: dict[str, str] = {}

    def resolve(self, value: str) -> str:
        """Turn `secret:<name>` into the secret's value. Anything else comes back unchanged."""
        if not value.startswith(SECRET_REF_PREFIX):
            return value
        name = value[len(SECRET_REF_PREFIX) :]
        secret = self.store.get(check_name(name))
        self._resolved[secret] = value
        return secret

    def remember(self, name: str, value: str) -> None:
        """A value just saved under `name`, so the redactor knows it from now on."""
        if value:
            self._resolved[value] = f"{SECRET_REF_PREFIX}{check_name(name)}"

    def resolved(self) -> Mapping[str, str]:
        """Values resolved so far, each mapped to its `secret:<name>` reference."""
        return dict(self._resolved)

    def __repr__(self) -> str:
        return f"Secrets(backend={self.store.backend!r})"


def _keyring_set(kr: KeyringBackend, username: str, value: str) -> None:
    # keyring wraps set_password in its metaclass, which hides the signature from pyright.
    kr.set_password(KEYRING_SERVICE, username, value)  # pyright: ignore[reportUnknownMemberType]
