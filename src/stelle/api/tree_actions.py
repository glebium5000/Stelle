"""Actions that change the shape of a collection, and the cookie jar's actions.

Each one goes through the approval queue when an MCP client calls it, like every
other change. Deletes are `destructive`, so they ask every time.
"""

from datetime import UTC, datetime

from pydantic import BaseModel, Field

from stelle.api import tree
from stelle.api.engine import engine_for
from stelle.api.models import Variables
from stelle.api.tree import ItemKind, TreeChange
from stelle.core.actions import ActionContext, AuditResult, AuditValue, action


def _change_audit(out: TreeChange) -> AuditResult:
    summary: dict[str, AuditValue] = {"path": out.path, "files": len(out.files_changed)}
    if out.requests_removed:
        summary["requests_removed"] = out.requests_removed
    return AuditResult(summary=summary)


class CreateCollectionIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    """The collection's folder name, which is how requests refer to it."""
    title: str | None = Field(default=None, max_length=200)
    base_url: str = Field(default="", max_length=2000)


class CreateFolderIn(BaseModel):
    parent: str = Field(min_length=1, max_length=400)
    """Where the folder goes: `<collection>` or `<collection>/<folders>`."""
    name: str = Field(min_length=1, max_length=100)
    title: str | None = Field(default=None, max_length=200)


class ItemIn(BaseModel):
    kind: ItemKind
    path: str = Field(min_length=1, max_length=400)
    """`<collection>/<folders>/<name>`, as api_list_collections gives it."""


class RenameIn(ItemIn):
    name: str = Field(min_length=1, max_length=200)
    """The new display name. The file takes a matching name when that one is free."""


class MoveIn(ItemIn):
    to: str = Field(min_length=1, max_length=400)
    """The folder to move into, `<collection>` or `<collection>/<folders>`. The same
    folder reorders."""
    position: int | None = Field(default=None, ge=0, le=10_000)
    """Where among the folder's requests (or folders, for a folder) to put it, from 0.
    Leave it out to put it last."""


class DuplicateIn(BaseModel):
    path: str = Field(min_length=1, max_length=400)


class SaveEnvironmentIn(BaseModel):
    collection: str = Field(min_length=1, max_length=100)
    name: str = Field(min_length=1, max_length=100)
    """The environment's file name. A new name creates it."""
    title: str | None = Field(default=None, max_length=200)
    variables: Variables = {}
    """The whole set of variables. Refer to a secret as {{secret:name}}, never its value."""
    rename_to: str | None = Field(default=None, min_length=1, max_length=100)


class EnvironmentRefIn(BaseModel):
    collection: str = Field(min_length=1, max_length=100)
    name: str = Field(min_length=1, max_length=100)


class CookieJarIn(BaseModel):
    collection: str = Field(min_length=1, max_length=100)
    environment: str | None = Field(default=None, max_length=100)


class CookieOut(BaseModel):
    name: str
    domain: str
    path: str
    secure: bool
    http_only: bool
    expires: datetime | None
    """When it expires. None for a session cookie."""


class CookiesOut(BaseModel):
    collection: str
    environment: str | None
    cookies: list[CookieOut]


class ClearedOut(BaseModel):
    cleared: int


@action(
    "api_create_collection",
    action_class="write",
    input=CreateCollectionIn,
    output=TreeChange,
    summary=lambda a: f"Create collection {a.name}",
    audit=lambda a, out: _change_audit(out),
)
def api_create_collection(ctx: ActionContext, args: CreateCollectionIn) -> TreeChange:
    """Create an empty collection: a folder under collections/ with a collection.yaml.
    `name` is its folder name; `base_url` is put before request URLs that start with /.
    Returns the files written.
    """
    return tree.create_collection(engine_for(ctx).store, args.name, args.title, args.base_url)


@action(
    "api_create_folder",
    action_class="write",
    input=CreateFolderIn,
    output=TreeChange,
    summary=lambda a: f"Create folder {a.parent}/{a.name}",
    audit=lambda a, out: _change_audit(out),
)
def api_create_folder(ctx: ActionContext, args: CreateFolderIn) -> TreeChange:
    """Create a folder in a collection or in another folder, with a folder.yaml for its
    name. Returns its path and the files written.
    """
    return tree.create_folder(engine_for(ctx).store, args.parent, args.name, args.title)


@action(
    "api_rename_item",
    action_class="write",
    input=RenameIn,
    output=TreeChange,
    summary=lambda a: f"Rename {a.kind} {a.path} to {a.name!r}",
    audit=lambda a, out: _change_audit(out),
)
def api_rename_item(ctx: ActionContext, args: RenameIn) -> TreeChange:
    """Give a request or folder a new name. The file or folder is renamed to match when that
    name is free, so the path can change; a request keeps its id. Returns the new path.
    """
    return tree.rename(engine_for(ctx).store, args.kind, args.path, args.name)


@action(
    "api_move_item",
    action_class="write",
    input=MoveIn,
    output=TreeChange,
    summary=lambda a: (
        f"Move {a.kind} {a.path} to {a.to}"
        + (f" at position {a.position}" if a.position is not None else "")
    ),
    audit=lambda a, out: _change_audit(out),
)
def api_move_item(ctx: ActionContext, args: MoveIn) -> TreeChange:
    """Move a request or folder to another folder in the same collection, or reorder it in
    its own folder by giving that folder as `to` with a `position`. Settings and auth it
    inherited come from its new folder. Returns the new path.
    """
    return tree.move(engine_for(ctx).store, args.kind, args.path, args.to, args.position)


@action(
    "api_duplicate_request",
    action_class="write",
    input=DuplicateIn,
    output=TreeChange,
    summary=lambda a: f"Duplicate request {a.path}",
    audit=lambda a, out: _change_audit(out),
)
def api_duplicate_request(ctx: ActionContext, args: DuplicateIn) -> TreeChange:
    """Copy a request into the same folder, right after it, with a new id and "copy" added to
    its name. Returns the copy's path.
    """
    return tree.duplicate(engine_for(ctx).store, args.path)


@action(
    "api_delete_item",
    action_class="destructive",
    input=ItemIn,
    output=TreeChange,
    summary=lambda a: (
        f"Delete request {a.path}"
        if a.kind == "request"
        else f"Delete folder {a.path} and every request in it"
    ),
    audit=lambda a, out: _change_audit(out),
)
def api_delete_item(ctx: ActionContext, args: ItemIn) -> TreeChange:
    """Delete a request file, or a folder with everything in it. The user is asked every
    time. History of past sends is kept. Returns how many requests went.
    """
    return tree.delete(engine_for(ctx).store, args.kind, args.path)


@action(
    "api_save_environment",
    action_class="write",
    input=SaveEnvironmentIn,
    output=TreeChange,
    summary=lambda a: (
        f"Save environment {a.collection}/{a.name}"
        + (f" as {a.rename_to}" if a.rename_to and a.rename_to != a.name else "")
        + f" ({len(a.variables)} variables)"
    ),
    audit=lambda a, out: _change_audit(out),
)
def api_save_environment(ctx: ActionContext, args: SaveEnvironmentIn) -> TreeChange:
    """Create or change an environment of a collection: its title and the whole set of
    variables, which replaces the old set. Refer to secrets as {{secret:name}}; their values
    stay in the secret store and only the user can set them. Returns the files written.
    """
    return tree.save_environment(
        engine_for(ctx).store,
        args.collection,
        args.name,
        args.title,
        dict(args.variables),
        args.rename_to,
    )


@action(
    "api_delete_environment",
    action_class="destructive",
    input=EnvironmentRefIn,
    output=TreeChange,
    summary=lambda a: f"Delete environment {a.collection}/{a.name}",
    audit=lambda a, out: _change_audit(out),
)
def api_delete_environment(ctx: ActionContext, args: EnvironmentRefIn) -> TreeChange:
    """Delete one of a collection's environments. The user is asked every time. Secrets it
    referred to stay in the secret store, and its cookie jar is kept."""
    return tree.delete_environment(engine_for(ctx).store, args.collection, args.name)


@action(
    "api_list_cookies",
    action_class="read",
    input=CookieJarIn,
    output=CookiesOut,
    summary=lambda a: f"List cookies of {a.collection}",
    audit=lambda a, out: AuditResult(summary={"cookies": len(out.cookies)}),
)
def api_list_cookies(ctx: ActionContext, args: CookieJarIn) -> CookiesOut:
    """List the cookies kept for a collection and environment: name, domain, path and expiry.
    Read-only. Values are never returned.
    """
    engine = engine_for(ctx)
    engine.store.collection_dir(args.collection)
    stored = engine.cookies.stored(args.collection, args.environment)
    cookies = [
        CookieOut(
            name=c.name,
            domain=c.domain,
            path=c.path,
            secure=c.secure,
            http_only=c.http_only,
            expires=datetime.fromtimestamp(c.expires, UTC) if c.expires is not None else None,
        )
        for c in stored
    ]
    return CookiesOut(collection=args.collection, environment=args.environment, cookies=cookies)


@action(
    "api_clear_cookies",
    action_class="write",
    input=CookieJarIn,
    output=ClearedOut,
    summary=lambda a: (
        f"Clear cookies of {a.collection}" + (f" in {a.environment}" if a.environment else "")
    ),
    audit=lambda a, out: AuditResult(summary={"cleared": out.cleared}),
)
def api_clear_cookies(ctx: ActionContext, args: CookieJarIn) -> ClearedOut:
    """Empty the cookie jar of a collection and environment. Returns how many cookies went."""
    engine = engine_for(ctx)
    engine.store.collection_dir(args.collection)
    return ClearedOut(cleared=engine.cookies.clear(args.collection, args.environment))
