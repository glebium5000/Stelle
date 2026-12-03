"""Matching templates to columns: types, names, cached stats, near misses."""

import pytest

from stelle.core.errors import StelleError
from stelle.data.charts.matching import (
    ColumnStats,
    family,
    fit,
    match,
    resolve_mapping,
    tokens,
)
from stelle.data.charts.models import Slot
from stelle.data.models import Column
from tests.data.charts.conftest import OWN_MAPPING, TEMPLATES, fixture_columns

CANNOT_FIT = {
    "ab_test": ("activity_heatmap", ["outcome"]),
    "account_velocity": ("round_amounts", ["time"]),
    # A date has no time of day, so there are no hours to chart.
    "activity_heatmap": ("anomaly_bands", ["time"]),
    "anomaly_bands": ("waterfall", ["time"]),
    # One number where four are needed.
    "candlestick": ("period_over_period", ["high", "low", "close"]),
    "conversion_funnel": ("period_over_period", ["step", "user"]),
    "dau_mau": ("round_amounts", ["time"]),
    "period_over_period": ("scatter_trend", ["time"]),
    "round_amounts": ("activity_heatmap", ["amount"]),
    "running_balance": ("ab_test", ["time"]),
    "scatter_trend": ("small_multiples", ["y"]),
    "small_multiples": ("period_over_period", ["category"]),
    "sources_sinks": ("waterfall", ["time"]),
    "stacked_area": ("period_over_period", ["category"]),
    "waterfall": ("period_over_period", ["label"]),
}
"""For each template, a fixture it can't be drawn from and the slots left empty."""


def cols(**types: str) -> list[Column]:
    return [Column(name=name, type=type_) for name, type_ in types.items()]


def test_type_families() -> None:
    assert family("BIGINT") == "integer"
    assert family("DECIMAL(18,2)") == "decimal"
    assert family("TIMESTAMP WITH TIME ZONE") == "timestamp"
    assert family("timestamp_ns") == "timestamp"
    assert family("ENUM('a', 'b')") == "enum"
    assert family("VARCHAR") == "text"
    assert family("INTEGER[]") is None
    assert family("STRUCT(a INTEGER)") is None
    assert family("BLOB") is None


def test_what_each_kind_of_slot_takes() -> None:
    def takes(kind: str, type_: str, **more: bool) -> bool:
        return fit(Slot(name="s", kind=kind, **more), type_) > 0  # type: ignore[arg-type]

    assert takes("temporal", "DATE") and takes("temporal", "TIMESTAMP")
    assert not takes("temporal", "VARCHAR") and not takes("temporal", "BIGINT")
    assert takes("quantitative", "DOUBLE") and takes("quantitative", "BOOLEAN")
    assert not takes("quantitative", "VARCHAR") and not takes("quantitative", "DATE")
    assert takes("nominal", "VARCHAR") and takes("nominal", "BIGINT")
    assert not takes("nominal", "DOUBLE") and not takes("nominal", "TIMESTAMP")
    assert takes("id", "UUID") and takes("id", "VARCHAR") and takes("id", "BIGINT")
    assert not takes("id", "DOUBLE")
    assert takes("ordinal", "INTEGER") and not takes("ordinal", "DOUBLE")
    assert takes("temporal", "TIMESTAMP", with_time=True)
    assert not takes("temporal", "DATE", with_time=True)
    assert not takes("nominal", "INTEGER[]")


def test_column_names_split_into_words() -> None:
    assert tokens("txnAmount_USD") == ("txn", "amount", "usd")
    assert tokens("Created At") == ("created", "at")
    assert tokens("__") == ()


@pytest.mark.parametrize("template_id", sorted(TEMPLATES))
def test_a_template_gets_every_slot_right_on_its_own_fixture(template_id: str) -> None:
    template = TEMPLATES[template_id]
    found = match(template, fixture_columns(template_id))
    assert found.fits
    assert found.missing == []
    assert {k: v for k, v in found.mapping.items() if v is not None} == OWN_MAPPING[template_id]
    assert found.score > 2
    for guess in found.guesses:
        assert guess.column is None or f"`{guess.column}`" in guess.reason


@pytest.mark.parametrize("template_id", sorted(TEMPLATES))
def test_a_template_is_not_offered_for_data_it_cannot_fit(template_id: str) -> None:
    fixture, missing = CANNOT_FIT[template_id]
    found = match(TEMPLATES[template_id], fixture_columns(fixture))
    assert not found.fits
    assert found.missing == missing
    assert found.score == 0
    empty = [g for g in found.guesses if g.slot in missing]
    assert all(g.column is None and "needs" in g.reason for g in empty)


def test_the_same_columns_always_give_the_same_answer() -> None:
    for template_id, template in TEMPLATES.items():
        columns = fixture_columns(template_id)
        first = match(template, columns)
        assert match(template, columns) == first


def test_names_decide_between_columns_of_the_same_type() -> None:
    template = TEMPLATES["candlestick"]
    shuffled = cols(
        Close="DOUBLE", volume="BIGINT", dayLow="DOUBLE", Open="DOUBLE", high_px="DOUBLE", d="DATE"
    )
    assert match(template, shuffled).mapping == {
        "time": "d",
        "open": "Open",
        "high": "high_px",
        "low": "dayLow",
        "close": "Close",
    }


def test_a_column_named_like_an_id_is_not_taken_for_an_amount() -> None:
    found = match(TEMPLATES["round_amounts"], cols(payment_id="BIGINT", paid="DOUBLE"))
    assert found.mapping == {"amount": "paid"}
    # With nothing better it still fills the slot, at a low score.
    alone = match(TEMPLATES["round_amounts"], cols(payment_id="BIGINT"))
    assert alone.mapping == {"amount": "payment_id"}
    assert alone.score < 1


def test_an_optional_slot_stays_empty_unless_a_name_asks_for_it() -> None:
    template = TEMPLATES["waterfall"]
    plain = match(template, cols(reason="VARCHAR", amount="DOUBLE", signups="BIGINT"))
    assert plain.fits
    assert plain.mapping == {"label": "reason", "amount": "amount", "order": None}
    assert "left empty" in plain.guesses[2].reason
    named = match(template, cols(reason="VARCHAR", amount="DOUBLE", sort_order="BIGINT"))
    assert named.mapping["order"] == "sort_order"
    assert named.score > plain.score


def test_each_slot_lists_the_columns_it_could_take_best_first() -> None:
    """The gallery's column pickers offer these, so a wrong type can't be picked."""
    template = TEMPLATES["waterfall"]
    found = match(
        template,
        cols(qty="BIGINT", note="VARCHAR", line_item="VARCHAR", amount="DOUBLE", day="DATE"),
    )
    assert found.candidates("label")[:2] == ["line_item", "note"]
    assert found.candidates("amount")[0] == "amount"
    assert "day" not in found.candidates("amount") + found.candidates("label")
    # The optional slot stays empty without a name that asks for it, but can still be picked.
    assert found.mapping["order"] is None
    assert "qty" in found.candidates("order")
    none = match(TEMPLATES["anomaly_bands"], cols(a="VARCHAR", b="DOUBLE"))
    assert none.candidates("time") == []


def test_a_required_slot_is_filled_by_passing_columns_along() -> None:
    """`n` scores best for x, but y can take nothing else, so x moves to `d`."""
    template = TEMPLATES["scatter_trend"].model_copy(
        update={
            "slots": [
                Slot(name="x", kind="quantitative", names=["n"]),
                Slot(name="y", kind="ordinal"),
                Slot(name="series", kind="nominal", required=False),
            ]
        }
    )
    found = match(template, cols(n="INTEGER", d="DOUBLE"))
    assert found.fits
    assert found.mapping == {"x": "d", "y": "n", "series": None}


def test_a_required_slot_wins_a_column_an_optional_slot_wanted() -> None:
    template = TEMPLATES["conversion_funnel"]
    # `position` reads like the optional order, but it's the only column the user slot can take.
    found = match(template, cols(screen="VARCHAR", position="BIGINT"))
    assert found.fits
    assert found.mapping == {"step": "screen", "user": "position", "order": None}


def test_cached_distinct_counts_nudge_the_guess() -> None:
    template = TEMPLATES["conversion_funnel"]
    columns = cols(a="VARCHAR", b="VARCHAR")
    plain = match(template, columns)
    assert plain.mapping == {"step": "a", "user": "b", "order": None}
    stats = {"a": ColumnStats(distinct=48_000), "b": ColumnStats(distinct=6)}
    nudged = match(template, columns, stats)
    assert nudged.mapping == {"step": "b", "user": "a", "order": None}
    assert "6 distinct values" in nudged.guesses[0].reason
    assert "48,000 distinct values" in nudged.guesses[1].reason


def test_a_whole_number_needs_a_name_to_count_as_an_id() -> None:
    template = TEMPLATES["dau_mau"]
    counted = match(template, cols(day="DATE", sessions="BIGINT"))
    named = match(template, cols(day="DATE", device_id="BIGINT"))
    assert counted.fits and named.fits
    assert named.score > counted.score + 1


def test_given_columns_are_checked_and_the_rest_guessed() -> None:
    template = TEMPLATES["small_multiples"]
    columns = [*fixture_columns("small_multiples"), Column(name="channel", type="VARCHAR")]
    assert resolve_mapping(template, columns, {"category": "channel"}) == {
        "time": "order_date",
        "value": "sales",
        "category": "channel",
    }
    for given, says in [
        ({"colour": "region"}, "has no slot called colour. Its slots: time, value, category"),
        ({"value": "price"}, "The cell has no column called price"),
        ({"value": "region"}, "region is varchar, and value needs a numeric column"),
        ({"time": None}, "needs a column for time: a date or timestamp column"),
    ]:
        with pytest.raises(StelleError) as err:
            resolve_mapping(template, columns, given)
        assert err.value.code == "chart_template_mismatch"
        assert says in err.value.message


def test_a_given_column_is_not_guessed_for_another_slot() -> None:
    template = TEMPLATES["scatter_trend"]
    columns = cols(a="DOUBLE", b="DOUBLE", c="DOUBLE")
    assert resolve_mapping(template, columns, {"y": "a"}) == {"x": "b", "y": "a", "series": None}
    with pytest.raises(StelleError) as err:
        resolve_mapping(template, cols(a="DOUBLE"), {"y": "a"})
    assert "x needs a numeric column, and there isn't one free" in err.value.message


def test_an_optional_slot_can_be_left_empty_or_given_any_fitting_column() -> None:
    template = TEMPLATES["waterfall"]
    columns = fixture_columns("waterfall")
    assert resolve_mapping(template, columns, {"order": None})["order"] is None
    assert resolve_mapping(template, columns, {})["order"] == "line_no"
