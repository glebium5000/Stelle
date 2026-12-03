"""Chart templates as data, and the inputs and outputs of the chart actions.

A template is one YAML file: who it is, the slots it needs filled with
columns, a few options, an optional SQL prep step and a Vega-Lite spec. The
spec and the prep name slots as `{{slot}}`, never real columns.
"""

import json
import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from stelle.core.errors import ErrorInfo
from stelle.data.models import Column
from stelle.data.notebooks.models import NOTEBOOK_NAME

SlotKind = Literal["temporal", "quantitative", "nominal", "ordinal", "id"]
Group = Literal["fraud", "product", "finance", "general"]
Origin = Literal["builtin", "workspace", "user"]
SaveScope = Literal["workspace", "user"]

GROUP_LABELS: dict[Group, str] = {
    "fraud": "Fraud and AML",
    "product": "Product and games",
    "finance": "Finance",
    "general": "General",
}

TEMPLATE_ID = re.compile(r"^[a-z][a-z0-9_]{0,39}\Z")
NAME = re.compile(r"^[a-z][a-z0-9_]{0,30}\Z")
CHOICE = re.compile(r"^[A-Za-z0-9_]{1,40}\Z")
PLACEHOLDER = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*(?:\|\s*([a-z]+)\s*)?\}\}")
SOURCE = "source"
"""The name a prep step uses for the cell it reads: `from {{source}}`."""

SPEC_FILTERS = frozenset({"field", "datum"})
MAX_SPEC_CHARS = 60_000
MAX_PREP_CHARS = 20_000


class Slot(BaseModel):
    """Something the chart needs from the data: one column of a given kind."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(description="What the spec and the prep call it, as {{name}}.")
    kind: SlotKind
    required: bool = True
    label: str | None = Field(default=None, max_length=40)
    hint: str | None = Field(
        default=None, max_length=80, description='What fits, such as "looks like an amount".'
    )
    names: list[str] = Field(
        default=[],
        max_length=30,
        description="Words a fitting column's name tends to hold, most telling first.",
    )
    with_time: bool = Field(
        default=False,
        description="For a temporal slot: it needs a time of day, so a plain date won't do.",
    )

    @model_validator(mode="after")
    def _check(self) -> "Slot":
        if not NAME.match(self.name) or self.name == SOURCE:
            raise ValueError(
                f"slot name {self.name!r} must be lower-case letters, digits and "
                f"underscores, and can't be {SOURCE!r}"
            )
        if self.with_time and self.kind != "temporal":
            raise ValueError(f"slot {self.name}: with_time only applies to temporal slots")
        self.names = [n.strip().lower() for n in self.names if n.strip()]
        return self

    @property
    def title(self) -> str:
        return self.label or self.name.replace("_", " ").capitalize()


class Option(BaseModel):
    """A setting the template exposes, with a default and bounds."""

    model_config = ConfigDict(extra="forbid")

    name: str
    label: str | None = Field(default=None, max_length=40)
    type: Literal["integer", "number", "choice"]
    default: int | float | str
    min: float | None = None
    max: float | None = None
    choices: list[str] = Field(default=[], max_length=20)

    @model_validator(mode="after")
    def _check(self) -> "Option":
        if not NAME.match(self.name) or self.name == SOURCE:
            raise ValueError(
                f"option name {self.name!r} must be lower-case letters, digits and "
                f"underscores, and can't be {SOURCE!r}"
            )
        if self.type == "choice":
            if not self.choices or not all(CHOICE.match(c) for c in self.choices):
                raise ValueError(
                    f"option {self.name}: a choice needs choices made of letters, digits "
                    "and underscores"
                )
            if self.min is not None or self.max is not None:
                raise ValueError(f"option {self.name}: a choice has no min or max")
        else:
            if self.choices:
                raise ValueError(f"option {self.name}: only a choice has choices")
            if self.min is None or self.max is None or self.min > self.max:
                raise ValueError(f"option {self.name}: a number needs a min and a max")
        self.default = self.check(self.default)
        return self

    @property
    def title(self) -> str:
        return self.label or self.name.replace("_", " ").capitalize()

    def check(self, value: object) -> int | float | str:
        """`value` as this option holds it, or a ValueError saying what it takes."""
        if self.type == "choice":
            text = str(value)
            if text not in self.choices:
                raise ValueError(f"{self.name} is one of {', '.join(self.choices)}")
            return text
        if isinstance(value, bool) or not isinstance(value, int | float):
            raise ValueError(f"{self.name} is a number")
        low, high = self.min or 0.0, self.max or 0.0
        if value != value or not low <= value <= high:
            raise ValueError(f"{self.name} is between {_plain(low)} and {_plain(high)}")
        if self.type == "integer":
            if float(value) != int(value):
                raise ValueError(f"{self.name} is a whole number")
            return int(value)
        return value


def _plain(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else str(value)


def placeholders(text: str) -> list[tuple[str, str | None]]:
    """Every `{{name}}` or `{{name|filter}}` in `text`, in order."""
    return [(m[1], m[2]) for m in PLACEHOLDER.finditer(text)]


def strings(value: object) -> list[str]:
    """Every string inside a JSON value, keys left out."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [s for v in value.values() for s in strings(v)]  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]
    if isinstance(value, list):
        return [s for v in value for s in strings(v)]  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]
    return []


class ChartTemplate(BaseModel):
    """One chart template, as its file holds it."""

    model_config = ConfigDict(extra="forbid")

    id: str
    name: str = Field(min_length=1, max_length=60)
    group: Group
    question: str = Field(
        min_length=1, max_length=160, description="The question the chart answers, in one line."
    )
    slots: list[Slot] = Field(min_length=1, max_length=12)
    options: list[Option] = Field(default=[], max_length=8)
    prep: str | None = Field(
        default=None,
        max_length=MAX_PREP_CHARS,
        description="One SELECT that reads {{source}} and aggregates before charting.",
    )
    spec: dict[str, Any]
    notes: str | None = Field(default=None, max_length=1000)

    @model_validator(mode="after")
    def _check(self) -> "ChartTemplate":
        if not TEMPLATE_ID.match(self.id):
            raise ValueError(
                f"id {self.id!r} must be up to 40 lower-case letters, digits and "
                "underscores, starting with a letter"
            )
        names = [s.name for s in self.slots] + [o.name for o in self.options]
        repeated = sorted({n for n in names if names.count(n) > 1})
        if repeated:
            raise ValueError(f"slot and option names must differ: {', '.join(repeated)} repeats")
        self._check_spec()
        self._check_prep()
        used = {n for n, _ in placeholders(self.prep or "")}
        used |= {n for text in strings(self.spec) for n, _ in placeholders(text)}
        unused = [s.name for s in self.slots if s.name not in used]
        if unused:
            raise ValueError(f"neither the spec nor the prep uses slot {', '.join(unused)}")
        return self

    def _check_spec(self) -> None:
        if not self.spec:
            raise ValueError("the spec is empty")
        for key in ("data", "datasets"):
            if key in self.spec:
                raise ValueError(f"the spec can't carry its own {key}: a chart draws a cell")
        if len(json.dumps(self.spec)) > MAX_SPEC_CHARS:
            raise ValueError(f"the spec is over {MAX_SPEC_CHARS:,} characters")
        slots = {s.name for s in self.slots}
        options = {o.name for o in self.options}
        for text in strings(self.spec):
            for name, how in placeholders(text):
                if name in slots:
                    if how is not None and how not in SPEC_FILTERS:
                        raise ValueError(
                            f"{{{{{name}|{how}}}}} in the spec: a slot takes |field or |datum"
                        )
                elif name in options:
                    if how is not None:
                        raise ValueError(f"{{{{{name}|{how}}}}}: an option takes no filter")
                else:
                    raise ValueError(f"the spec uses {{{{{name}}}}}, which isn't a slot or option")

    def _check_prep(self) -> None:
        if self.prep is None:
            return
        if not self.prep.strip():
            raise ValueError("the prep is blank: leave it out, or write one SELECT")
        known = {s.name for s in self.slots} | {o.name for o in self.options} | {SOURCE}
        found = placeholders(self.prep)
        for name, how in found:
            if name not in known:
                raise ValueError(f"the prep uses {{{{{name}}}}}, which isn't a slot or option")
            if how is not None:
                raise ValueError(f"{{{{{name}|{how}}}}} in the prep: SQL takes no filters")
        if SOURCE not in {name for name, _ in found}:
            raise ValueError("the prep has to read {{source}}, the cell the chart is made from")

    def slot(self, name: str) -> Slot | None:
        return next((s for s in self.slots if s.name == name), None)

    def option(self, name: str) -> Option | None:
        return next((o for o in self.options if o.name == name), None)


# What callers see


class TemplateInfo(BaseModel):
    """A template in a listing."""

    id: str
    name: str
    group: Group
    group_label: str
    question: str
    origin: Origin
    """builtin for Stelle's own, workspace for charts/templates/, user for your config folder."""

    slots: list[Slot]
    options: list[Option]
    has_prep: bool
    """True when applying it adds a SQL cell that aggregates before the chart."""

    notes: str | None = None


class SlotGuess(BaseModel):
    slot: str
    column: str | None
    """The column picked for the slot. Null when nothing fits."""

    reason: str
    """Why, such as "amount: `txn_amount`, a number, looks like an amount"."""

    candidates: list[str] = []
    """Every column whose type the slot takes, best first. Left out for MCP clients."""


class TemplateMatch(BaseModel):
    """How a template fits one cell's columns."""

    template: TemplateInfo
    fits: bool
    score: float
    """Higher fits better. Only for ranking."""

    guesses: list[SlotGuess]
    missing: list[str] = []
    """Required slots no column fits."""

    blocked: str | None = None
    """Why it can't be applied to this cell even though the columns fit."""


class TemplateProblem(BaseModel):
    """A template file that was skipped."""

    path: str
    message: str


class ListChartTemplatesIn(BaseModel):
    notebook: str | None = Field(
        default=None,
        max_length=80,
        description="With cell: rank the templates for that cell's result. Leave both out "
        "to list every template.",
    )
    cell: str | None = Field(
        default=None, max_length=80, description="The id of the SQL or Python cell to chart."
    )
    show_all: bool = Field(
        default=False,
        description="With a cell: also return the templates that don't fit, each saying "
        "which slot is missing.",
    )
    group: Group | None = Field(default=None, description="Only this group.")


class ListChartTemplatesOut(BaseModel):
    templates: list[TemplateInfo] = []
    """Every template, when no cell was given."""

    matches: list[TemplateMatch] = []
    """Templates for the cell, best fit first."""

    columns: list[Column] | None = None
    """The cell's columns, when a cell was given."""

    problems: list[TemplateProblem] = []
    """Template files that were skipped, with why."""

    note: str | None = None


class ApplyChartTemplateIn(BaseModel):
    notebook: str = NOTEBOOK_NAME
    cell: str = Field(
        min_length=1,
        max_length=63,
        description="The id of the cell whose result the chart draws. It has to have run.",
    )
    template: str = Field(min_length=1, max_length=40, description="The template's id.")
    mapping: dict[str, str | None] = Field(
        default={},
        description="Slot name to column name. Slots left out get the best guess, the "
        "same one data_list_chart_templates returns. Null leaves an optional slot empty.",
    )
    options: dict[str, int | float | str] = Field(
        default={}, description="Option name to value. Options left out keep their defaults."
    )
    chart: str | None = Field(
        default=None,
        max_length=58,
        description="The id for the new chart cell. Left out, it's named after the template.",
    )


class NewCell(BaseModel):
    """A cell that applying a template adds."""

    id: str
    language: Literal["sql", "vega-lite"]
    source: str
    data: str | None = None
    """For the chart: the id of the cell it draws."""


class RenderedTemplate(BaseModel):
    """A template with its slots and options filled in: the cells it would add."""

    template: str
    mapping: dict[str, str | None]
    options: dict[str, int | float | str]
    cells: list[NewCell]
    """The prep SQL cell, when the template has one, then the chart."""


class ApplyChartTemplateOut(BaseModel):
    notebook: str
    path: str
    template: str
    mapping: dict[str, str | None]
    options: dict[str, int | float | str]
    cells: list[NewCell]
    """The cells that were added, in order, after the cell the chart is made from."""

    diff: str
    """The change to the file as a unified diff."""

    sha256: str
    note: str | None = None


class SlotPick(BaseModel):
    """A column of the charted cell that becomes a slot of the saved template."""

    column: str = Field(min_length=1, max_length=200)
    slot: str | None = Field(
        default=None,
        max_length=31,
        description="The slot's name. Left out, it's made from the column's name.",
    )
    kind: SlotKind | None = Field(
        default=None, description="Left out, it's worked out from the column's type."
    )
    required: bool = True
    hint: str | None = Field(default=None, max_length=80)


class SaveChartTemplateIn(BaseModel):
    notebook: str = NOTEBOOK_NAME
    cell: str = Field(
        min_length=1, max_length=63, description="The id of the chart cell to save as a template."
    )
    name: str = Field(min_length=1, max_length=60, description="What the gallery calls it.")
    group: Group = "general"
    question: str | None = Field(
        default=None, max_length=160, description="The question the chart answers, in one line."
    )
    slots: list[SlotPick] = Field(
        default=[],
        max_length=12,
        description="Which columns become slots. Left empty, every column the spec uses does.",
    )
    replace: bool = Field(
        default=False, description="Replace your own template of the same name, if there is one."
    )


class SaveChartTemplateOut(BaseModel):
    id: str
    name: str
    origin: Origin
    path: str
    """Relative to the workspace for a workspace template, absolute for a user one."""

    replaced: bool
    template: TemplateInfo
    yaml: str
    """The file as written."""

    sha256: str


class PreviewIn(BaseModel):
    """What the gallery sends to draw a template on a cell's first rows."""

    notebook: str = NOTEBOOK_NAME
    cell: str = Field(min_length=1, max_length=80)
    template: str = Field(min_length=1, max_length=40)
    mapping: dict[str, str | None] = {}
    options: dict[str, int | float | str] = {}
    max_rows: int = Field(default=500, ge=1, le=5000)


class PreviewOut(BaseModel):
    rendered: RenderedTemplate
    spec: dict[str, Any]
    rows: list[dict[str, Any]]
    """The rows to draw: the cell's first rows, or the prep step run over them."""

    sampled_rows: int
    """How many of the cell's rows the preview was made from."""

    total_rows: int
    error: ErrorInfo | None = None
    """Set when the prep step failed on these rows. `rows` is empty then."""


class SaveTemplateRouteIn(SaveChartTemplateIn):
    """The web UI's save, which can also put the template in the user's config folder."""

    scope: SaveScope = "workspace"


class ApplyDiffOut(BaseModel):
    """What a waiting `data_apply_chart_template` would add, without adding it."""

    notebook: str
    path: str
    cells: list[NewCell] = []
    diff: str = ""
    error: ErrorInfo | None = None


class SaveDraftOut(BaseModel):
    """What saving a chart as a template would write, without writing it."""

    id: str = ""
    path: str
    yaml: str = ""
    replaces: bool = False
    slots: list[SlotPick] = []
    """The slots, with the names and kinds that were left out filled in."""

    columns: list[Column] = []
    """The columns the chart's spec uses: the ones that can be slots."""

    error: ErrorInfo | None = None
    """Why it can't be saved as it stands. The draft is still returned when there is one."""
