"""Dummy actions and a test keyring shared by the core tests."""

from collections.abc import Callable

from keyring.backend import KeyringBackend
from keyring.compat import properties
from keyring.errors import PasswordDeleteError
from pydantic import BaseModel

from stelle.core.actions import ActionContext, AuditResult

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
