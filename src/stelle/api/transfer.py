"""Import and export actions: bringing requests in from other tools, and writing a request
out as curl or code.

The importers live in `stelle.api.importers` and the code generators in
`stelle.api.exporters`; these actions only check their arguments and call them.
"""

from typing import Annotated, Any, Self

from pydantic import (
    BaseModel,
    Field,
    ModelWrapValidatorHandler,
    ValidationError,
    model_validator,
)
from pydantic.json_schema import SkipJsonSchema

from stelle.api import exporters, importers
from stelle.api.engine import engine_for
from stelle.api.exporters.wire import from_plan
from stelle.api.importers import curl as curl_importer
from stelle.api.importers.draft import MAX_REQUESTS, Skipped
from stelle.api.importers.writer import ImportReport, Layout
from stelle.core.actions import ActionContext, AuditResult, action
from stelle.core.errors import StelleError

MAX_CURL_CHARS = 100_000
MAX_LISTED = 50
"""How many requests an approval names before it says how many more there are."""


class ImportIn(BaseModel):
    path: str | None = Field(
        default=None,
        max_length=1000,
        description=(
            "The file to import: a Postman v2.1 collection or environment, an Insomnia v4 or "
            "v5 export, an OpenAPI 3.0 or 3.1 file, or a text file holding a curl command. "
            "For Bruno, the folder that holds bruno.json. A relative path is relative to the "
            "workspace."
        ),
    )
    curl: str | None = Field(
        default=None,
        max_length=MAX_CURL_CHARS,
        description="One curl command to import, instead of a file. bash or Windows cmd quoting.",
    )
    format: importers.Format = Field(
        default="auto", description="What the file is. auto works it out from the content."
    )
    into: str | None = Field(
        default=None,
        max_length=100,
        description=(
            "An existing collection to add the requests to. Leave it out to make a new "
            "collection named after the source."
        ),
    )
    name: str | None = Field(
        default=None, max_length=100, description="A name for the new collection."
    )
    environment_files: list[Annotated[str, Field(max_length=1000)]] = Field(
        default=[],
        max_length=20,
        description="Postman environment files to import with a Postman collection.",
    )
    creates: list[Annotated[str, Field(max_length=300)]] | None = Field(
        default=None,
        max_length=MAX_REQUESTS,
        description=(
            "The requests the import will create, as api_import_preview lists them in "
            "`requests`. The user sees this list when approving. If the source has changed "
            "and the import would create something else, it stops with import_changed."
        ),
    )
    curl_skipped: SkipJsonSchema[list[Skipped]] = []
    """What the curl command had that isn't imported. Filled in here, because the command
    itself is replaced before anything stores it."""
    problem: SkipJsonSchema[str | None] = None
    """Why the curl command couldn't be read. Raised when the action runs."""

    @model_validator(mode="wrap")
    @classmethod
    def _mask_curl(cls, data: Any, handler: ModelWrapValidatorHandler[Self]) -> Self:
        """Replace credentials in a curl command before anything stores the arguments.

        The arguments go into the approval and the audit log, so a token typed into the
        command must not survive validation. A command that can't be read, or arguments
        that are wrong, don't raise here, where the error would quote the command: the
        action raises when it runs.
        """
        if not isinstance(data, dict) or not isinstance(data.get("curl"), str):  # pyright: ignore[reportUnknownMemberType]
            return handler(data)
        args: dict[str, Any] = dict(data)  # pyright: ignore[reportUnknownArgumentType]
        command: str = args["curl"]
        notes: list[Skipped] = []
        problem: str | None = None
        if len(command) > MAX_CURL_CHARS:
            problem = (
                f"The curl command is longer than {MAX_CURL_CHARS:,} characters. Put it in a "
                "file and import the file."
            )
            command = ""
        else:
            try:
                draft = curl_importer.import_curl(command, None)
                notes = draft.skipped
                command = importers.masked_command(command)
            except StelleError as exc:
                problem = exc.message
                command = ""
        given: list[Any] = args.get("curl_skipped") or []
        args["curl"] = command
        args["curl_skipped"] = [*given, *(n.model_dump() for n in notes)]
        args["problem"] = args.get("problem") or problem
        try:
            return handler(args)
        except ValidationError as exc:
            fields = ", ".join(
                sorted({".".join(str(p) for p in e["loc"]) or "arguments" for e in exc.errors()})
            )
            return cls.model_construct(
                curl="",
                problem=f"These arguments aren't valid: {fields}. Fix them and call it again.",
            )

    @model_validator(mode="after")
    def _one_source(self) -> Self:
        if self.problem is None and (self.path is None) == (self.curl is None):
            raise ValueError("give either path or curl")
        return self


def _summary(args: ImportIn) -> str:
    source = f"the curl command {args.curl[:200]}" if args.curl else args.path or ""
    target = f"into {args.into}" if args.into else "as a new collection"
    text = f"Import {source} {target}"
    if args.creates is not None:
        listed = args.creates[:MAX_LISTED]
        more = len(args.creates) - len(listed)
        text += f", creating {len(args.creates)} request{'s' if len(args.creates) != 1 else ''}"
        if listed:
            text += ": " + ", ".join(listed)
        if more:
            text += f" and {more} more"
    return text


def _layout(ctx: ActionContext, args: ImportIn) -> Layout:
    if args.problem is not None:
        raise StelleError("import_failed", args.problem)
    engine = engine_for(ctx)
    layout = importers.plan(
        ctx.workspace,
        ctx.settings,
        engine.store,
        ctx.actor,
        path=args.path,
        curl_command=args.curl,
        format="curl" if args.curl is not None else args.format,
        into=args.into,
        name=args.name,
        environment_files=args.environment_files,
    )
    seen = {(s.where, s.what, s.reason) for s in layout.report.skipped}
    for note in args.curl_skipped:
        if (note.where, note.what, note.reason) not in seen:
            seen.add((note.where, note.what, note.reason))
            layout.report.skipped.append(note)
    return layout


def _import_audit(out: ImportReport) -> AuditResult:
    return AuditResult(
        summary={
            "format": out.format,
            "collection": out.collection,
            "new_collection": out.new_collection,
            "requests": len(out.requests),
            "environments": len(out.environments),
            "skipped": len(out.skipped),
            "credentials": len(out.credentials),
        }
    )


@action(
    "api_import_preview",
    action_class="read",
    input=ImportIn,
    output=ImportReport,
    summary=lambda a: "Preview " + _summary(a)[0].lower() + _summary(a)[1:],
    audit=lambda a, out: _import_audit(out),
)
def api_import_preview(ctx: ActionContext, args: ImportIn) -> ImportReport:
    """Show what api_import would bring in, without writing anything. Read-only. Takes the
    same arguments. Returns the requests it would create as <collection>/<path>, the folders
    and environments, what it would leave out and why (scripts, OAuth 2.0, requests already
    there), and `credentials`: every credential the source held is replaced by a
    {{secret:<name>}} reference, and its value is never returned. Call it before api_import
    and pass its `requests` as `creates`.
    """
    return _layout(ctx, args).report


@action(
    "api_import",
    action_class="write",
    input=ImportIn,
    output=ImportReport,
    summary=_summary,
    audit=lambda a, out: _import_audit(out),
)
def api_import(ctx: ActionContext, args: ImportIn) -> ImportReport:
    """Import requests from a Postman, Bruno, Insomnia or OpenAPI file, or one curl command,
    into a new collection or into an existing one with `into`. Writes files, so the user is
    asked first; call api_import_preview, then pass its `requests` as `creates` so the user
    sees the list. A request whose file is already there is skipped, never overwritten.
    Credentials in the source are never written: each becomes a {{secret:<name>}}
    reference, listed in `credentials`, and the user puts the value in the secret store. From
    MCP, only files inside the workspace or a folder in [api] allowed_folders can be read.
    Returns what came in and what was left out, with reasons.
    """
    engine = engine_for(ctx)
    layout = _layout(ctx, args)
    if args.creates is not None and sorted(args.creates) != sorted(r.path for r in layout.requests):
        raise StelleError(
            "import_changed",
            "The import would now create other requests than the ones approved. Preview it "
            "again with api_import_preview.",
        )
    return importers.run(layout, engine.store)


# Export


class ExportIn(BaseModel):
    request: Annotated[
        str, Field(max_length=300, description="A saved request as <collection>/<path>, or its id.")
    ]
    format: exporters.Format = Field(
        default="curl",
        description=(
            "curl (bash), curl-ps (PowerShell), httpx or requests (Python), fetch "
            "(JavaScript for Node) or go (net/http)."
        ),
    )
    environment: str | None = Field(
        default=None, max_length=100, description="The environment to fill variables from."
    )


class ExportOut(BaseModel):
    path: str
    format: str
    code: str
    """The command or program. Secrets are never filled in."""
    uses: list[exporters.ExportedSecret] = []
    """The secrets it needs, with the environment variable the code reads each one from."""
    notes: list[str] = []


@action(
    "api_export_code",
    action_class="read",
    input=ExportIn,
    output=ExportOut,
    summary=lambda a: f"Export {a.request} as {a.format}",
    audit=lambda a, out: AuditResult(
        summary={"path": out.path, "format": out.format, "uses": len(out.uses)}
    ),
)
def api_export_code(ctx: ActionContext, args: ExportIn) -> ExportOut:
    """Write a saved request out as a curl command or as code: curl for bash, curl-ps for
    PowerShell, httpx or requests for Python, fetch for Node, or go. Read-only; it sends
    nothing. Variables are filled in from `environment`. Secrets never are: curl keeps
    {{secret:name}}, and code reads each one from its STELLE_SECRET_<NAME> environment
    variable, listed in `uses`. File paths are relative to the workspace. Returns the
    code and notes on anything the format can't do.
    """
    engine = engine_for(ctx)
    loaded = engine.store.load(args.request)
    planned = engine.plan_saved(loaded, args.environment)
    wire = from_plan(planned, ctx.workspace)
    if ctx.actor.kind == "mcp":
        wire = exporters.hide_credentials(wire)
    return ExportOut(
        path=loaded.located.path,
        format=args.format,
        code=exporters.render(wire, args.format),
        uses=exporters.secrets(wire),
        notes=exporters.notes(wire, args.format),
    )
