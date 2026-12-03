"""Template files: what validates, and what a bad one is told."""

from typing import Any

import pytest
from pydantic import ValidationError

from stelle.data.charts.models import ChartTemplate, Option, Slot
from stelle.data.charts.store import TemplateError, dump_template, parse_template
from tests.data.charts.conftest import TEMPLATES


def minimal(**changes: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": "daily_total",
        "name": "Daily total",
        "group": "general",
        "question": "How much per day?",
        "slots": [
            {"name": "time", "kind": "temporal"},
            {"name": "value", "kind": "quantitative"},
        ],
        "spec": {
            "mark": "line",
            "encoding": {
                "x": {"field": "{{time|field}}", "type": "temporal"},
                "y": {"field": "{{value|field}}", "type": "quantitative"},
            },
        },
    }
    data.update(changes)
    return data


def problem(**changes: Any) -> str:
    with pytest.raises(ValidationError) as err:
        ChartTemplate.model_validate(minimal(**changes))
    return str(err.value)


def test_a_minimal_template_validates() -> None:
    template = ChartTemplate.model_validate(minimal())
    assert [s.name for s in template.slots] == ["time", "value"]
    assert template.slots[0].required
    assert template.slots[0].title == "Time"
    assert template.prep is None


def test_the_15_built_in_templates_cover_the_four_groups() -> None:
    by_group: dict[str, list[str]] = {}
    for template in TEMPLATES.values():
        by_group.setdefault(template.group, []).append(template.id)
    assert {group: sorted(ids) for group, ids in by_group.items()} == {
        "fraud": ["account_velocity", "activity_heatmap", "anomaly_bands", "round_amounts"],
        "product": ["ab_test", "conversion_funnel", "dau_mau", "sources_sinks"],
        "finance": ["candlestick", "period_over_period", "running_balance", "waterfall"],
        "general": ["scatter_trend", "small_multiples", "stacked_area"],
    }
    for template in TEMPLATES.values():
        assert template.question.endswith("?"), template.id
        assert template.notes, template.id


@pytest.mark.parametrize(
    ("changes", "says"),
    [
        ({"id": "Daily Total"}, "lower-case letters, digits"),
        ({"group": "sports"}, "group"),
        ({"slots": []}, "slots"),
        ({"spec": {}}, "the spec is empty"),
        ({"colour": "red"}, "colour"),
        (
            {"slots": [{"name": "time", "kind": "temporal"}, {"name": "time", "kind": "nominal"}]},
            "time repeats",
        ),
        ({"slots": [{"name": "time", "kind": "date"}]}, "kind"),
        ({"slots": [{"name": "source", "kind": "temporal"}]}, "can't be 'source'"),
        (
            {"slots": [{"name": "value", "kind": "quantitative", "with_time": True}]},
            "with_time only applies to temporal",
        ),
    ],
)
def test_what_a_bad_template_is_told(changes: dict[str, Any], says: str) -> None:
    assert says in problem(**changes)


def test_the_spec_can_only_name_slots_and_options() -> None:
    def spec(y: str) -> dict[str, Any]:
        return {"mark": "bar", "encoding": {"x": {"field": "{{time|field}}"}, "y": {"field": y}}}

    assert "neither the spec nor the prep uses slot value" in problem(spec=spec("amount"))
    assert "{{price}}, which isn't a slot or option" in problem(spec=spec("{{price|field}}"))
    assert "a slot takes |field or |datum" in problem(spec=spec("{{value|upper}}"))


def test_the_spec_cannot_bring_its_own_data() -> None:
    base: dict[str, Any] = minimal()["spec"]
    with_data: dict[str, Any] = {**base, "data": {"url": "https://example.com/rows.json"}}
    assert "can't carry its own data" in problem(spec=with_data)
    with_sets: dict[str, Any] = {**base, "datasets": {"rows": []}}
    assert "can't carry its own datasets" in problem(spec=with_sets)


def test_the_prep_has_to_read_the_source_and_take_no_filters() -> None:
    assert "has to read {{source}}" in problem(prep="select {{time}}, {{value}} from sales")
    assert "SQL takes no filters" in problem(prep="select {{time|field}} from {{source}}")
    assert "{{amount}}, which isn't a slot or option" in problem(
        prep="select {{amount}} from {{source}}"
    )
    assert "the prep is blank" in problem(prep="   ")


def test_option_bounds_and_choices() -> None:
    window = Option(name="window", type="integer", default=14, min=3, max=180)
    assert window.check(30) == 30
    for bad, says in [(2, "between 3 and 180"), (7.5, "whole number"), ("7", "is a number")]:
        with pytest.raises(ValueError, match=says):
            window.check(bad)
    with pytest.raises(ValueError, match="is a number"):
        window.check(True)
    grain = Option(name="grain", type="choice", default="day", choices=["day", "week"])
    assert grain.check("week") == "week"
    with pytest.raises(ValueError, match="one of day, week"):
        grain.check("year")
    with pytest.raises(ValidationError, match="between 3 and 180"):
        Option(name="window", type="integer", default=1, min=3, max=180)
    with pytest.raises(ValidationError, match="needs a min and a max"):
        Option(name="window", type="integer", default=1)
    with pytest.raises(ValidationError, match="letters, digits and underscores"):
        Option(name="grain", type="choice", default="a b", choices=["a b"])
    with pytest.raises(ValidationError, match="only a choice has choices"):
        Option(name="window", type="number", default=1, min=0, max=2, choices=["a"])


def test_slot_names_are_tidied() -> None:
    slot = Slot(name="amount", kind="quantitative", names=[" Amount ", "", "AMT"])
    assert slot.names == ["amount", "amt"]


def test_parse_reports_yaml_and_model_problems_in_plain_words() -> None:
    with pytest.raises(TemplateError, match="isn't valid YAML at line 2"):
        parse_template("id: x\n\tname: tabbed\n")
    with pytest.raises(TemplateError, match="has to be a YAML mapping"):
        parse_template("- just\n- a list\n")
    with pytest.raises(TemplateError, match="group"):
        parse_template("id: x\nname: X\nquestion: Q?\nslots: []\nspec: {}\n")
    text = dump_template(ChartTemplate.model_validate(minimal()))
    with pytest.raises(TemplateError, match=r"the file has to be daily_total\.yaml"):
        parse_template(text, stem="other")


def test_parse_checks_the_prep_with_the_read_only_guard() -> None:
    bad = minimal(prep="delete from {{source}} where {{time}} is null and {{value}} > 0")
    with pytest.raises(TemplateError, match="prep: "):
        parse_template(dump_template(ChartTemplate.model_validate(bad)))
    two = minimal(prep="select {{time}}, {{value}} from {{source}}; select 1")
    with pytest.raises(TemplateError, match="prep: "):
        parse_template(dump_template(ChartTemplate.model_validate(two)))


def test_a_spec_that_vanishes_without_its_optional_slot_is_refused() -> None:
    data = minimal(
        slots=[{"name": "value", "kind": "quantitative", "required": False}],
        spec={"mark": {"type": "bar", "tooltip": "{{value}}"}},
    )
    with pytest.raises(TemplateError, match="nothing is left to draw"):
        parse_template(dump_template(ChartTemplate.model_validate(data)))


@pytest.mark.parametrize("template_id", sorted(TEMPLATES))
def test_built_in_templates_survive_a_dump_and_a_parse(template_id: str) -> None:
    template = TEMPLATES[template_id]
    again = parse_template(dump_template(template), stem=template_id)
    assert again == template
