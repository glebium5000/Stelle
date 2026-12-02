"""Dummy actions and a test keyring shared by the core tests."""

from collections.abc import Callable

from keyring.backend import KeyringBackend
from keyring.compat import properties
from keyring.errors import PasswordDeleteError
from pydantic import BaseModel

from stelle.core.actions import ActionContext, ActionRegistry, AuditResult
from stelle.core.errors import StelleError

SECRET_NAME = "db_pass"
SECRET_VALUE = "hunter2-Zq8vX1-correct-horse"


class InMemoryKeyring(KeyringBackend):
    """A keyring backend that keeps passwords in a dict, for tests.

    keyring itself doesn't ship one. Its priority raises, so keyring never
    picks it on its own.
    """

    def __init__(self) -> None:
        super().__init__()
        self.passwords: dict[tuple[str, str], str] = {}

    @properties.classproperty
    def priority(cls) -> float:
        raise RuntimeError("test backend, only used when passed in explicitly")

    def get_password(self, service: str, username: str) -> str | None:
        return self.passwords.get((service, username))

    def set_password(self, service: str, username: str, password: str) -> None:
        self.passwords[(service, username)] = password

    def delete_password(self, service: str, username: str) -> None:
        if (service, username) not in self.passwords:
            raise PasswordDeleteError(username)
        del self.passwords[(service, username)]


class NoteIn(BaseModel):
    text: str = ""
    password: str | None = None


class NoteOut(BaseModel):
    text: str
    used_secret: bool = False


class Calls:
    def __init__(self) -> None:
        self.names: list[str] = []

    def count(self, name: str) -> int:
        return self.names.count(name)


def make_action(calls: Calls, name: str) -> Callable[[ActionContext, NoteIn], NoteOut]:
    def func(ctx: ActionContext, args: NoteIn) -> NoteOut:
        calls.names.append(name)
        used = False
        if args.password is not None:
            ctx.secrets.resolve(args.password)
            used = True
        return NoteOut(text=args.text, used_secret=used)

    return func


def summarize(args: NoteIn) -> str:
    return f"Note {args.text!r}"


def audit_summary(args: NoteIn, out: NoteOut) -> AuditResult:
    return AuditResult(summary={"chars": len(out.text)})


ACTIONS = {
    "read_note": "read",
    "save_note": "write",
    "send_note": "network",
    "delete_note": "destructive",
}


# Actions that leak a secret on purpose, for the secret-leak tests.


class ConnectIn(BaseModel):
    host: str
    password: str


class ConnectOut(BaseModel):
    dsn: str


def _connect(ctx: ActionContext, args: ConnectIn) -> ConnectOut:
    # Careless on purpose: the resolved value goes into the output.
    return ConnectOut(dsn=f"postgres://app:{ctx.secrets.resolve(args.password)}@{args.host}")


def _fail(ctx: ActionContext, args: ConnectIn) -> ConnectOut:
    value = ctx.secrets.resolve(args.password)
    raise RuntimeError(f"login failed for password {value}")


def _fail_stelle(ctx: ActionContext, args: ConnectIn) -> ConnectOut:
    value = ctx.secrets.resolve(args.password)
    raise StelleError("internal_error", f"server said no to {value}")


def _audit(args: ConnectIn, out: ConnectOut) -> AuditResult:
    return AuditResult(summary={"dsn": out.dsn})


def register_leaky(registry: ActionRegistry) -> None:
    """Actions that leak the secret on purpose, one per class, plus two that fail."""
    for name, klass, func in [
        ("db_read", "read", _connect),
        ("db_connect", "network", _connect),
        ("db_write", "write", _connect),
        ("db_drop", "destructive", _connect),
        ("db_fail", "network", _fail),
        ("db_fail_stelle", "read", _fail_stelle),
    ]:
        registry.action(
            name,
            action_class=klass,
            input=ConnectIn,
            output=ConnectOut,
            # Careless on purpose: the summary quotes the password.
            summary=lambda a: f"Connect to {a.host} with {a.password}",
            audit=_audit,
        )(func)
