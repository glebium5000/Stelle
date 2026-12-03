"""Move a credential written out in a request file into the secret store.

`move_to_secret_store` takes one field that `literals.find` reports, saves its value
under a new secret name, sets the hosts that secret may go to, and writes
`{{secret:name}}` in its place. The save goes through the collection store, so only
that line of the file changes.

The UI and the CLI call it. MCP clients can't: it writes a secret and decides where
the secret may be sent, which only the user may do. Action class: write. Callers
write the audit entry, under `TOOL`, as they do for other UI and CLI changes.
"""

from collections.abc import Sequence

from pydantic import BaseModel

from stelle.api import literals
from stelle.api.engine import ApiEngine
from stelle.api.hosts import check_pattern
from stelle.core.actions import ActionClass, Actor
from stelle.core.errors import StelleError
from stelle.core.redact import SECRET_REF_PREFIX
from stelle.core.secrets import ENV_PREFIX, check_name

ACTION_CLASS = ActionClass.WRITE
TOOL = "api_move_secret"
"""The name the audit log records this change under."""


class Moved(BaseModel):
    path: str
    field: str
    secret: str
    """The new reference, as `secret:<name>`."""
    hosts: list[str]


def move_to_secret_store(
    engine: ApiEngine,
    reference: str,
    field: str,
    name: str,
    hosts: Sequence[str],
    actor: str | Actor,
) -> Moved:
    """Put the credential at `field` of a saved request in the secret store as `name`,
    allow it to go to `hosts`, and write `{{secret:name}}` where it was."""
    who = Actor.parse(actor)
    if not who.is_user:
        raise StelleError(
            "approval_not_allowed",
            "MCP clients can't move a credential into the secret store. "
            "Do it in the UI or with `stelle api secrets move`.",
        )
    return _move(engine, reference, field, name, hosts, who)


def _move(
    engine: ApiEngine, reference: str, field: str, name: str, hosts: Sequence[str], who: Actor
) -> Moved:
    check_name(name)
    wanted = sorted({check_pattern(h) for h in hosts})
    if not wanted:
        raise StelleError(
            "invalid_arguments",
            "Name at least one host the secret may be sent to, such as api.example.com.",
        )
    store = engine.secrets.store
    if store.read_only:
        raise StelleError(
            "secret_store_read_only",
            "The secret store is read-only: secrets come from environment variables. "
            f"Set {ENV_PREFIX}{name.upper().replace('-', '_')} yourself and write "
            f"{{{{secret:{name}}}}} in the file.",
        )
    if name in store.list():
        raise StelleError(
            "secret_exists",
            f"There is already a secret called {name}. Pick another name, or delete "
            f"that one first with `stelle secrets delete {name}`.",
        )
    loaded = engine.store.load(reference)
    definition = loaded.request.definition()
    found = [item.field for item in literals.find(definition)]
    if field not in found:
        where = ", ".join(found) if found else "none"
        raise StelleError(
            "literal_not_found",
            f"{loaded.located.path} has no credential written out at {field}. "
            f"Fields that have one: {where}.",
        )
    value = literals.read_field(definition, field)
    changed = literals.replace_field(definition, field, f"{{{{secret:{name}}}}}")
    store.set(name, value)
    try:
        engine.hosts.set(name, wanted, who)
        saved = engine.store.save(reference, changed)
    except BaseException:
        store.delete(name)
        engine.hosts.set(name, [], who)
        raise
    engine.secrets.remember(name, value)
    return Moved(path=saved.path, field=field, secret=f"{SECRET_REF_PREFIX}{name}", hosts=wanted)
