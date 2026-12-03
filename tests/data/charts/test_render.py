"""Filling a template in: the spec, the prep SQL and the options."""

from typing import Any

import pytest

from stelle.core.errors import StelleError
from stelle.data.charts.models import ChartTemplate
from stelle.data.charts.render import (
    datum_ref,
    field_name,
    render_prep,
    render_spec,
    resolve_options,
)
from stelle.data.guard import check_read_only
from tests.data.charts.conftest import OWN_MAPPING, TEMPLATES


def template(**changes: Any) -> ChartTemplate:
    data: dict[str, Any] = {
        "id": "t",
        "name": "T",
        "group": "general",
        "question": "Q?",
        "slots": [
            {"name": "x", "kind": "quantitative"},
            {"name": "series", "kind": "nominal", "required": False},
        ],
        "options": [
            {"name": "top", "type": "integer", "default": 5, "min": 1, "max": 10},
            {"name": "grain", "type": "choice", "default": "day", "choices": ["day", "week"]},
        ],
        "prep": "select {{x}} as x, {{series}} as series from {{source}} limit {{top}}",
        "spec": {
            "title": "Top {{top}} by {{grain}}",
            "mark": "bar",
            "transform": [{"filter": "{{x|datum}} > 0"}, {"filter": "{{series|datum}} != null"}],
            "encoding": {
                "x": {"field": "{{x|field}}", "type": "quantitative", "title": "{{x}}"},
                "color": {"field": "series", "title": "{{series}}"},
                "tooltip": [{"field": "x"}, {"field": "series", "title": "{{series}}"}],
                "size": {"value": "{{top}}"},
            },
        },
    }
    data.update(changes)
    return ChartTemplate.model_validate(data)


def test_slots_and_options_are_filled_in() -> None:
    spec = render_spec(
        template(), {"x": "txn amount", "series": "channel"}, {"top": 3, "grain": "week"}
    )
    assert spec["title"] == "Top 3 by week"
    assert spec["transform"] == [
        {"filter": 'datum["txn amount"] > 0'},
        {"filter": 'datum["channel"] != null'},
    ]
    assert spec["encoding"]["x"] == {
        "field": "txn amount",
        "type": "quantitative",
        "title": "txn amount",
    }
    assert spec["encoding"]["color"] == {"field": "series", "title": "channel"}
    # An option standing alone keeps its type, so a number stays a number.
    assert spec["encoding"]["size"] == {"value": 3}


def test_an_empty_optional_slot_takes_its_part_of_the_spec_with_it() -> None:
    spec = render_spec(template(), {"x": "amount", "series": None}, {"top": 5, "grain": "day"})
    assert "color" not in spec["encoding"]
    assert spec["encoding"]["tooltip"] == [{"field": "x"}]
    assert spec["transform"] == [{"filter": 'datum["amount"] > 0'}]
    assert spec["mark"] == "bar"


def test_awkward_column_names_are_escaped() -> None:
    assert field_name("a.b[0]") == "a\\.b\\[0\\]"
    assert datum_ref('say "hi"') == 'datum["say \\"hi\\""]'
    sql = render_prep(template(), {"x": 'odd "name"', "series": None}, {"top": 5}, "my cell")
    assert sql == 'select "odd ""name""" as x, NULL as series from "my cell" limit 5'
    check_read_only(sql, in_cell=True)


def test_options_get_defaults_and_are_checked() -> None:
    assert resolve_options(template(), {}) == {"top": 5, "grain": "day"}
    assert resolve_options(template(), {"top": 7}) == {"top": 7, "grain": "day"}
    cases: list[tuple[dict[str, int | float | str], str]] = [
        ({"top": 50}, "top is between 1 and 10"),
        ({"grain": "year"}, "grain is one of day, week"),
        ({"bins": 4}, "has no option called bins. Its options: top, grain"),
    ]
    for given, says in cases:
        with pytest.raises(StelleError) as err:
            resolve_options(template(), given)
        assert err.value.code == "chart_template_mismatch"
        assert says in err.value.message


def test_a_choice_cannot_carry_sql() -> None:
    """Options reach the prep as text, so what a choice can hold is what keeps it safe."""
    with pytest.raises(StelleError):
        resolve_options(template(), {"grain": "day'; drop table x; --"})
    with pytest.raises(StelleError):
        resolve_options(template(), {"top": "5; drop table x"})


@pytest.mark.parametrize("template_id", sorted(TEMPLATES))
def test_every_built_in_prep_passes_the_read_only_guard(template_id: str) -> None:
    item = TEMPLATES[template_id]
    options = resolve_options(item, {})
    mapping: dict[str, str | None] = {
        s.name: OWN_MAPPING[template_id].get(s.name) for s in item.slots
    }
    required: dict[str, str | None] = {
        s.name: (mapping[s.name] if s.required else None) for s in item.slots
    }
    for columns in (mapping, required):
        sql = render_prep(item, columns, options, "rows")
        if sql is None:
            assert template_id == "candlestick"
            continue
        assert "{{" not in sql
        check_read_only(sql, in_cell=True)
        spec = render_spec(item, columns, options)
        assert "{{" not in str(spec)
        assert "data" not in spec
