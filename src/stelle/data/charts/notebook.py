"""Templates and notebooks: ranking for a cell, applying, previewing, saving from a chart.

A template's output is ordinary cells: an optional SQL cell that aggregates
and a `vega-lite` cell that draws it. Nothing here changes the file format.
"""

import contextlib
import datetime as dt
import decimal
import hashlib
import json
import math
import re
from dataclasses import dataclass
from typing import Any, Literal

import duckdb
import pyarrow as pa

from stelle.core.errors import StelleError
from stelle.data.charts.matching import (
    ColumnStats,
    family,
    fit,
    match,
    resolve_mapping,
    tokens,
)
from stelle.data.charts.models import (
    NAME,
    SOURCE,
    TEMPLATE_ID,
    ApplyChartTemplateIn,
    ApplyChartTemplateOut,
    ApplyDiffOut,
    ChartTemplate,
    ListChartTemplatesIn,
    ListChartTemplatesOut,
    NewCell,
    PreviewIn,
    PreviewOut,
    RenderedTemplate,
    SaveChartTemplateIn,
    SaveChartTemplateOut,
    SaveDraftOut,
    SaveScope,
    Slot,
    SlotKind,
    SlotPick,
    TemplateMatch,
)
from stelle.data.charts.render import (
    datum_ref,
    field_name,
    render_prep,
    render_spec,
    resolve_options,
    spec_text,
)
from stelle.data.charts.store import (
    SUFFIX,
    Loaded,
    TemplateStore,
    check_saved,
    dump_template,
)
from stelle.data.guard import check_read_only
from stelle.data.models import MCP_MAX_CHARS, Column
from stelle.data.notebooks.document import Document, valid_cell_id
from stelle.data.notebooks.graph import sql_tables
from stelle.data.notebooks.runtime import (
    NotebookManager,
    cell_not_found,
    notebook_not_found,
    python_cells,
    unified_diff,
)

SAMPLE_ROWS = 5000
"""A preview is made from this many of the cell's first rows, the most a chart draws."""

PREP_SUFFIX = "_data"


@dataclass(frozen=True)
class ChartedCell:
    """The cell a chart would draw, as the open notebook has it."""

    id: str
    kind: Literal["sql", "python"]
    source: str
    columns: list[Column]
    total_rows: int
    output_key: str


def charted_cell(manager: NotebookManager, notebook: str, cell: str) -> ChartedCell:
    """Find the cell by id, or by the key the web UI uses, and check it can be charted."""
    session = manager.session(notebook)
    view = session.view()
    wanted = cell.lower()
    found = next(
        (c for c in view.cells if (c.id or "").lower() == wanted or c.key == cell),
        None,
    )
    if found is None:
        raise cell_not_found(cell, notebook)
    if found.kind not in ("sql", "python"):
        what = "a chart" if found.kind == "vega-lite" else "text"
        raise StelleError(
            "invalid_cell",
            f"`{found.id or cell}` is {what}, so it has no rows to chart. "
            "Pick a SQL or Python cell.",
        )
    if found.id is None:
        raise StelleError(
            "invalid_cell",
            "That cell has no id, so a chart can't read it. Give it an id first.",
        )
    output = found.output
    if output is None or output.columns is None or output.row_count is None:
        raise StelleError(
            "cell_not_runnable",
            f"`{found.id}` has no table yet, so its columns aren't known. "
            "Run it, then pick a chart.",
        )
    return ChartedCell(
        id=found.id,
        kind="sql" if found.kind == "sql" else "python",
        source=found.source,
        columns=output.columns,
        total_rows=output.row_count,
        output_key=output.key,
    )


def cached_stats(manager: NotebookManager, cell: ChartedCell) -> dict[str, ColumnStats]:
    """Distinct counts for the cell's columns, from profiles of the tables it reads.

    Only what is already cached: nothing is profiled here. A column counts as
    the table's when it has the same name and type.
    """
    if cell.kind != "sql":
        return {}
    stats: dict[str, ColumnStats] = {}
    wanted = {c.name.lower(): c for c in cell.columns}
    for table in sql_tables(cell.source):
        if table.database is not None or (table.schema or "main").lower() != "main":
            continue
        profile = manager.engine.cached_profile(table.name)
        if profile is None:
            continue
        for column in profile.columns:
            mine = wanted.get(column.name.lower())
            if mine is None or mine.name in stats or mine.type.upper() != column.type.upper():
                continue
            stats[mine.name] = ColumnStats(distinct=column.distinct_count, rows=profile.row_count)
    return stats


def _blocked(template: ChartTemplate, cell: ChartedCell) -> str | None:
    if template.prep is not None and cell.kind == "python":
        return (
            "This template aggregates in a SQL cell, and SQL cells can't read Python cells. "
            "Chart a SQL cell instead."
        )
    return None


def list_templates(
    manager: NotebookManager, args: ListChartTemplatesIn, *, mcp: bool
) -> ListChartTemplatesOut:
    store = TemplateStore(manager.engine.workspace)
    loaded, problems = store.load()
    if args.group is not None:
        loaded = [t for t in loaded if t.template.group == args.group]
    out = ListChartTemplatesOut(problems=problems)
    if args.notebook is None or args.cell is None:
        if args.notebook is not None or args.cell is not None:
            raise StelleError(
                "invalid_arguments",
                "Pass notebook and cell together to rank templates for a cell, "
                "or neither to list them all.",
            )
        out.templates = [t.info() for t in loaded]
    else:
        cell = charted_cell(manager, args.notebook, args.cell)
        stats = cached_stats(manager, cell)
        out.columns = cell.columns
        ranked: list[tuple[float, int, TemplateMatch]] = []
        for order, item in enumerate(loaded):
            found = match(item.template, cell.columns, stats)
            blocked = _blocked(item.template, cell) if found.fits else None
            fits = found.fits and blocked is None
            if not fits and not args.show_all:
                continue
            ranked.append(
                (
                    -found.score if fits else 1.0,
                    order,
                    TemplateMatch(
                        template=item.info(),
                        fits=fits,
                        score=found.score if fits else 0.0,
                        guesses=found.guesses,
                        missing=found.missing,
                        blocked=blocked,
                    ),
                )
            )
        ranked.sort(key=lambda r: (r[0], r[1]))
        out.matches = [m for _, _, m in ranked]
        if not out.matches:
            out.note = (
                "No template fits these columns. Pass show_all to see what each one is missing."
            )
    if mcp:
        _cap_for_mcp(out)
    return out


def _cap_for_mcp(out: ListChartTemplatesOut) -> None:
    """Keep the listing under the size MCP results stay within."""
    for info in [*out.templates, *(m.template for m in out.matches)]:
        info.notes = None
        info.slots = [s.model_copy(update={"names": []}) for s in info.slots]
    for found in out.matches:
        for guess in found.guesses:
            guess.candidates = []

    def size() -> int:
        return len(json.dumps(out.model_dump(mode="json"), ensure_ascii=False))

    dropped = 0
    while size() > MCP_MAX_CHARS and (out.matches or out.templates):
        (out.matches or out.templates).pop()
        dropped += 1
    if dropped:
        out.note = (
            f"{dropped} more template{'' if dropped == 1 else 's'} didn't fit in this "
            "result. Pass group to see fewer at a time."
        )


# Filling a template in for a cell


def _read_names(doc: Document) -> set[str]:
    """Names the notebook's SQL cells read. A new cell with one of them would take its place."""
    names: set[str] = set()
    for cell in doc.cells:
        if cell.language == "sql":
            names |= {
                t.name.lower()
                for t in sql_tables(cell.source)
                if t.database is None and t.schema is None
            }
    return names


def _unused(doc: Document, base: str) -> tuple[str, str]:
    """A free id for the chart and one for its prep cell, both made from `base`.

    An id is free when no cell has it and no SQL cell reads a table of that
    name: a cell called `waterfall` would shadow a table called `waterfall`.
    """
    taken = {(c.id or "").lower() for c in doc.cells} | _read_names(doc)
    n = 1
    while True:
        chart = base if n == 1 else f"{base}_{n}"
        if chart.lower() not in taken and f"{chart}{PREP_SUFFIX}".lower() not in taken:
            return chart, f"{chart}{PREP_SUFFIX}"
        n += 1


def _chart_ids(doc: Document, template: ChartTemplate, chart: str | None) -> tuple[str, str]:
    if chart is None:
        return _unused(doc, template.id)
    if not valid_cell_id(chart):
        raise StelleError(
            "invalid_cell",
            f"{chart!r} isn't a usable cell id. Use up to 58 letters, digits and "
            "underscores, starting with a letter or an underscore.",
        )
    taken = {(c.id or "").lower() for c in doc.cells}
    read = _read_names(doc)
    prep = f"{chart}{PREP_SUFFIX}"
    for name in (chart, prep) if template.prep is not None else (chart,):
        if name.lower() in taken:
            raise StelleError(
                "invalid_cell",
                f"The notebook already has a cell called {name}. Pick another id for the chart.",
            )
        if name.lower() in read:
            raise StelleError(
                "invalid_cell",
                f"A cell in this notebook reads a table called {name}, and a new cell with "
                "that id would take the table's place. Pick another id for the chart.",
            )
    return chart, prep


def render(
    item: Loaded,
    cell: ChartedCell,
    *,
    mapping: dict[str, str | None],
    options: dict[str, int | float | str],
    stats: dict[str, ColumnStats],
    chart_id: str,
    prep_id: str,
) -> RenderedTemplate:
    """The cells a template adds for one cell: the prep SQL, if it has one, and the chart."""
    template = item.template
    blocked = _blocked(template, cell)
    if blocked is not None:
        raise StelleError("chart_template_mismatch", blocked)
    columns = resolve_mapping(template, cell.columns, mapping, stats)
    values = resolve_options(template, options)
    cells: list[NewCell] = []
    sql = render_prep(template, columns, values, cell.id)
    if sql is not None:
        check_read_only(sql, in_cell=True)
        cells.append(NewCell(id=prep_id, language="sql", source=sql))
    spec = render_spec(template, columns, values)
    cells.append(
        NewCell(
            id=chart_id,
            language="vega-lite",
            source=spec_text(spec),
            data=prep_id if sql is not None else cell.id,
        )
    )
    return RenderedTemplate(template=template.id, mapping=columns, options=values, cells=cells)


def render_for_open_copy(manager: NotebookManager, args: ApplyChartTemplateIn) -> RenderedTemplate:
    """What the web UI adds to the open copy of a notebook when you apply a template."""
    item = TemplateStore(manager.engine.workspace).get(args.template)
    cell = charted_cell(manager, args.notebook, args.cell)
    doc = manager.session(args.notebook).doc
    chart_id, prep_id = _chart_ids(doc, item.template, args.chart)
    return render(
        item,
        cell,
        mapping=args.mapping,
        options=args.options,
        stats=cached_stats(manager, cell),
        chart_id=chart_id,
        prep_id=prep_id,
    )


def _plan(
    manager: NotebookManager, args: ApplyChartTemplateIn
) -> tuple[bytes, Document, RenderedTemplate]:
    """Work out what applying a template does to the notebook's file. Writes nothing."""
    path = manager.path_of(args.notebook)
    if not path.is_file():
        raise notebook_not_found(args.notebook)
    before = path.read_bytes()
    doc = Document.from_bytes(before)
    item = TemplateStore(manager.engine.workspace).get(args.template)
    cell = charted_cell(manager, args.notebook, args.cell)
    anchor = doc.cell_by_id(cell.id)
    if anchor is None:
        raise StelleError(
            "cell_not_found",
            f"`{cell.id}` is in the open notebook but not in its file yet. "
            "Save the notebook, then apply the template.",
        )
    chart_id, prep_id = _chart_ids(doc, item.template, args.chart)
    rendered = render(
        item,
        cell,
        mapping=args.mapping,
        options=args.options,
        stats=cached_stats(manager, cell),
        chart_id=chart_id,
        prep_id=prep_id,
    )
    changed = doc
    after_key = anchor.key
    for new in rendered.cells:
        index = changed.index_of(after_key) + 1
        changed = changed.insert_cell(
            index, language=new.language, source=new.source, cell_id=new.id, data=new.data
        )
        added = changed.cell_by_id(new.id)
        assert added is not None
        after_key = added.key
    if python_cells(before) != python_cells(changed.to_bytes()):
        raise StelleError(
            "invalid_cell",
            "Applying this would add or change a Python cell, which a template can't do.",
        )
    return before, changed, rendered


def apply(manager: NotebookManager, args: ApplyChartTemplateIn) -> ApplyChartTemplateOut:
    """Add a template's cells to the notebook's file, after the cell the chart is made from."""
    before, changed, rendered = _plan(manager, args)
    path = manager.path_of(args.notebook)
    after = changed.to_bytes()
    note = manager.write_file(args.notebook, after)
    return ApplyChartTemplateOut(
        notebook=args.notebook,
        path=manager.relative(path),
        template=rendered.template,
        mapping=rendered.mapping,
        options=rendered.options,
        cells=rendered.cells,
        diff=unified_diff(before, after, manager.relative(path)),
        sha256=hashlib.sha256(after).hexdigest(),
        note=note,
    )


def apply_diff(manager: NotebookManager, args: ApplyChartTemplateIn) -> ApplyDiffOut:
    """What a waiting apply would add, for the approvals screen. Writes nothing."""
    path = manager.relative(manager.path_of(args.notebook))
    try:
        before, changed, rendered = _plan(manager, args)
    except StelleError as exc:
        return ApplyDiffOut(notebook=args.notebook, path=path, error=exc.info())
    return ApplyDiffOut(
        notebook=args.notebook,
        path=path,
        cells=rendered.cells,
        diff=unified_diff(before, changed.to_bytes(), path),
    )


# Previews


def _chart_value(value: Any) -> Any:
    """A value as the chart gets it in the browser: numbers as numbers, times as ISO text."""
    if value is None or isinstance(value, bool | str):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, decimal.Decimal):
        number = float(value)
        return number if math.isfinite(number) else None
    if isinstance(value, dt.datetime):
        if value.tzinfo is not None:
            value = value.astimezone(dt.UTC).replace(tzinfo=None)
        text = value.strftime("%Y-%m-%dT%H:%M:%S")
        millis = value.microsecond // 1000
        return f"{text}.{millis:03d}".rstrip("0") if millis else text
    if isinstance(value, dt.date):
        # With a time on it the browser reads it as local, like a timestamp.
        return f"{value.isoformat()}T00:00:00"
    if isinstance(value, dt.time):
        return value.isoformat()
    return str(value)


def chart_rows(table: pa.Table, limit: int) -> list[dict[str, Any]]:
    """The first rows of a table as the objects a chart draws."""
    names = table.column_names
    columns = [table.column(i).slice(0, limit).to_pylist() for i in range(table.num_columns)]
    count = min(table.num_rows, limit)
    return [
        {name: _chart_value(column[r]) for name, column in zip(names, columns, strict=True)}
        for r in range(count)
    ]


def run_prep(sql: str, source: str, rows: pa.Table) -> pa.Table:
    """Run a prep SELECT over a handful of rows, in a DuckDB that holds nothing else.

    The rows are the only table there. File and network access are off and the
    settings are locked before the statement runs.
    """
    check_read_only(sql, in_cell=True)
    con = duckdb.connect(":memory:")
    try:
        con.register(source, rows)
        con.execute("SET threads = 2")
        con.execute("SET memory_limit = '512MB'")
        con.execute("SET enable_external_access = false")
        con.execute("SET lock_configuration = true")
        return con.sql(sql).to_arrow_table()
    finally:
        con.close()


def preview(manager: NotebookManager, args: PreviewIn) -> PreviewOut:
    """A template drawn on the cell's first rows, for the gallery."""
    item = TemplateStore(manager.engine.workspace).get(args.template)
    cell = charted_cell(manager, args.notebook, args.cell)
    session = manager.session(args.notebook)
    chart_id, prep_id = _unused(session.doc, item.template.id)
    rendered = render(
        item,
        cell,
        mapping=args.mapping,
        options=args.options,
        stats=cached_stats(manager, cell),
        chart_id=chart_id,
        prep_id=prep_id,
    )
    sample = session.cache.page(cell.output_key, 0, SAMPLE_ROWS)
    if sample is None:
        raise StelleError(
            "result_not_found",
            f"`{cell.id}`'s output isn't cached any more. Run the cell again to see a preview.",
        )
    spec: dict[str, Any] = json.loads(rendered.cells[-1].source)
    out = PreviewOut(
        rendered=rendered,
        spec=spec,
        rows=[],
        sampled_rows=sample.num_rows,
        total_rows=cell.total_rows,
    )
    prep = rendered.cells[0] if len(rendered.cells) == 2 else None
    if prep is None:
        out.rows = chart_rows(sample, args.max_rows)
        return out
    try:
        out.rows = chart_rows(run_prep(prep.source, cell.id, sample), args.max_rows)
    except (duckdb.Error, pa.ArrowException) as exc:
        out.error = manager.engine.query_error(exc).info()
    return out


# Saving a chart as a template

_IDENT = re.compile(r"^[A-Za-z_$][A-Za-z0-9_$]*\Z")


def _kind_of(column: Column) -> SlotKind:
    kind = family(column.type)
    if kind in ("date", "timestamp"):
        return "temporal"
    if kind in ("integer", "decimal"):
        return "quantitative"
    return "nominal"


def _slot_name(column: str, taken: set[str]) -> str:
    base = "_".join(tokens(column))[:28] or "column"
    if not base[0].isalpha():
        base = f"c_{base}"[:28]
    if base == SOURCE:
        base = "source_column"
    name, n = base, 2
    while name in taken or not NAME.match(name):
        name = f"{base}_{n}"
        n += 1
        if n > 99:
            raise StelleError(
                "invalid_chart_template", f"Stelle couldn't make a slot name from {column!r}."
            )
    return name


class _Slotter:
    """Swaps a column's name for a slot wherever a spec refers to it."""

    def __init__(self, columns: dict[str, str]) -> None:
        self.columns = columns
        """Column name to slot name."""
        self.used: set[str] = set()

    def _expression(self, text: str) -> str:
        for column, slot in self.columns.items():
            ref = f"{{{{{slot}|datum}}}}"
            forms = [datum_ref(column), "datum['" + column.replace("'", "\\'") + "']"]
            for form in forms:
                if form in text:
                    text = text.replace(form, ref)
                    self.used.add(column)
            if _IDENT.match(column):
                dotted = re.compile(rf"\bdatum\.{re.escape(column)}(?![A-Za-z0-9_$])")
                if dotted.search(text):
                    text = dotted.sub(lambda _m, ref=ref: ref, text)
                    self.used.add(column)
        return text

    def swap(self, value: object, key: str | None = None) -> object:
        if isinstance(value, str):
            for column, slot in self.columns.items():
                if value == column and key in ("title", "text"):
                    self.used.add(column)
                    return f"{{{{{slot}}}}}"
                if value == field_name(column):
                    self.used.add(column)
                    return f"{{{{{slot}|field}}}}"
            return self._expression(value) if "datum" in value else value
        if isinstance(value, list):
            return [self.swap(v, key) for v in value]  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]
        if isinstance(value, dict):
            return {str(k): self.swap(v, str(k)) for k, v in value.items()}  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]
        return value


def template_id(name: str) -> str:
    made = "_".join(tokens(name))[:40].strip("_")
    if made and not made[0].isalpha():
        made = f"t_{made}"[:40]
    if not TEMPLATE_ID.match(made):
        raise StelleError(
            "invalid_chart_template",
            "The name needs at least one letter or digit, so the template's file can be "
            "named after it.",
        )
    return made


@dataclass(frozen=True)
class Draft:
    """A chart cell turned into a template, before it is saved."""

    template: ChartTemplate
    picks: list[SlotPick]
    """The slots as picked, with the names and kinds that were left out filled in."""

    columns: list[Column]
    """The columns of the charted cell that the spec uses, so the ones that can be slots."""


def draft_template(manager: NotebookManager, args: SaveChartTemplateIn) -> ChartTemplate:
    """Turn a chart cell into a template: the picked columns become slots in its spec."""
    return draft(manager, args).template


def draft(manager: NotebookManager, args: SaveChartTemplateIn) -> Draft:
    session = manager.session(args.notebook)
    view = session.view()
    wanted = args.cell.lower()
    chart = next(
        (c for c in view.cells if (c.id or "").lower() == wanted or c.key == args.cell), None
    )
    if chart is None:
        raise cell_not_found(args.cell, args.notebook)
    if chart.kind != "vega-lite":
        raise StelleError(
            "invalid_cell",
            f"`{chart.id or args.cell}` isn't a chart. Pick the chart cell to save.",
        )
    parsed: object = None
    with contextlib.suppress(ValueError):
        parsed = json.loads(chart.source) if chart.source.strip() else None
    if not isinstance(parsed, dict) or not parsed:
        raise StelleError(
            "invalid_cell", "This chart has no spec to save yet. Pick a chart in its form first."
        )
    spec: dict[str, Any] = parsed  # pyright: ignore[reportUnknownVariableType]
    if chart.data is None:
        raise StelleError(
            "invalid_cell",
            "This chart doesn't draw a cell, so there are no columns to turn into slots. "
            "Pick the cell it draws first.",
        )
    data = charted_cell(manager, args.notebook, chart.data)
    by_name = {c.name: c for c in data.columns}
    picks = args.slots
    probe = _Slotter({c.name: "x" for c in data.columns})
    probe.swap(spec)
    if not picks:
        picks = [SlotPick(column=c.name) for c in data.columns if c.name in probe.used]
        if not picks:
            raise StelleError(
                "invalid_chart_template",
                f"The spec doesn't use any column of `{data.id}`, so there's nothing to "
                "turn into a slot.",
            )
    slots: list[Slot] = []
    names: dict[str, str] = {}
    resolved: list[SlotPick] = []
    for pick in picks:
        column = by_name.get(pick.column)
        if column is None:
            raise StelleError(
                "chart_template_mismatch",
                f"`{data.id}` has no column called {pick.column}. "
                f"It has: {', '.join(by_name) or 'none'}.",
            )
        if pick.column in names:
            raise StelleError(
                "chart_template_mismatch", f"{pick.column} is picked twice. Pick it once."
            )
        if pick.column not in probe.used:
            raise StelleError(
                "chart_template_mismatch",
                f"The chart's spec doesn't use {pick.column}, so it can't be a slot. Leave it out.",
            )
        taken = set(names.values())
        if pick.slot is not None:
            if not NAME.match(pick.slot) or pick.slot == SOURCE or pick.slot in taken:
                raise StelleError(
                    "invalid_chart_template",
                    f"{pick.slot!r} can't be a slot name here. Use lower-case letters, digits "
                    "and underscores, and a different name for each slot.",
                )
            slot_name = pick.slot
        else:
            slot_name = _slot_name(pick.column, taken)
        names[pick.column] = slot_name
        kind = pick.kind or _kind_of(column)
        slot = Slot(
            name=slot_name,
            kind=kind,
            required=pick.required,
            hint=pick.hint,
            names=["_".join(tokens(pick.column))] if tokens(pick.column) else [],
        )
        if fit(slot, column.type) <= 0:
            raise StelleError(
                "chart_template_mismatch",
                f"{pick.column} is {column.type.lower()}, which a {kind} slot doesn't take. "
                "Pick another kind for it.",
            )
        slots.append(slot)
        resolved.append(pick.model_copy(update={"slot": slot_name, "kind": kind}))
    swapped = _Slotter(names).swap(spec)
    assert isinstance(swapped, dict)
    try:
        template = ChartTemplate(
            id=template_id(args.name),
            name=args.name.strip(),
            group=args.group,
            question=(args.question or args.name).strip(),
            slots=slots,
            spec=swapped,  # pyright: ignore[reportUnknownArgumentType, reportUnknownVariableType]
        )
    except ValueError as exc:
        raise StelleError(
            "invalid_chart_template",
            f"This chart can't be saved as a template: {_first_problem(exc)}.",
        ) from None
    check_saved(template)
    return Draft(
        template=template,
        picks=resolved,
        columns=[c for c in data.columns if c.name in probe.used],
    )


def _first_problem(exc: ValueError) -> str:
    errors = getattr(exc, "errors", None)
    if callable(errors):
        found: Any = errors(include_url=False, include_input=False)
        if found:
            return str(found[0]["msg"]).removeprefix("Value error, ").rstrip(".")
    return str(exc).rstrip(".")


def save(
    manager: NotebookManager, args: SaveChartTemplateIn, scope: SaveScope
) -> SaveChartTemplateOut:
    """Save a chart cell as a template, in the workspace or the user's config folder."""
    template = draft_template(manager, args)
    store = TemplateStore(manager.engine.workspace)
    saved = store.save(template, scope, replace=args.replace)
    return SaveChartTemplateOut(
        id=template.id,
        name=template.name,
        origin=scope,
        path=saved.loaded.path,
        replaced=saved.replaced,
        template=saved.loaded.info(),
        yaml=saved.text,
        sha256=saved.sha256,
    )


def save_draft(
    manager: NotebookManager, args: SaveChartTemplateIn, scope: SaveScope
) -> SaveDraftOut:
    """The file a save would write, for the save dialog and the approvals screen. Writes nothing."""
    store = TemplateStore(manager.engine.workspace)
    try:
        made = draft(manager, args)
    except StelleError as exc:
        return SaveDraftOut(path="", error=exc.info())
    out = SaveDraftOut(
        id=made.template.id,
        path=store.shown(store.folder(scope) / f"{made.template.id}{SUFFIX}", scope),
        yaml=dump_template(made.template),
        slots=made.picks,
        columns=made.columns,
    )
    try:
        _, out.replaces = store.target(made.template, scope, args.replace)
    except StelleError as exc:
        out.error = exc.info()
    return out
