"""Filling a template's slots and options in: the spec and the prep SQL.

In the spec, `{{slot}}` is the column's name, `{{slot|field}}` its name as a
Vega-Lite field and `{{slot|datum}}` the way an expression reads it. A part
of the spec that names an optional slot left empty is taken out. In the prep,
`{{slot}}` is the quoted column, or NULL for an empty optional slot, and
`{{source}}` is the cell the chart is made from.
"""

import json
import re
from typing import Any

from stelle.core.errors import StelleError
from stelle.data.charts.models import PLACEHOLDER, SOURCE, ChartTemplate
from stelle.data.files import sql_ident

Mapping = dict[str, str | None]
Options = dict[str, int | float | str]

_FIELD_SPECIAL = re.compile(r"[.\[\]\\]")
_DROP = object()


def field_name(column: str) -> str:
    """A column's name as a Vega-Lite field: dots and brackets would read as a path."""
    return _FIELD_SPECIAL.sub(lambda m: "\\" + m[0], column)


def datum_ref(column: str) -> str:
    """A column as a Vega expression reads it."""
    return f"datum[{json.dumps(column, ensure_ascii=False)}]"


def number_text(value: int | float | str) -> str:
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def resolve_options(template: ChartTemplate, given: Options) -> Options:
    """Every option of the template with a checked value: the given one, or its default."""
    unknown = [name for name in given if template.option(name) is None]
    if unknown:
        known = ", ".join(o.name for o in template.options) or "none"
        raise StelleError(
            "chart_template_mismatch",
            f"{template.name} has no option called {unknown[0]}. Its options: {known}.",
        )
    values: Options = {}
    for option in template.options:
        if option.name not in given:
            values[option.name] = option.default
            continue
        try:
            values[option.name] = option.check(given[option.name])
        except ValueError as exc:
            raise StelleError(
                "chart_template_mismatch",
                f"That isn't a value {template.name} takes: {exc}. Change it and try again.",
            ) from None
    return values


class _Filler:
    def __init__(self, template: ChartTemplate, mapping: Mapping, options: Options) -> None:
        self.slots = {s.name for s in template.slots}
        self.mapping = mapping
        self.options = options

    def text(self, text: str) -> object:
        whole = PLACEHOLDER.fullmatch(text)
        if whole is not None and whole[1] in self.options:
            return self.options[whole[1]]
        dropped = False

        def replace(match: re.Match[str]) -> str:
            nonlocal dropped
            name, how = match[1], match[2]
            if name in self.slots:
                column = self.mapping.get(name)
                if column is None:
                    dropped = True
                    return ""
                if how == "field":
                    return field_name(column)
                if how == "datum":
                    return datum_ref(column)
                return column
            if name in self.options:
                return number_text(self.options[name])
            return match[0]

        filled = PLACEHOLDER.sub(replace, text)
        return _DROP if dropped else filled

    def fill(self, value: object) -> object:
        if isinstance(value, str):
            return self.text(value)
        if isinstance(value, list):
            items: list[object] = []
            for item in value:  # pyright: ignore[reportUnknownVariableType]
                filled = self.fill(item)  # pyright: ignore[reportUnknownArgumentType]
                if filled is not _DROP:
                    items.append(filled)
            return items
        if isinstance(value, dict):
            out: dict[str, object] = {}
            for key, item in value.items():  # pyright: ignore[reportUnknownVariableType]
                filled = self.fill(item)  # pyright: ignore[reportUnknownArgumentType]
                if filled is _DROP:
                    if isinstance(item, str):
                        # The object names an empty slot directly: the whole object goes.
                        return _DROP
                    continue
                out[str(key)] = filled  # pyright: ignore[reportUnknownArgumentType]
            return out
        return value


def render_spec(template: ChartTemplate, mapping: Mapping, options: Options) -> dict[str, Any]:
    """The Vega-Lite spec with real columns and option values in it.

    A string that names an empty optional slot takes the object it sits in
    with it: the colour channel, the layer, the item of a list. At the top
    level only that key goes.
    """
    filler = _Filler(template, mapping, options)
    spec: dict[str, Any] = {}
    for key, value in template.spec.items():
        filled = filler.fill(value)
        if filled is not _DROP:
            spec[key] = filled
    return spec


def render_prep(
    template: ChartTemplate, mapping: Mapping, options: Options, source: str
) -> str | None:
    """The prep SELECT with quoted columns, option values and the source cell in it."""
    if template.prep is None:
        return None
    slots = {s.name for s in template.slots}

    def replace(match: re.Match[str]) -> str:
        name = match[1]
        if name == SOURCE:
            return sql_ident(source)
        if name in slots:
            column = mapping.get(name)
            return "NULL" if column is None else sql_ident(column)
        if name in options:
            return number_text(options[name])
        return match[0]

    return PLACEHOLDER.sub(replace, template.prep).strip()


def spec_text(spec: dict[str, Any]) -> str:
    """A spec as a chart cell holds it."""
    return json.dumps(spec, indent=2, ensure_ascii=False)
